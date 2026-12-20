"""Integrated lyra-bridge FastAPI router, smart intent classifier, and SQLite Antigravity queue."""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .logging_setup import log_event
from .paths import DEFAULT_QUEUE_DB, ensure_runtime_dirs
from .secrets_store import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_HOME_CITY,
    DEFAULT_MONTHLY_SPEND_CAP_USD,
    DEFAULT_OLLAMA_MODEL,
    LocalConfigStore,
)
from .voice_pipeline import (
    VoicePipelineError,
    analyze_pcm16,
    decode_ima_adpcm_to_pcm16,
    find_local_tts_command,
    normalize_pcm16,
    pcm16_to_wav,
    synthesize_ursa_pcm16,
    transcribe_audio,
)
from .workspace_connectors import GoogleWorkspaceClient, get_default_workspace_client

LYRA_SYSTEM_PROMPT = (
    "You are Lyra, a warm, concise pocket AI charm. "
    "Keep answers crisp and friendly (1-2 sentences)."
)

DEFAULT_COOLDOWN_SEC = 900  # 15-minute cooldown on daily/RPD HTTP 429
TRANSIENT_RPM_COOLDOWN_SEC = 60  # 60-second cooldown on transient per-minute HTTP 429
ESTIMATED_GEMINI_LLM_USD = 0.002
ESTIMATED_GEMINI_STT_USD = 0.0005
ESTIMATED_GEMINI_TTS_USD = 0.001

GEMINI_CLOUD_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-4-helium",
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite-preview",
)

GEMMA_UPGRADE_TO_GEMINI_CUES: tuple[str, ...] = (
    "ask gemini",
    "use gemini",
    "gemini",
    "search",
    "weather",
    "news",
    "score",
    "scores",
    "record",
    "tonight",
    "this season",
    "forecast",
    "live",
    "calendar",
    "schedule",
    "appointment",
    "appointments",
    "tasks",
    "task list",
    "to-do",
    "todo",
    "to do list",
    "email",
    "gmail",
    "inbox",
    "drive",
    "google drive",
    "my files",
)

DEFAULT_HERMES_ROOT = Path(
    os.environ.get("LYRA_HERMES_ROOT") or (Path.home() / "Antigravity Projects" / "gemma_agents")
)
DEFAULT_HERMES_HEARTBEAT_PATH = DEFAULT_HERMES_ROOT / "data" / "handoffs" / "bridge_heartbeat.json"
DEFAULT_HERMES_PYTHON = DEFAULT_HERMES_ROOT / ".venv" / "bin" / "python"
HERMES_HEARTBEAT_MAX_AGE_SEC = 45.0

_HERMES_HANDOFF_RUNNER = (
    "import json, sys; "
    "from gemma_agents.mcp.antigravity import create_handoff_job; "
    "req = json.loads(sys.stdin.read()); "
    "res = create_handoff_job(prompt=req['prompt'], title=req.get('title', ''), task_type='auto'); "
    "print(json.dumps(res))"
)

_KEY_QUERY_RE = re.compile(r"([?&]key=)[^&\s\"']+")
_MARKDOWN_STRIP_RE = re.compile(r"[*_`#]+")


def _redact_api_key(text: str) -> str:
    return _KEY_QUERY_RE.sub(r"\1REDACTED", text)


def _extract_gemini_error_info(resp: httpx.Response) -> tuple[str, list[str], bool]:
    """Return `(redacted_message, quota_metrics, is_daily_rpd)` from a Gemini HTTP error response."""
    api_msg = resp.text[:300]
    quota_metrics: list[str] = []
    try:
        err_data = resp.json()
        if isinstance(err_data, dict):
            err_obj = err_data.get("error")
            if isinstance(err_obj, dict):
                if err_obj.get("message"):
                    api_msg = str(err_obj["message"])
                details = err_obj.get("details")
                if isinstance(details, list):
                    for det in details:
                        if not isinstance(det, dict):
                            continue
                        for viol in det.get("violations") or []:
                            if not isinstance(viol, dict):
                                continue
                            qm = viol.get("quotaMetric") or viol.get("quotaId")
                            if qm:
                                quota_metrics.append(str(qm))
    except Exception:
        pass
    api_msg = _redact_api_key(api_msg)
    combined = f"{api_msg} {' '.join(quota_metrics)}".lower()
    is_daily = any(tok in combined for tok in ("per day", "per_day", "perday", "daily", "rpd"))
    return api_msg, quota_metrics, is_daily


def resolve_voice_mode(
    transcript: str,
    current_mode: str,
    preferred_mode: str | None = None,
) -> str | None:
    """Resolve effective target mode for `/voice` while keeping `gemma` prompts local unless cloud cues appear."""
    pref = (preferred_mode or "").strip().lower()
    if pref in ("gemma", "gemini", "antigravity"):
        return pref

    cur = (current_mode or "").strip().lower()
    lower_t = f" {(transcript or '').lower()} "

    if cur == "gemma":
        if any(kw in lower_t for kw in SmartIntentRouter.ANTIGRAVITY_KEYWORDS):
            return "antigravity"
        if any(cue in lower_t for cue in GEMMA_UPGRADE_TO_GEMINI_CUES):
            return "gemini"
        return "gemma"

    if cur in ("gemini", "antigravity"):
        if any(kw in lower_t for kw in SmartIntentRouter.ANTIGRAVITY_KEYWORDS):
            return "antigravity"
        if any(kw in lower_t for kw in ("local gemma", "use gemma", "ask gemma")):
            return "gemma"
        return cur

    return None


def build_lyra_system_prompt(home_city: str = "", now: datetime | None = None) -> str:
    """Build dynamic Lyra system prompt with current local date/time, timezone, and optional home city."""
    local_now = now if now is not None else datetime.now().astimezone()
    tz_label = local_now.tzname() or (time.tzname[0] if time.tzname else "local")
    date_str = local_now.strftime("%A, %B %d, %Y %I:%M %p").replace(" 0", " ")
    lines = [
        LYRA_SYSTEM_PROMPT,
        f"Current local date/time: {date_str} ({tz_label}).",
    ]
    cleaned_city = (home_city or "").strip()
    if cleaned_city:
        lines.append(f"User home city: {cleaned_city}.")
    return "\n".join(lines)


class ConversationMemory:
    """Thread-safe short-term multi-turn memory buffer isolated per brain mode (max 6 turns/mode, 300s TTL)."""

    VALID_MODES: frozenset[str] = frozenset({"gemma", "gemini", "antigravity", "default"})
    _CUTOFF_REPLY_CUES: tuple[str, ...] = (
        "i didn't catch that",
        "didn't catch that",
    )

    def __init__(self, max_turns: int = 6, ttl_sec: float = 300.0) -> None:
        self.max_turns = max(1, int(max_turns))
        self.ttl_sec = max(1.0, float(ttl_sec))
        self._lock = threading.Lock()
        self._turns_by_mode: dict[str, list[tuple[float, str, str]]] = {}

    @classmethod
    def _normalize_mode(cls, mode: str | None) -> str:
        norm = (mode or "default").strip().lower()
        return norm if norm in cls.VALID_MODES else "default"

    @classmethod
    def _should_skip_turn(cls, user_text: str, assistant_text: str, *, ok: bool = True) -> bool:
        if not ok:
            return True
        if not user_text or not assistant_text:
            return True
        lower_a = assistant_text.lower()
        if any(cue in lower_a for cue in cls._CUTOFF_REPLY_CUES):
            return True
        return False

    def _prune_mode_locked(self, mode_key: str, now: float | None = None) -> list[tuple[float, str, str]]:
        cur = time.monotonic() if now is None else now
        cutoff = cur - self.ttl_sec
        turns = self._turns_by_mode.get(mode_key)
        if not turns:
            return []
        kept = [item for item in turns if item[0] >= cutoff]
        if kept:
            self._turns_by_mode[mode_key] = kept
        else:
            self._turns_by_mode.pop(mode_key, None)
        return kept

    def add_turn(
        self,
        user_text: str,
        assistant_text: str,
        *,
        mode: str = "default",
        ok: bool = True,
        now: float | None = None,
    ) -> None:
        u = (user_text or "").strip()
        a = (assistant_text or "").strip()
        if self._should_skip_turn(u, a, ok=ok):
            return
        mode_key = self._normalize_mode(mode)
        cur = time.monotonic() if now is None else now
        with self._lock:
            kept = self._prune_mode_locked(mode_key, cur)
            kept.append((cur, u, a))
            if len(kept) > self.max_turns:
                kept = kept[-self.max_turns :]
            self._turns_by_mode[mode_key] = kept

    def get_messages(self, *, mode: str = "default", now: float | None = None) -> list[dict[str, str]]:
        """Return active turns for `mode` formatted for Ollama `/api/chat` messages."""
        mode_key = self._normalize_mode(mode)
        with self._lock:
            kept = self._prune_mode_locked(mode_key, now)
            msgs: list[dict[str, str]] = []
            for _, u, a in kept:
                msgs.append({"role": "user", "content": u})
                msgs.append({"role": "assistant", "content": a})
            return msgs

    def get_gemini_contents(self, *, mode: str = "default", now: float | None = None) -> list[dict[str, Any]]:
        """Return active turns for `mode` formatted for Gemini `generateContent` contents."""
        mode_key = self._normalize_mode(mode)
        with self._lock:
            kept = self._prune_mode_locked(mode_key, now)
            contents: list[dict[str, Any]] = []
            for _, u, a in kept:
                contents.append({"role": "user", "parts": [{"text": u}]})
                contents.append({"role": "model", "parts": [{"text": a}]})
            return contents

    def clear(self, *, mode: str | None = None) -> None:
        with self._lock:
            if mode is None:
                self._turns_by_mode.clear()
            else:
                self._turns_by_mode.pop(self._normalize_mode(mode), None)

    def summary(self, *, mode: str | None = None, now: float | None = None) -> dict[str, Any]:
        with self._lock:
            if mode is not None:
                kept = self._prune_mode_locked(self._normalize_mode(mode), now)
                return {"turns": len(kept), "ttl_sec": int(self.ttl_sec)}
            total = 0
            for mode_key in list(self._turns_by_mode.keys()):
                total += len(self._prune_mode_locked(mode_key, now))
            return {"turns": total, "ttl_sec": int(self.ttl_sec)}


class SpendLedger:
    """SQLite-backed monthly estimated Gemini API spend tracker."""

    def __init__(self, db_path: Path | None = None) -> None:
        ensure_runtime_dirs()
        self.db_path = db_path or DEFAULT_QUEUE_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS gemini_usage_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    month_key TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    model TEXT NOT NULL,
                    estimated_usd REAL NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    @staticmethod
    def current_month_key() -> str:
        return datetime.now().astimezone().strftime("%Y-%m")

    def record_spend(
        self,
        kind: str,
        model: str,
        estimated_usd: float,
        *,
        month_key: str | None = None,
    ) -> None:
        mkey = month_key or self.current_month_key()
        now = datetime.now(tz=timezone.utc).isoformat(timespec="seconds")
        amount = max(0.0, float(estimated_usd))
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO gemini_usage_log (month_key, kind, model, estimated_usd, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (mkey, kind, model, amount, now),
            )
            conn.commit()

    def get_budget_status(
        self,
        monthly_cap_usd: float = DEFAULT_MONTHLY_SPEND_CAP_USD,
        *,
        month_key: str | None = None,
    ) -> dict[str, Any]:
        mkey = month_key or self.current_month_key()
        cap = max(0.0, float(monthly_cap_usd))
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt, COALESCE(SUM(estimated_usd), 0.0) AS total
                FROM gemini_usage_log
                WHERE month_key = ?
                """,
                (mkey,),
            ).fetchone()
        calls = int(row["cnt"]) if row else 0
        total = float(row["total"]) if row else 0.0
        cap_reached = (cap <= 0.0) or (total >= cap)
        return {
            "monthly_cap_usd": round(cap, 2),
            "estimated_month_usd": round(total, 6),
            "month_calls": calls,
            "cap_reached": cap_reached,
            "month_key": mkey,
        }


class AvailabilityTracker:
    """Thread-safe live availability and HTTP 429 cooldown tracker for all Lyra AI & voice tiers."""

    TIER_LABELS: dict[str, str] = {
        "gemini": "Gemini 4 Helium",
        "gemma": "Local Gemma 4 (12b)",
        "antigravity": "Antigravity",
        "tts_ursa": "Ursa Voice (Gem 3)",
        "tts_aoede": "Aoede Voice (Gem 2.5)",
        "tts_local": "Local Neural Voice",
    }

    def __init__(self, default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC) -> None:
        self.default_cooldown_sec = max(1, int(default_cooldown_sec))
        self._lock = threading.Lock()
        self._cooldowns: dict[str, tuple[float, str]] = {}

    def mark_cooldown(
        self,
        tier: str,
        cooldown_sec: int | None = None,
        detail: str = "Rate limited (HTTP 429)",
    ) -> None:
        dur = self.default_cooldown_sec if cooldown_sec is None else max(1, int(cooldown_sec))
        until = time.monotonic() + dur
        with self._lock:
            self._cooldowns[tier] = (until, detail)

    def mark_ready(self, tier: str) -> None:
        with self._lock:
            self._cooldowns.pop(tier, None)

    def get_cooldown_remaining(self, tier: str) -> tuple[int, str]:
        now = time.monotonic()
        with self._lock:
            entry = self._cooldowns.get(tier)
            if not entry:
                return 0, ""
            until, detail = entry
            rem = int(until - now)
            if rem <= 0:
                self._cooldowns.pop(tier, None)
                return 0, ""
            return rem, detail

    def is_in_cooldown(self, tier: str) -> bool:
        rem, _ = self.get_cooldown_remaining(tier)
        return rem > 0

    def build_availability(
        self,
        *,
        gemini_configured: bool,
        gemini_model: str,
        ollama_online: bool,
        ollama_detail: str,
        antigravity_live: bool,
        antigravity_detail: str,
        budget: dict[str, Any],
        local_tts_available: bool,
    ) -> dict[str, dict[str, Any]]:
        cap_reached = bool(budget.get("cap_reached", False))
        cap_usd = float(budget.get("monthly_cap_usd", DEFAULT_MONTHLY_SPEND_CAP_USD))

        def _cloud_tier(tier: str, ready_detail: str) -> dict[str, Any]:
            label = self.TIER_LABELS[tier]
            if not gemini_configured:
                return {
                    "available": False,
                    "status": "unconfigured",
                    "label": label,
                    "cooldown_sec": 0,
                    "detail": "Set GEMINI_API_KEY or save key",
                }
            if cap_reached:
                return {
                    "available": False,
                    "status": "cap_reached",
                    "label": label,
                    "cooldown_sec": 0,
                    "detail": f"Spend cap (${cap_usd:.2f}/mo) hit",
                }
            rem, cd_detail = self.get_cooldown_remaining(tier)
            if rem > 0:
                return {
                    "available": False,
                    "status": "cooldown",
                    "label": label,
                    "cooldown_sec": rem,
                    "detail": cd_detail or f"Rate limited ({rem}s)",
                }
            return {
                "available": True,
                "status": "ready",
                "label": label,
                "cooldown_sec": 0,
                "detail": ready_detail,
            }

        local_rem, local_cd_detail = self.get_cooldown_remaining("tts_local")
        if not local_tts_available:
            tts_local_entry = {
                "available": False,
                "status": "offline",
                "label": self.TIER_LABELS["tts_local"],
                "cooldown_sec": 0,
                "detail": "Install uvx/edge-tts + ffmpeg",
            }
        elif local_rem > 0:
            tts_local_entry = {
                "available": False,
                "status": "cooldown",
                "label": self.TIER_LABELS["tts_local"],
                "cooldown_sec": local_rem,
                "detail": local_cd_detail or "Local TTS error cooldown",
            }
        else:
            tts_local_entry = {
                "available": True,
                "status": "ready",
                "label": self.TIER_LABELS["tts_local"],
                "cooldown_sec": 0,
                "detail": "edge-tts (AvaMultilingualNeural)",
            }

        return {
            "gemini": _cloud_tier("gemini", f"{gemini_model} ready"),
            "tts_ursa": _cloud_tier("tts_ursa", "Gemini 3 Ursa ready"),
            "tts_aoede": _cloud_tier("tts_aoede", "Gemini 2.5 Aoede ready"),
            "tts_local": tts_local_entry,
            "gemma": {
                "available": bool(ollama_online),
                "status": "ready" if ollama_online else "offline",
                "label": self.TIER_LABELS["gemma"],
                "cooldown_sec": 0,
                "detail": ollama_detail,
            },
            "antigravity": {
                "available": bool(antigravity_live),
                "status": "ready" if antigravity_live else "offline",
                "label": self.TIER_LABELS["antigravity"],
                "cooldown_sec": 0,
                "detail": antigravity_detail,
            },
        }


_WORD_NUMBERS: dict[str, int] = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "forty-five": 45,
    "sixty": 60,
}

_TIMER_TRIGGER_RE = re.compile(r"\b(timer|alarm|countdown|remind\s+me)\b", re.IGNORECASE)
_TIMER_CANCEL_RE = re.compile(
    r"(?:\b(?:cancel|stop|clear|delete|remove|dismiss|abort|kill|end|reset|turn\s+off|shut\s+off)\b.*\b(?:timers?|alarms?|countdowns?)\b"
    r"|\b(?:timers?|alarms?|countdowns?)\s+(?:off|cancel(?:ed|led)?|stop)\b)",
    re.IGNORECASE,
)
_ACTIVE_TIMER_CANCEL_RE = re.compile(
    r"(?:\b(?:cancel|stop|clear|delete|remove|dismiss|abort|kill|end|reset|turn\s+off|shut\s+off)\b"
    r"(?:\s+\w+){0,3}\s+\b(?:diners?|tuners?|time|clocks?|countdowns?)\b"
    r"|\b(?:cancel|stop|clear|delete|remove|dismiss|abort|kill|end)\s+(?:it|that|this)\b"
    r"|\b(?:turn|shut)\s+(?:it|that)\s+off\b"
    r"|\bnever\s*mind\b[\s,]*(?:cancel|stop|clear|turn\s+it\s+off)\b)",
    re.IGNORECASE,
)
_DURATION_PART_RE = re.compile(
    r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty-five|forty|sixty|an?)\s*"
    r"(hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)\b",
    re.IGNORECASE,
)


def is_timer_cancel_command(prompt: str, *, has_active_timer: bool = False) -> bool:
    """Return True for spoken timer cancel phrases, including STT homophones & short follow-ups when a timer is active."""
    text = (prompt or "").strip()
    if not text:
        return False
    if _TIMER_CANCEL_RE.search(text):
        return True
    if has_active_timer and _ACTIVE_TIMER_CANCEL_RE.search(text):
        return True
    return False


def _format_duration_human(total_sec: int) -> str:
    sec = max(1, int(total_sec))
    hours, rem = divmod(sec, 3600)
    minutes, seconds = divmod(rem, 60)
    parts: list[str] = []
    if hours:
        parts.append(f"{hours} hr" if hours == 1 else f"{hours} hrs")
    if minutes:
        parts.append(f"{minutes} min" if minutes == 1 else f"{minutes} min")
    if seconds:
        parts.append(f"{seconds} sec")
    return " ".join(parts) or f"{sec} sec"


def parse_timer_command(prompt: str) -> tuple[int, str] | None:
    """Parse spoken timer commands like 'set a 5 minute timer' into `(duration_sec, label)`."""
    text = (prompt or "").strip()
    if not text or not _TIMER_TRIGGER_RE.search(text):
        return None
    matches = list(_DURATION_PART_RE.finditer(text))
    if not matches:
        return None

    total_sec = 0
    for m in matches:
        raw_num = m.group(1).lower()
        unit = m.group(2).lower()
        val = int(raw_num) if raw_num.isdigit() else _WORD_NUMBERS.get(raw_num, 0)
        if val <= 0:
            continue
        if unit.startswith("h"):
            total_sec += val * 3600
        elif unit.startswith("m"):
            total_sec += val * 60
        else:
            total_sec += val

    if total_sec <= 0 or total_sec > 24 * 3600:
        return None

    label = ""
    for_label = re.search(r"\b(?:timer|alarm)\s+(?:for|called|named)\s+([a-zA-Z][a-zA-Z0-9\s'-]{1,28})$", text, re.IGNORECASE)
    if for_label:
        candidate = for_label.group(1).strip()
        if not _DURATION_PART_RE.search(candidate):
            label = candidate
    return total_sec, label


@dataclass
class VoiceTimer:
    id: int
    label: str
    duration_sec: int
    created_at: str
    fires_at_epoch: float
    fired: bool = False
    acknowledged: bool = False

    def to_dict(self, *, now_epoch: float | None = None) -> dict[str, Any]:
        cur = time.time() if now_epoch is None else now_epoch
        remaining = max(0, int(round(self.fires_at_epoch - cur)))
        is_fired = self.fired or (cur >= self.fires_at_epoch)
        return {
            "id": self.id,
            "label": self.label,
            "duration_sec": self.duration_sec,
            "remaining_sec": 0 if is_fired else remaining,
            "created_at": self.created_at,
            "fires_at_epoch": self.fires_at_epoch,
            "fired": is_fired,
            "acknowledged": self.acknowledged,
        }


class TimerManager:
    """Thread-safe voice timer manager with optional SQLite persistence (`voice_timers`)."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._next_id = 1
        self._timers: dict[int, VoiceTimer] = {}
        self.db_path: Path | None = Path(db_path) if db_path is not None else None
        if self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_schema()
            self._load_persisted()

    def _connect(self) -> sqlite3.Connection:
        assert self.db_path is not None
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS voice_timers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    label TEXT NOT NULL,
                    duration_sec INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    fires_at_epoch REAL NOT NULL,
                    fired INTEGER NOT NULL DEFAULT 0,
                    acknowledged INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.commit()

    def _load_persisted(self) -> None:
        with self._lock, self._connect() as conn:
            max_row = conn.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM voice_timers").fetchone()
            max_id = int(max_row["max_id"]) if max_row else 0
            self._next_id = max_id + 1
            rows = conn.execute(
                "SELECT id, label, duration_sec, created_at, fires_at_epoch, fired, acknowledged "
                "FROM voice_timers WHERE acknowledged = 0 ORDER BY fires_at_epoch ASC"
            ).fetchall()
            for r in rows:
                t = VoiceTimer(
                    id=int(r["id"]),
                    label=str(r["label"]),
                    duration_sec=int(r["duration_sec"]),
                    created_at=str(r["created_at"]),
                    fires_at_epoch=float(r["fires_at_epoch"]),
                    fired=bool(r["fired"]),
                    acknowledged=bool(r["acknowledged"]),
                )
                self._timers[t.id] = t

    def create(self, duration_sec: int, label: str = "", *, now_epoch: float | None = None) -> VoiceTimer:
        dur = max(1, int(duration_sec))
        cur = time.time() if now_epoch is None else float(now_epoch)
        now_iso = datetime.now(tz=timezone.utc).isoformat(timespec="seconds")
        cleaned_label = label.strip() or f"{_format_duration_human(dur)} timer"
        fires_at = cur + dur
        with self._lock:
            if self.db_path is not None:
                with self._connect() as conn:
                    cursor = conn.execute(
                        """
                        INSERT INTO voice_timers (label, duration_sec, created_at, fires_at_epoch, fired, acknowledged)
                        VALUES (?, ?, ?, ?, 0, 0)
                        """,
                        (cleaned_label, dur, now_iso, fires_at),
                    )
                    tid = int(cursor.lastrowid)
                    conn.commit()
                self._next_id = max(self._next_id, tid + 1)
            else:
                tid = self._next_id
                self._next_id += 1
            timer = VoiceTimer(
                id=tid,
                label=cleaned_label,
                duration_sec=dur,
                created_at=now_iso,
                fires_at_epoch=fires_at,
            )
            self._timers[tid] = timer
        log_event("bridge.timers", logging.INFO, f"Created timer #{tid}: {cleaned_label} ({dur}s)", event="timer.create", timer_id=tid)
        return timer

    def list_active(self, *, now_epoch: float | None = None) -> list[dict[str, Any]]:
        cur = time.time() if now_epoch is None else float(now_epoch)
        newly_fired_ids: list[int] = []
        with self._lock:
            out: list[dict[str, Any]] = []
            for t in self._timers.values():
                if cur >= t.fires_at_epoch and not t.fired:
                    t.fired = True
                    newly_fired_ids.append(t.id)
                if not t.acknowledged:
                    out.append(t.to_dict(now_epoch=cur))
            if newly_fired_ids and self.db_path is not None:
                with self._connect() as conn:
                    conn.executemany(
                        "UPDATE voice_timers SET fired = 1 WHERE id = ?",
                        [(tid,) for tid in newly_fired_ids],
                    )
                    conn.commit()
            out.sort(key=lambda item: item["fires_at_epoch"])
            return out

    def pop_fired(self, *, now_epoch: float | None = None) -> list[dict[str, Any]]:
        cur = time.time() if now_epoch is None else float(now_epoch)
        fired_items: list[dict[str, Any]] = []
        acked_ids: list[int] = []
        with self._lock:
            for t in self._timers.values():
                if cur >= t.fires_at_epoch and not t.acknowledged:
                    t.fired = True
                    t.acknowledged = True
                    acked_ids.append(t.id)
                    fired_items.append(t.to_dict(now_epoch=cur))
            if acked_ids and self.db_path is not None:
                with self._connect() as conn:
                    conn.executemany(
                        "UPDATE voice_timers SET fired = 1, acknowledged = 1 WHERE id = ?",
                        [(tid,) for tid in acked_ids],
                    )
                    conn.commit()
        return fired_items

    def delete(self, timer_id: int) -> bool:
        with self._lock:
            removed = self._timers.pop(timer_id, None) is not None
            if self.db_path is not None:
                with self._connect() as conn:
                    cur = conn.execute("DELETE FROM voice_timers WHERE id = ?", (timer_id,))
                    conn.commit()
                    removed = removed or (cur.rowcount > 0)
            return removed

    def clear_active(self) -> int:
        """Cancel and remove all active timers (both in memory and SQLite)."""
        with self._lock:
            count = sum(1 for t in self._timers.values() if not t.acknowledged)
            self._timers.clear()
            if self.db_path is not None:
                with self._connect() as conn:
                    cur = conn.execute("DELETE FROM voice_timers WHERE acknowledged = 0")
                    conn.commit()
                    count = max(count, int(cur.rowcount or 0))
        if count:
            log_event("bridge.timers", logging.INFO, f"Cleared {count} active timer(s)", event="timer.clear", count=count)
        return count


_CALENDAR_CUES = (
    "my calendar",
    "on my calendar",
    "the calendar",
    "on calendar",
    "calendar today",
    "calendar tomorrow",
    "calendar yesterday",
    "calendar this",
    "calendar next",
    "calendar on",
    "calendar for",
    "personal calendar",
    "work calendar",
    "family calendar",
    "upcoming events",
    "my schedule",
    "schedule today",
    "schedule tomorrow",
    "schedule this",
    "schedule next",
    "schedule for",
    "next meeting",
    "meetings today",
    "meetings tomorrow",
    "appointments",
)
_TASKS_CUES = (
    "my tasks",
    "tasks list",
    "task list",
    "to-do",
    "todo",
    "to do list",
    "open tasks",
    "google tasks",
    "on my list",
    "what tasks",
)
_GMAIL_CUES = (
    "unread email",
    "unread emails",
    "check my email",
    "check my gmail",
    "my email",
    "my inbox",
    "recent emails",
    "new emails",
    "any new mail",
    "any emails",
)
_GDRIVE_CUES = (
    "google drive",
    "my drive",
    "on drive",
    "in drive",
    "drive files",
    "recent files",
    "my files",
    "search drive",
    "find file",
)

_CALENDAR_WORD_RE = re.compile(r"\bcalendar\b", re.IGNORECASE)
_CALENDAR_POSSESSIVE_RE = re.compile(r"\b[a-z]+(?:'s|’s)\s+calendar\b", re.IGNORECASE)
_CALENDAR_CONTEXT_RE = re.compile(
    r"\b(what|whats|what's|check|show|any|have|today|tomorrow|yesterday|week|weekend|"
    r"mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:r|rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|"
    r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|\d{1,2}/\d{1,2})\b",
    re.IGNORECASE,
)


def detect_workspace_intent(prompt: str) -> str | None:
    lower = f" {(prompt or '').lower()} "
    if any(cue in lower for cue in _CALENDAR_CUES):
        return "calendar"
    if _CALENDAR_POSSESSIVE_RE.search(lower):
        return "calendar"
    if _CALENDAR_WORD_RE.search(lower) and _CALENDAR_CONTEXT_RE.search(lower):
        return "calendar"
    if any(cue in lower for cue in _TASKS_CUES):
        return "tasks"
    if any(cue in lower for cue in _GMAIL_CUES):
        return "gmail"
    if any(cue in lower for cue in _GDRIVE_CUES):
        return "gdrive"
    return None


def _summarize_cli_lines(stdout: str, fallback: str, max_items: int = 3) -> str:
    raw = (stdout or "").strip()
    if not raw:
        return fallback
    try:
        parsed = json.loads(raw)
        items: list[Any] = []
        if isinstance(parsed, list):
            items = parsed
        elif isinstance(parsed, dict):
            for key in ("items", "events", "messages", "files", "results"):
                if isinstance(parsed.get(key), list):
                    items = parsed[key]
                    break
        if isinstance(items, list):
            if not items:
                return fallback
            titles: list[str] = []
            for item in items[:max_items]:
                if isinstance(item, dict):
                    label = (
                        item.get("summary")
                        or item.get("subject")
                        or item.get("name")
                        or item.get("snippet")
                        or item.get("title")
                    )
                    if label:
                        titles.append(str(label).strip())
            if titles:
                count_prefix = f"{len(items)} item(s): " if len(items) > 1 else ""
                return f"{count_prefix}{'; '.join(titles)}."
    except json.JSONDecodeError:
        pass
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if not lines:
        return fallback
    return " | ".join(lines[:max_items])[:260]


def _format_calendar_events_json(stdout: str, day_label: str = "today", max_items: int = 4) -> str:
    raw = (stdout or "").strip()
    if not raw:
        return f"You have no events on your calendar {day_label}."
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return _summarize_cli_lines(raw, f"You have no events on your calendar {day_label}.", max_items=max_items)

    events = parsed if isinstance(parsed, list) else (parsed.get("items") or parsed.get("events") or []) if isinstance(parsed, dict) else []
    if not isinstance(events, list) or not events:
        return f"You have no events on your calendar {day_label}."

    timed: list[tuple[str, str]] = []
    all_day: list[str] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        summary = str(ev.get("summary") or "Untitled event").strip()
        start_obj = ev.get("start") if isinstance(ev.get("start"), dict) else {}
        start_dt = str(start_obj.get("dateTime") or "").strip()
        if start_dt:
            time_label = ""
            try:
                dt = datetime.fromisoformat(start_dt.replace("Z", "+00:00")).astimezone()
                time_label = dt.strftime("%I:%M %p").lstrip("0")
            except ValueError:
                time_label = start_dt
            timed.append((start_dt, f"{time_label}: {summary}" if time_label else summary))
        else:
            all_day.append(f"All day: {summary}")

    timed.sort(key=lambda item: item[0])
    ordered = [label for _, label in timed] + all_day
    if not ordered:
        return f"You have no events on your calendar {day_label}."

    shown = ordered[:max_items]
    prefix = f"{len(ordered)} event(s) {day_label}: " if len(ordered) > 1 else f"1 event {day_label}: "
    return f"{prefix}{'; '.join(shown)}."


def _parse_gmail_search_table(stdout: str, max_items: int = 3) -> str:
    """Parse `gmail readonly search` fixed-width table output into a spoken summary."""
    raw = (stdout or "").strip()
    if not raw or "no messages" in raw.lower():
        return "You have no unread emails."

    lines = [ln.rstrip() for ln in raw.splitlines() if ln.strip()]
    sep_idx = -1
    for i, ln in enumerate(lines):
        if re.match(r"^-{3,}(\s+-{3,})+$", ln.strip()):
            sep_idx = i
            break
    if sep_idx < 0:
        return _summarize_cli_lines(raw, "You have no unread emails.", max_items=max_items)

    # Extract column spans directly from the dashed separator row (ID / From / Subject / Date).
    spans = [(m.start(), m.end()) for m in re.finditer(r"-+", lines[sep_idx])]
    data_rows = lines[sep_idx + 1 :]
    if not data_rows:
        return "You have no unread emails."

    summaries: list[str] = []
    for row in data_rows[:max_items]:
        if len(spans) >= 3:
            frm_s, frm_e = spans[1]
            sub_s, sub_e = spans[2]
            sender = row[frm_s:frm_e].strip()
            subject = row[sub_s:sub_e].strip()
            # Drop trailing angle-bracket email snippet like "Google Payments <payments-n..."
            sender = re.sub(r"\s*<.*$", "", sender).strip()
            if sender and subject:
                summaries.append(f"{sender} - {subject}")
            elif subject or sender:
                summaries.append(subject or sender)
        else:
            summaries.append(row.strip()[:80])

    if not summaries:
        return "You have no unread emails."
    count = len(data_rows)
    noun = "unread email" if count == 1 else "unread emails"
    return f"You have {count} {noun}: {'; '.join(summaries)}."


def _extract_drive_search_term(prompt: str) -> str:
    text = (prompt or "").strip()
    patterns = (
        r"(?:search|find|look\s+for)\s+(?:my\s+)?(?:google\s+)?drive\s+(?:for\s+)?[\"']?([^\"'?.!]+?)[\"']?$",
        r"(?:find|search\s+for)\s+(?:the\s+)?(?:file\s+)?[\"']?([^\"'?.!]+?)[\"']?\s+(?:in|on)\s+(?:my\s+)?(?:google\s+)?drive",
    )
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            term = m.group(1).strip()
            if term and term.lower() not in ("files", "my files", "recent files", "anything"):
                return term
    return ""


def lookup_google_calendar(timeout_sec: float = 8.0, *, prompt: str = "") -> str | None:
    """24/7 Google Calendar lookup via standalone OAuth2 (all 16 calendars + natural dates), with CLI fallback."""
    try:
        oauth_summary = get_default_workspace_client().lookup_calendar(prompt=prompt)
        if oauth_summary is not None:
            return oauth_summary
    except Exception as exc:
        log_event("bridge.workspace", logging.WARNING, f"OAuth2 calendar lookup error: {exc}", event="workspace.gcalendar_oauth_error")

    cli = shutil.which("gcalendar")
    if not cli:
        return None
    wants_tomorrow = "tomorrow" in (prompt or "").lower()
    if wants_tomorrow:
        target_date = (datetime.now().astimezone() + timedelta(days=1)).strftime("%Y-%m-%d")
        cmd = [cli, "readonly", "events", "--date", target_date, "--max", "10", "--json"]
        day_label = "tomorrow"
    else:
        cmd = [cli, "readonly", "today", "--json"]
        day_label = "today"
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        log_event(
            "bridge.workspace",
            logging.WARNING,
            f"gcalendar CLI failed (rc={proc.returncode}): {(proc.stderr or '')[:160]}",
            event="workspace.gcalendar_error",
        )
        return None
    return _format_calendar_events_json(proc.stdout, day_label=day_label)


def lookup_gmail_unread(timeout_sec: float = 8.0, *, prompt: str = "") -> str | None:
    """24/7 Gmail unread lookup via standalone OAuth2 (`token_gmail.json`), falling back to `gmail` CLI."""
    try:
        oauth_summary = get_default_workspace_client().lookup_gmail_unread(prompt=prompt)
        if oauth_summary is not None:
            return oauth_summary
    except Exception as exc:
        log_event("bridge.workspace", logging.WARNING, f"OAuth2 gmail lookup error: {exc}", event="workspace.gmail_oauth_error")

    cli = shutil.which("gmail")
    if not cli:
        return None
    try:
        proc = subprocess.run(
            [cli, "readonly", "search", "is:unread", "--max", "5"],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        log_event(
            "bridge.workspace",
            logging.WARNING,
            f"gmail CLI failed (rc={proc.returncode}): {(proc.stderr or '')[:160]}",
            event="workspace.gmail_error",
        )
        return None
    return _parse_gmail_search_table(proc.stdout)


def lookup_google_drive(timeout_sec: float = 8.0, *, prompt: str = "") -> str | None:
    """24/7 Google Drive lookup via standalone OAuth2 (`token_calendar_drive.json`), falling back to `gdrive` CLI."""
    try:
        oauth_summary = get_default_workspace_client().lookup_drive(prompt=prompt)
        if oauth_summary is not None:
            return oauth_summary
    except Exception as exc:
        log_event("bridge.workspace", logging.WARNING, f"OAuth2 drive lookup error: {exc}", event="workspace.gdrive_oauth_error")

    cli = shutil.which("gdrive")
    if not cli:
        return None
    search_term = _extract_drive_search_term(prompt)
    if search_term:
        cmd = [cli, "readonly", "search", "--name-contains", search_term, "--max", "5", "--json"]
        empty_msg = f"I couldn't find any Google Drive files matching {search_term}."
        prefix_fmt = f"Found Google Drive files matching {search_term}: "
    else:
        cmd = [cli, "readonly", "recent", "--max", "5", "--json"]
        empty_msg = "You have no recent Google Drive files."
        prefix_fmt = "Your recent Google Drive files are: "
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        log_event(
            "bridge.workspace",
            logging.WARNING,
            f"gdrive CLI failed (rc={proc.returncode}): {(proc.stderr or '')[:160]}",
            event="workspace.gdrive_error",
        )
        return None
    raw = (proc.stdout or "").strip()
    if not raw:
        return empty_msg
    try:
        parsed = json.loads(raw)
        items = parsed if isinstance(parsed, list) else (parsed.get("files") or parsed.get("items") or []) if isinstance(parsed, dict) else []
        names = [str(it.get("name")).strip() for it in items[:4] if isinstance(it, dict) and it.get("name")]
        if not names:
            return empty_msg
        return f"{prefix_fmt}{', '.join(names)}."
    except json.JSONDecodeError:
        return _summarize_cli_lines(raw, empty_msg, max_items=4)


def lookup_google_tasks(*, prompt: str = "") -> str | None:
    """24/7 Google Tasks lookup via standalone OAuth2 (`token_tasks.json`)."""
    try:
        return get_default_workspace_client().lookup_tasks(prompt=prompt)
    except Exception as exc:
        log_event("bridge.workspace", logging.WARNING, f"OAuth2 tasks lookup error: {exc}", event="workspace.tasks_oauth_error")
        return None


_TYPOGRAPHIC_TRANS = str.maketrans(
    {
        "\u2014": " - ",
        "\u2013": " - ",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2026": "...",
        "\u00b0": "",
        "\u00b7": " - ",
        "\u2022": " - ",
        "\u00a0": " ",
    }
)


def _ascii_header(value: str, max_len: int = 240) -> str:
    """Sanitize a string into a safe single-line ASCII HTTP header value."""
    normalized = (value or "").translate(_TYPOGRAPHIC_TRANS)
    cleaned = " ".join(normalized.split())
    ascii_only = cleaned.encode("ascii", errors="ignore").decode("ascii").strip()
    if len(ascii_only) > max_len:
        ascii_only = ascii_only[:max_len].rstrip()
    return ascii_only


def is_hermes_sidecar_active(
    heartbeat_path: Path | str | None = None,
    max_age_sec: float = HERMES_HEARTBEAT_MAX_AGE_SEC,
    now_epoch: float | None = None,
) -> bool:
    """Return True if the Hermes Desktop Sidecar heartbeat is live (ls_reachable and within max_age_sec)."""
    if heartbeat_path == "":
        return False
    path = Path(heartbeat_path) if heartbeat_path is not None else DEFAULT_HERMES_HEARTBEAT_PATH
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict) or not bool(data.get("ls_reachable")):
        return False
    raw_epoch = data.get("updated_epoch")
    if raw_epoch is None:
        return False
    try:
        updated_epoch = float(raw_epoch)
    except (TypeError, ValueError):
        return False
    current = time.time() if now_epoch is None else float(now_epoch)
    age = current - updated_epoch
    return age <= float(max_age_sec) and age >= -60.0


def find_agy_binary() -> str | None:
    """Locate the standalone Antigravity `agy` CLI binary if installed and executable."""
    which = shutil.which("agy")
    if which and os.access(which, os.X_OK):
        return which
    local_bin = Path.home() / ".local" / "bin" / "agy"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return str(local_bin)
    return None


def _truncate_text(text: str, max_len: int) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_len:
        return cleaned
    if max_len <= 3:
        return cleaned[:max_len]
    cut = cleaned[: max_len - 3].rstrip()
    if " " in cut and len(cut) > max_len // 2:
        word_cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
        if word_cut:
            cut = word_cut
    return f"{cut}..."


def _clean_ascii_text(text: str) -> str:
    """Strip markdown and non-ASCII glyphs into clean single-line printable ASCII."""
    normalized = (text or "").translate(_TYPOGRAPHIC_TRANS)
    stripped = _MARKDOWN_STRIP_RE.sub("", normalized)
    stripped = re.sub(r"^\s*[-+]\s+", "", stripped, flags=re.MULTILINE)
    collapsed = " ".join(stripped.split())
    return collapsed.encode("ascii", errors="ignore").decode("ascii").strip()


_FILLER_PREFIX_RE = re.compile(
    r"^(?:(?:sure|of course|certainly|absolutely|confirmed|yes|yeah|well|actually|great question|good question|here(?:'s| is)(?: the answer)?|okay|ok)\s*[,!:.\-]+\s*)+",
    re.IGNORECASE,
)

_WEATHER_PROMPT_RE = re.compile(
    r"\b(?:weather|forecast|temperature|temperatures|how\s+(?:hot|cold|warm|chilly)|rain\s+(?:tonight|today|tomorrow|forecast)|snow\s+(?:tonight|today|tomorrow|forecast)|wind\s+chill|heat\s+index|will\s+it\s+(?:rain|snow)|is\s+it\s+(?:raining|snowing|cold|hot))\b",
    re.IGNORECASE,
)

_WEATHER_CITY_IN_PROMPT_RE = re.compile(
    r"\b(?:in|for|at)\s+([a-zA-Z][a-zA-Z.'-]*(?:\s+[a-zA-Z][a-zA-Z.'-]*){0,2}?)(?=\s+(?:tonight|today|tomorrow|this|next|right\s+now|now|currently|please|weather|forecast)\b|[?,!.]|$)",
    re.IGNORECASE,
)
_WEATHER_NON_CITY_WORDS = frozenset(
    {
        "the",
        "my",
        "our",
        "a",
        "an",
        "morning",
        "evening",
        "afternoon",
        "night",
        "tonight",
        "today",
        "tomorrow",
        "area",
        "general",
        "fahrenheit",
        "celsius",
        "degrees",
        "weather",
        "forecast",
    }
)

_WEATHER_CONDITIONS: tuple[tuple[str, str], ...] = (
    ("thunderstorms", "Storms"),
    ("thunderstorm", "Storms"),
    ("mostly clear", "Mostly Clear"),
    ("partly cloudy", "Partly Cloudy"),
    ("mostly cloudy", "Mostly Cloudy"),
    ("partly sunny", "Partly Sunny"),
    ("mostly sunny", "Mostly Sunny"),
    ("clear skies", "Clear"),
    ("clear sky", "Clear"),
    ("clear", "Clear"),
    ("sunny", "Sunny"),
    ("overcast", "Overcast"),
    ("cloudy", "Cloudy"),
    ("clouds", "Cloudy"),
    ("heavy rain", "Heavy Rain"),
    ("light rain", "Light Rain"),
    ("rainy", "Rain"),
    ("rain", "Rain"),
    ("showers", "Showers"),
    ("drizzle", "Drizzle"),
    ("snowy", "Snow"),
    ("snow", "Snow"),
    ("flurries", "Flurries"),
    ("foggy", "Fog"),
    ("fog", "Fog"),
    ("breezy", "Breezy"),
    ("windy", "Windy"),
    ("humid", "Humid"),
    ("chilly", "Chilly"),
    ("cool", "Cool"),
    ("mild", "Mild"),
    ("warm", "Warm"),
    ("hot", "Hot"),
)

_FACT_PROMPT_RE = re.compile(
    r"\b(?:how\s+many|how\s+much|how\s+tall|how\s+far|how\s+long|how\s+old|convert|what\s+is|what's|whats|equals|times|divided\s+by|plus|minus|percent|square\s+root)\b",
    re.IGNORECASE,
)

_UNIT_EQUIV_RE = re.compile(
    r"(?:there\s+(?:are|is)\s+)?(\d+(?:,\d{3})*(?:\.\d+)?)\s+([a-zA-Z]+)\s+(?:in|make|makes|per)\s+(?:a|an|one|1)\s+([a-zA-Z]+)\b",
    re.IGNORECASE,
)

_FACT_IS_NUMBER_RE = re.compile(
    r"(?:\b(?:is|equals|be|about|approximately|roughly)\b|=)\s+(\$?-?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:%|inches|inch|feet|foot|ft|cm|mm|meters?|m|km|miles?|mi|lbs?|pounds?|kg|oz|ounces?|grams?|g|hours?|hrs?|minutes?|mins?|seconds?|secs?|days?|weeks?|months?|years?|dollars?|[CF]))?)(?=\b|[.,!?\s]|$)",
    re.IGNORECASE,
)


def _format_timer_clock(duration_sec: int) -> str:
    sec = max(1, int(duration_sec))
    hours, rem = divmod(sec, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def _format_card_summary(
    text: str,
    fallback_subtitle: str = "",
    *,
    max_headline: int = 22,
    max_subtitle: int = 48,
) -> tuple[str, str]:
    """Split a reply into concise AMOLED card headline and subtitle."""
    cleaned = _FILLER_PREFIX_RE.sub("", _clean_ascii_text(text)).strip()
    if not cleaned:
        return "Lyra Reply"[:max_headline], _truncate_text(_clean_ascii_text(fallback_subtitle), max_subtitle)

    words = cleaned.split(" ")
    headline_words: list[str] = []
    idx = 0
    while idx < len(words):
        word = words[idx]
        candidate = " ".join(headline_words + [word])
        if len(candidate) <= max_headline:
            headline_words.append(word)
            idx += 1
        else:
            break

    if headline_words:
        headline = " ".join(headline_words).rstrip(",;:-")
        remainder = " ".join(words[idx:]).strip()
    else:
        headline = _truncate_text(cleaned, max_headline)
        remainder = cleaned[len(headline) :].strip()

    subtitle = _truncate_text(remainder, max_subtitle) if remainder else _truncate_text(_clean_ascii_text(fallback_subtitle), max_subtitle)
    return headline[:max_headline], subtitle[:max_subtitle]


def _extract_weather_city(prompt: str, home_city: str = "") -> str:
    cleaned_prompt = _clean_ascii_text(prompt)
    for m in _WEATHER_CITY_IN_PROMPT_RE.finditer(cleaned_prompt):
        candidate = m.group(1).strip(" ,.!?")
        tokens = [tok.lower() for tok in candidate.split()]
        if not tokens or any(tok in _WEATHER_NON_CITY_WORDS for tok in tokens):
            continue
        return candidate.title() if candidate.islower() else candidate
    home = _clean_ascii_text(home_city)
    if home:
        return home.split(",")[0].strip()
    return ""


def _fmt_temp_token(num_str: str, unit: str) -> str:
    tok = num_str.strip()
    if tok.lower().endswith("s"):
        return f"{tok} {unit}"
    return f"{tok}{unit}"


def _extract_weather_card(prompt: str, reply: str, home_city: str = "") -> dict[str, str]:
    cleaned = _clean_ascii_text(reply)
    lower = cleaned.lower()
    city = _extract_weather_city(prompt, home_city)
    title = _truncate_text(f"{city} Weather", 24) if city else "Weather"

    unit = "C" if (re.search(r"\bcelsius\b|\b-?\d{1,3}\s*C\b", cleaned, re.IGNORECASE) and not re.search(r"\bfahrenheit\b|\b-?\d{1,3}\s*F\b", cleaned, re.IGNORECASE)) else "F"

    high_m = re.search(
        r"\bhighs?\s+(?:of\s+|near\s+|around\s+|in\s+the\s+|reaching\s+)?(?:upper\s+|mid[-\s]|lower\s+|low\s+)?(-?\d{1,3}s?)\s*(?:degrees?\s*)?(?:F|C|Fahrenheit|Celsius)?\b",
        cleaned,
        re.IGNORECASE,
    )
    low_m = re.search(
        r"\b(?:lows?|dip(?:ping)?|drop(?:ping)?|down)\s+(?:to\s+|of\s+|near\s+|around\s+|into\s+the\s+|in\s+the\s+)?(?:a\s+low\s+of\s+)?(?:upper\s+|mid[-\s]|lower\s+|low\s+)?(-?\d{1,3}s?)\s*(?:degrees?\s*)?(?:F|C|Fahrenheit|Celsius)?\b",
        cleaned,
        re.IGNORECASE,
    )
    high_temp = _fmt_temp_token(high_m.group(1), unit) if high_m else ""
    low_temp = _fmt_temp_token(low_m.group(1), unit) if low_m else ""

    primary_temp = ""
    curr_m = re.search(
        r"\b(?:currently|right\s+now|around|about|near|expect(?:ing)?|is|at)\s+(?:the\s+)?(?:upper\s+|mid[-\s]|lower\s+|low\s+)?(-?\d{1,3}s?)\s*(?:degrees?\s*)?(?:F|C|Fahrenheit|Celsius)\b",
        cleaned,
        re.IGNORECASE,
    )
    if curr_m:
        primary_temp = _fmt_temp_token(curr_m.group(1), unit)
    else:
        any_temp_m = re.search(
            r"(?<!\d)(-?\d{1,3}s?)\s*(?:degrees?\s*(?:F|C|Fahrenheit|Celsius)?|(?:F|C)\b)",
            cleaned,
            re.IGNORECASE,
        )
        if any_temp_m:
            primary_temp = _fmt_temp_token(any_temp_m.group(1), unit)
        else:
            decade_m = re.search(
                r"\b(?:temperatures?\s+(?:in\s+the\s+)?|in\s+the\s+|into\s+the\s+)(?:upper\s+|mid[-\s]|lower\s+|low\s+)?(\d{2}s)\b",
                cleaned,
                re.IGNORECASE,
            )
            if decade_m:
                primary_temp = _fmt_temp_token(decade_m.group(1), unit)
            elif high_temp:
                primary_temp = high_temp
            elif low_temp:
                primary_temp = low_temp

    condition = ""
    for phrase, label in _WEATHER_CONDITIONS:
        if re.search(rf"\b{re.escape(phrase)}\b", lower):
            condition = label
            break

    if primary_temp and condition:
        val_candidate = f"{primary_temp} - {condition}"
        if len(val_candidate) > 22:
            short_cond = (
                condition.replace("Partly ", "Ptly ")
                .replace("Mostly ", "Mstly ")
                .replace("Heavy ", "")
                .replace("Light ", "")
            )
            val_candidate = f"{primary_temp} - {short_cond}"
        value = _truncate_text(val_candidate, 22)
    elif primary_temp:
        value = _truncate_text(primary_temp, 22)
    elif condition:
        value = _truncate_text(condition, 22)
    else:
        value, _ = _format_card_summary(cleaned, max_headline=22, max_subtitle=48)

    sub_parts: list[str] = []
    if high_temp and low_temp:
        sub_parts.append(f"High {high_temp} / Low {low_temp}")
    elif low_temp and low_temp != primary_temp:
        sub_parts.append(f"Low {low_temp}")
    elif high_temp and high_temp != primary_temp:
        sub_parts.append(f"High {high_temp}")

    wind_m = re.search(
        r"\b((?:light|calm|gentle|moderate|strong|gusty|brisk)\s+(?:(?:north|south|east|west|northwest|northeast|southwest|southeast|N|S|E|W|NW|NE|SW|SE)\s+)?(?:winds?|breezes?))\b",
        cleaned,
        re.IGNORECASE,
    )
    if wind_m:
        wind_txt = wind_m.group(1).strip()
        wind_txt = re.sub(r"\bwinds\b", "wind", wind_txt, flags=re.IGNORECASE)
        wind_txt = re.sub(r"\bbreezes\b", "breeze", wind_txt, flags=re.IGNORECASE)
        sub_parts.append(wind_txt[0].upper() + wind_txt[1:])
    else:
        wind_speed_m = re.search(
            r"\bwinds?\s+(?:from\s+the\s+[a-z]+\s+)?(?:at\s+|around\s+|up\s+to\s+)?(\d+(?:-\d+)?\s*(?:mph|km/h|kph))\b",
            cleaned,
            re.IGNORECASE,
        )
        if wind_speed_m:
            sub_parts.append(f"Wind {wind_speed_m.group(1)}")

    rain_m = re.search(
        r"\b(\d{1,3}%)\s*(?:chance\s+of\s+)?(rain|showers|storms|snow)\b",
        cleaned,
        re.IGNORECASE,
    )
    if rain_m:
        sub_parts.append(f"{rain_m.group(1)} {rain_m.group(2).lower()}")

    if sub_parts:
        subtitle = _truncate_text(" - ".join(sub_parts), 48)
    else:
        first_clause = re.split(r"(?<=[.!?])\s+", cleaned, maxsplit=1)[0].strip()
        subtitle = _truncate_text(first_clause or "Forecast", 48)

    return {
        "kind": "weather",
        "title": title,
        "value": value,
        "subtitle": subtitle,
    }


def _extract_fact_card(prompt: str, reply: str, title: str) -> dict[str, str] | None:
    cleaned = _FILLER_PREFIX_RE.sub("", _clean_ascii_text(reply)).strip()
    if not cleaned:
        return None
    first_sentence = re.split(r"(?<=[.!?])\s+", cleaned, maxsplit=1)[0].strip()

    # Unit equivalence: "There are 12 inches in a foot!" / "12 inches make a foot!"
    equiv_m = _UNIT_EQUIV_RE.search(first_sentence)
    if equiv_m:
        qty, unit_a, unit_b = equiv_m.group(1), equiv_m.group(2), equiv_m.group(3)
        value = _truncate_text(f"{qty} {unit_a}", 22)
        subtitle = _truncate_text(f"1 {unit_b} = {qty} {unit_a}", 48)
        return {
            "kind": "fact",
            "title": title,
            "value": value,
            "subtitle": subtitle,
        }

    # Explicit factual/numeric/conversion prompt
    if _FACT_PROMPT_RE.search(prompt or ""):
        num_m = _FACT_IS_NUMBER_RE.search(first_sentence)
        if not num_m:
            num_m = re.match(
                r"^(\$?-?\d+(?:,\d{3})*(?:\.\d+)?(?:\s+[a-zA-Z%]+)?)\b",
                first_sentence,
            )
        if num_m:
            candidate_val = " ".join(num_m.group(1).split()).strip(" .,!?")
            if candidate_val and len(candidate_val) <= 22:
                return {
                    "kind": "fact",
                    "title": title,
                    "value": candidate_val,
                    "subtitle": _truncate_text(first_sentence, 48),
                }
    return None


def _extract_workspace_card(kind: str, reply: str) -> dict[str, str]:
    cleaned = _clean_ascii_text(reply)
    titles = {
        "calendar": "Calendar",
        "tasks": "Google Tasks",
        "gmail": "Gmail",
        "drive": "Google Drive",
    }
    title = titles.get(kind, kind.title())
    if ":" in cleaned:
        lead, detail = cleaned.split(":", 1)
        lead_s = re.sub(r"^You have\s+", "", lead.strip(), flags=re.IGNORECASE)
        lead_s = re.sub(r"^Your\s+", "", lead_s, flags=re.IGNORECASE)
        lead_s = re.sub(r"\s+are$", "", lead_s, flags=re.IGNORECASE)
        lead_s = re.sub(r"\(s\)", "s", lead_s)
        detail_s = detail.strip().rstrip(".")
        if lead_s and detail_s:
            return {
                "kind": kind,
                "title": title,
                "value": _truncate_text(lead_s, 22),
                "subtitle": _truncate_text(detail_s, 48),
            }
    val, sub = _format_card_summary(cleaned, fallback_subtitle=title, max_headline=22, max_subtitle=48)
    return {
        "kind": kind,
        "title": title,
        "value": val,
        "subtitle": sub,
    }


def build_pip_card(
    prompt: str,
    reply: str,
    mode: str,
    connector_meta: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Build a crisp, ASCII-safe circular-AMOLED PiP card `{kind, title, value, subtitle}`."""
    meta = connector_meta or {}
    norm_mode = (mode or "text").strip().lower()
    kind_override = str(meta.get("kind") or "").strip().lower()

    # 1. Error cards
    if kind_override == "error" or meta.get("ok") is False:
        err_title = _truncate_text(_clean_ascii_text(str(meta.get("title") or "Lyra")), 24) or "Lyra"
        err_val = _truncate_text(_clean_ascii_text(str(meta.get("value") or "Error")), 22) or "Error"
        err_sub = _truncate_text(_clean_ascii_text(str(meta.get("subtitle") or reply or "Try again")), 48)
        return {
            "kind": "error",
            "title": err_title,
            "value": err_val,
            "subtitle": err_sub,
        }

    # 2. Voice Timers
    if kind_override == "timer" or norm_mode == "timer":
        if meta.get("canceled"):
            return {
                "kind": "timer",
                "title": "Timer Canceled",
                "value": "Cleared",
                "subtitle": "No active timers",
            }
        duration_sec = int(meta.get("duration_sec") or 0)
        label = _clean_ascii_text(str(meta.get("label") or ""))
        value = _format_timer_clock(duration_sec) if duration_sec > 0 else _truncate_text(_clean_ascii_text(reply), 22)
        subtitle = _truncate_text(label, 48) if label else "Running on Bridge"
        return {
            "kind": "timer",
            "title": "Timer Set",
            "value": value[:22],
            "subtitle": subtitle,
        }

    # 3. Google Workspace Connectors
    if kind_override in ("calendar", "tasks", "gmail", "drive"):
        return _extract_workspace_card(kind_override, reply)

    # 4. Antigravity Harness
    if kind_override == "antigravity" or norm_mode == "antigravity":
        task_id = meta.get("task_id")
        status_text = _clean_ascii_text(str(meta.get("status") or reply or "dispatched"))
        val = f"Task #{task_id}" if task_id is not None else "Antigravity"
        return {
            "kind": "antigravity",
            "title": "Antigravity",
            "value": _truncate_text(val, 22),
            "subtitle": _truncate_text(status_text, 48),
        }

    # 5. Weather Cards (Gemini AI Pro or Local Gemma weather answers)
    if _WEATHER_PROMPT_RE.search(prompt or ""):
        home_city = str(meta.get("home_city") or "")
        return _extract_weather_card(prompt, reply, home_city=home_city)

    # 6. Local Gemma & Gemini AI Pro (fact extraction -> crisp general fallback)
    model_used = str(meta.get("model") or "").strip()
    if norm_mode == "gemma":
        default_title = "Local Gemma"
        default_kind = "gemma"
    elif norm_mode == "gemini":
        default_title = "Gemini 4 Helium" if model_used == "gemini-4-helium" else "Gemini Cloud"
        default_kind = "gemini"
    else:
        default_title = _truncate_text(_clean_ascii_text(str(meta.get("title") or "Lyra")), 24) or "Lyra"
        default_kind = "text"

    fact_card = _extract_fact_card(prompt, reply, title=default_title)
    if fact_card is not None:
        return fact_card

    value, subtitle = _format_card_summary(
        reply,
        fallback_subtitle=model_used or default_title,
        max_headline=22,
        max_subtitle=48,
    )
    return {
        "kind": default_kind,
        "title": default_title,
        "value": value,
        "subtitle": subtitle,
    }


def _extract_agy_text(payload: Any) -> str:
    """Extract human-readable summary text from an `agy --print --output-format json` payload."""
    if isinstance(payload, str):
        return payload.strip()
    if isinstance(payload, list):
        parts = [_extract_agy_text(item) for item in payload]
        return "\n".join(p for p in parts if p).strip()
    if isinstance(payload, dict):
        for key in ("result", "response", "text", "output", "summary", "content", "message"):
            val = payload.get(key)
            if val:
                extracted = _extract_agy_text(val)
                if extracted:
                    return extracted
    return ""


def _parse_agy_output(stdout: str) -> tuple[str, str]:
    """Parse `(conversation_id, summary)` from `agy --print --output-format json` stdout."""
    text = stdout.strip()
    if not text:
        return "", ""

    parsed: dict[str, Any] | None = None
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            parsed = obj
    except json.JSONDecodeError:
        for line in reversed(text.splitlines()):
            candidate = line.strip()
            if not candidate.startswith("{"):
                continue
            try:
                obj = json.loads(candidate)
                if isinstance(obj, dict):
                    parsed = obj
                    break
            except json.JSONDecodeError:
                continue

    if parsed is None:
        return "", text[:2000]

    conv_id = ""
    for key in ("conversation_id", "conversationId", "session_id", "sessionId", "id"):
        val = parsed.get(key)
        if isinstance(val, str) and val.strip():
            conv_id = val.strip()
            break
    if not conv_id and isinstance(parsed.get("conversation"), dict):
        nested_id = parsed["conversation"].get("id")
        if isinstance(nested_id, str) and nested_id.strip():
            conv_id = nested_id.strip()

    summary = _extract_agy_text(parsed) or text[:2000]
    return conv_id, summary[:2000]


@dataclass(frozen=True)
class RouteDecision:
    target_mode: str
    confidence: float
    rationale: str
    suggested_backend: str
    enqueued_task_id: int | None = None


class SmartIntentRouter:
    """Routes voice/text queries across Local Gemma, Gemini AI Pro, and Antigravity Harness."""

    ANTIGRAVITY_KEYWORDS = (
        "antigravity",
        "anti-gravity",
        "anti gravity",
        "handoff",
        "repo",
        "repository",
        "refactor",
        "pull request",
        "pr ",
        "commit",
        "pytest",
        "unit test",
        "compile",
        "firmware",
        "build ",
        "fix bug",
        "debug ",
        "codebase",
        "queue task",
        "harness",
        "deploy",
        "implement",
        "script",
    )

    GEMMA_LOCAL_KEYWORDS = (
        "gemma",
        "offline",
        "local",
        "private",
        "quick note",
        "timer",
        "convert ",
        "how many inches",
        "inches",
        "flashlight",
        "brightness",
        "sleep",
        "battery",
        "summarize privately",
    )

    GEMINI_CLOUD_KEYWORDS = (
        "gemini",
        "weather",
        "moon",
        "constellation",
        "star map",
        "news",
        "search",
        "explain",
        "research",
        "plan trip",
        "restaurant",
        "live",
        "today",
        "forecast",
    )

    def classify(self, prompt: str, preferred_mode: str | None = None) -> RouteDecision:
        text = prompt.strip()
        lower = f" {text.lower()} "

        if preferred_mode in ("gemma", "gemini", "antigravity"):
            backend_map = {
                "gemma": "Local Ollama (Gemma)",
                "gemini": "Gemini AI Pro (Ursa Live)",
                "antigravity": "Antigravity Harness Queue",
            }
            return RouteDecision(
                target_mode=preferred_mode,
                confidence=1.0,
                rationale=f"Explicitly pinned to {preferred_mode} mode.",
                suggested_backend=backend_map[preferred_mode],
            )

        ag_hits = [kw for kw in self.ANTIGRAVITY_KEYWORDS if kw in lower]
        gemma_hits = [kw for kw in self.GEMMA_LOCAL_KEYWORDS if kw in lower]
        gemini_hits = [kw for kw in self.GEMINI_CLOUD_KEYWORDS if kw in lower]

        if ag_hits and len(ag_hits) >= len(gemma_hits):
            return RouteDecision(
                target_mode="antigravity",
                confidence=min(0.98, 0.72 + 0.08 * len(ag_hits)),
                rationale=f"Matched engineering/agentic cues: {', '.join(ag_hits[:3])}.",
                suggested_backend="Antigravity Harness Queue",
            )

        if gemma_hits and len(gemma_hits) > len(gemini_hits):
            return RouteDecision(
                target_mode="gemma",
                confidence=min(0.96, 0.70 + 0.08 * len(gemma_hits)),
                rationale=f"Matched fast private/local cues: {', '.join(gemma_hits[:3])}.",
                suggested_backend="Local Ollama (Gemma)",
            )

        if gemini_hits:
            return RouteDecision(
                target_mode="gemini",
                confidence=min(0.95, 0.74 + 0.07 * len(gemini_hits)),
                rationale=f"Matched cloud/multimodal live cues: {', '.join(gemini_hits[:3])}.",
                suggested_backend="Gemini AI Pro (Ursa Live)",
            )

        # Short utility questions default to fast local Gemma; longer open-ended prompts to Gemini AI Pro
        if len(text.split()) <= 5:
            return RouteDecision(
                target_mode="gemma",
                confidence=0.64,
                rationale="Short low-latency prompt suited for Local Gemma on Arch LAN.",
                suggested_backend="Local Ollama (Gemma)",
            )
        return RouteDecision(
            target_mode="gemini",
            confidence=0.68,
            rationale="General open-ended query routed to Gemini AI Pro.",
            suggested_backend="Gemini AI Pro (Ursa Live)",
        )


@dataclass(frozen=True)
class QueuedTask:
    id: int
    title: str
    prompt: str
    source_mode: str
    status: str
    conversation_id: str | None
    result_summary: str
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "prompt": self.prompt,
            "source_mode": self.source_mode,
            "status": self.status,
            "conversation_id": self.conversation_id,
            "result_summary": self.result_summary,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class AntigravityQueueStore:
    """Persistent SQLite queue for Antigravity Harness tasks."""

    def __init__(self, db_path: Path | None = None) -> None:
        ensure_runtime_dirs()
        self.db_path = db_path or DEFAULT_QUEUE_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS antigravity_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    source_mode TEXT NOT NULL DEFAULT 'antigravity',
                    status TEXT NOT NULL DEFAULT 'queued',
                    conversation_id TEXT,
                    result_summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> QueuedTask:
        return QueuedTask(
            id=int(row["id"]),
            title=str(row["title"]),
            prompt=str(row["prompt"]),
            source_mode=str(row["source_mode"]),
            status=str(row["status"]),
            conversation_id=row["conversation_id"],
            result_summary=str(row["result_summary"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def enqueue(self, prompt: str, title: str = "", source_mode: str = "antigravity") -> QueuedTask:
        cleaned_prompt = prompt.strip()
        if not cleaned_prompt:
            raise ValueError("Task prompt cannot be empty.")
        cleaned_title = title.strip() or (cleaned_prompt[:48] + ("..." if len(cleaned_prompt) > 48 else ""))
        now = datetime.now(tz=timezone.utc).isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO antigravity_tasks (title, prompt, source_mode, status, conversation_id, result_summary, created_at, updated_at)
                VALUES (?, ?, ?, 'queued', NULL, 'Waiting for dispatch', ?, ?)
                """,
                (cleaned_title, cleaned_prompt, source_mode, now, now),
            )
            task_id = int(cursor.lastrowid)
            row = conn.execute("SELECT * FROM antigravity_tasks WHERE id = ?", (task_id,)).fetchone()
            conn.commit()
        task = self._row_to_task(row)
        log_event("bridge.queue", logging.INFO, f"Queued Antigravity task #{task.id}: {task.title}", event="queue.enqueue", task_id=task.id)
        return task

    def list_tasks(self, limit: int = 100) -> list[QueuedTask]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM antigravity_tasks ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def get_task(self, task_id: int) -> QueuedTask | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM antigravity_tasks WHERE id = ?", (task_id,)).fetchone()
        return self._row_to_task(row) if row else None

    def update_status(
        self,
        task_id: int,
        status: str,
        result_summary: str,
        conversation_id: str | None = None,
    ) -> QueuedTask | None:
        now = datetime.now(tz=timezone.utc).isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE antigravity_tasks
                SET status = ?, result_summary = ?, conversation_id = COALESCE(?, conversation_id), updated_at = ?
                WHERE id = ?
                """,
                (status, result_summary, conversation_id, now, task_id),
            )
            row = conn.execute("SELECT * FROM antigravity_tasks WHERE id = ?", (task_id,)).fetchone()
            conn.commit()
        return self._row_to_task(row) if row else None

    def delete_task(self, task_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM antigravity_tasks WHERE id = ?", (task_id,))
            conn.commit()
            return cur.rowcount > 0


class AntigravityDispatcher:
    """Dispatches queued tasks via Hermes Desktop Sidecar, ConversationService, `agy` CLI, or local mock."""

    def __init__(
        self,
        ls_address: str | None = None,
        csrf_token: str | None = None,
        project_id: str | None = None,
        http_client: httpx.Client | None = None,
        agy_binary: str | None = None,
        cli_timeout_sec: float = 45.0,
        hermes_heartbeat_path: Path | str | None = None,
        hermes_python: Path | str | None = None,
        hermes_timeout_sec: float = 25.0,
    ) -> None:
        self._ls_address = ls_address if ls_address is not None else os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        self._csrf_token = csrf_token if csrf_token is not None else os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        self._project_id = project_id if project_id is not None else os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
        self._http_client = http_client
        if agy_binary is None:
            self._agy_binary = find_agy_binary() or ""
        else:
            self._agy_binary = agy_binary.strip()
        self._cli_timeout_sec = max(1.0, float(cli_timeout_sec))
        if hermes_heartbeat_path is None:
            # If caller explicitly disabled both LS and agy CLI (offline mock tests), keep Hermes off too
            if ls_address == "" and agy_binary == "":
                self._hermes_heartbeat_path: Path | str = ""
            else:
                self._hermes_heartbeat_path = DEFAULT_HERMES_HEARTBEAT_PATH
        else:
            self._hermes_heartbeat_path = hermes_heartbeat_path
        self._hermes_python = Path(hermes_python) if hermes_python is not None else DEFAULT_HERMES_PYTHON
        self._hermes_timeout_sec = max(1.0, float(hermes_timeout_sec))

    @property
    def hermes_sidecar_active(self) -> bool:
        return is_hermes_sidecar_active(self._hermes_heartbeat_path)

    @property
    def live_configured(self) -> bool:
        return bool(self.hermes_sidecar_active or self._ls_address or self._agy_binary)

    @property
    def agy_binary(self) -> str:
        return self._agy_binary

    @property
    def transport_kind(self) -> str:
        if self.hermes_sidecar_active:
            return "hermes_sidecar"
        if self._ls_address:
            return "conversation_service"
        if self._agy_binary:
            return "agy_cli"
        return "local_mock"

    def dispatch(self, task: QueuedTask, force_local_mock: bool = False) -> tuple[str, str, str]:
        """Return (status, conversation_id, summary)."""
        hermes_active = (not force_local_mock) and self.hermes_sidecar_active

        if force_local_mock or (not hermes_active and not self._ls_address and not self._agy_binary):
            conv_id = f"local-lyra-{uuid.uuid4().hex[:10]}"
            summary = "Dispatched in local/mock harness mode (Hermes sidecar, ANTIGRAVITY_LS_ADDRESS, and agy CLI not active)."
            log_event(
                "bridge.dispatch",
                logging.INFO,
                f"Dispatched task #{task.id} in local harness mode ({conv_id})",
                event="antigravity.dispatch_local",
                task_id=task.id,
                conversation_id=conv_id,
            )
            return "dispatched", conv_id, summary

        # Priority 0: Hermes Desktop Sidecar (shows up directly in Antigravity Desktop GUI sidebar)
        if hermes_active:
            payload_stdin = json.dumps({"prompt": task.prompt, "title": task.title})
            cmd = [str(self._hermes_python), "-c", _HERMES_HANDOFF_RUNNER]
            cwd = str(DEFAULT_HERMES_ROOT) if DEFAULT_HERMES_ROOT.is_dir() else None
            try:
                proc = subprocess.run(
                    cmd,
                    input=payload_stdin,
                    capture_output=True,
                    text=True,
                    cwd=cwd,
                    timeout=self._hermes_timeout_sec,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                err = f"Hermes Desktop sidecar handoff timed out after {self._hermes_timeout_sec:.0f}s."
                log_event(
                    "bridge.dispatch",
                    logging.WARNING,
                    err,
                    event="antigravity.dispatch_hermes_timeout",
                    task_id=task.id,
                )
                return "failed", "", err
            except Exception as exc:
                err = f"Hermes Desktop sidecar handoff failed: {exc}"
                log_event(
                    "bridge.dispatch",
                    logging.WARNING,
                    err,
                    event="antigravity.dispatch_hermes_error",
                    task_id=task.id,
                )
                return "failed", "", err

            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()[:400] or f"exit code {proc.returncode}"
                err = f"Hermes Desktop sidecar handoff failed (rc={proc.returncode}): {detail}"
                log_event(
                    "bridge.dispatch",
                    logging.WARNING,
                    err,
                    event="antigravity.dispatch_hermes_error",
                    task_id=task.id,
                    returncode=proc.returncode,
                )
                return "failed", "", err

            parsed: dict[str, Any] = {}
            stdout_text = (proc.stdout or "").strip()
            if stdout_text:
                for line in reversed(stdout_text.splitlines()):
                    candidate = line.strip()
                    if candidate.startswith("{"):
                        try:
                            obj = json.loads(candidate)
                            if isinstance(obj, dict):
                                parsed = obj
                                break
                        except json.JSONDecodeError:
                            continue

            job_id = str(parsed.get("job_id") or "").strip()
            conv_id = str(parsed.get("conversation_id") or "").strip()
            ident = conv_id or job_id or f"hermes-{uuid.uuid4().hex[:8]}"
            if parsed.get("ok") is False:
                err = str(parsed.get("error") or f"Hermes sidecar rejected handoff ({ident}).")
                log_event(
                    "bridge.dispatch",
                    logging.WARNING,
                    err,
                    event="antigravity.dispatch_hermes_error",
                    task_id=task.id,
                )
                return "failed", ident, err

            summary = f"Sent to Antigravity Desktop sidebar ({ident})"
            log_event(
                "bridge.dispatch",
                logging.INFO,
                summary,
                event="antigravity.dispatch_hermes",
                task_id=task.id,
                conversation_id=ident,
                job_id=job_id,
            )
            return "dispatched", ident, summary

        # Priority 1: Live Antigravity Language Server ConversationService
        if self._ls_address:
            url = f"http://{self._ls_address}/product.v1.ConversationService/CreateConversation"
            headers = {
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
            }
            if self._csrf_token:
                headers["x-antigravity-csrf-token"] = self._csrf_token

            body: dict[str, Any] = {
                "title": task.title,
                "model": "flash",
                "tags": ["lyra-charm", "lyra-bridge"],
                "prompt": [{"text": task.prompt}],
            }
            if self._project_id:
                body["projectId"] = self._project_id

            try:
                client = self._http_client or httpx.Client(timeout=5.0)
                close_after = self._http_client is None
                try:
                    resp = client.post(url, headers=headers, json=body)
                    resp.raise_for_status()
                    payload = resp.json()
                finally:
                    if close_after:
                        client.close()

                conv = payload.get("conversation") or {}
                conv_id = str(conv.get("id") or f"ag-{uuid.uuid4().hex[:8]}")
                summary = f"Dispatched to Antigravity ConversationService ({conv_id})."
                log_event(
                    "bridge.dispatch",
                    logging.INFO,
                    summary,
                    event="antigravity.dispatch_live",
                    task_id=task.id,
                    conversation_id=conv_id,
                )
                return "dispatched", conv_id, summary
            except Exception as exc:
                err = f"ConversationService dispatch failed: {exc}"
                log_event(
                    "bridge.dispatch",
                    logging.WARNING,
                    err,
                    event="antigravity.dispatch_error",
                    task_id=task.id,
                )
                return "failed", "", err

        # Priority 2: Standalone `agy --print --output-format json <prompt>`
        cmd = [self._agy_binary, "--print", "--output-format", "json", task.prompt]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self._cli_timeout_sec,
                check=False,
            )
        except subprocess.TimeoutExpired:
            err = f"Standalone agy CLI timed out after {self._cli_timeout_sec:.0f}s."
            log_event(
                "bridge.dispatch",
                logging.WARNING,
                err,
                event="antigravity.dispatch_cli_timeout",
                task_id=task.id,
            )
            return "failed", "", err
        except Exception as exc:
            err = f"Standalone agy CLI dispatch failed: {exc}"
            log_event(
                "bridge.dispatch",
                logging.WARNING,
                err,
                event="antigravity.dispatch_cli_error",
                task_id=task.id,
            )
            return "failed", "", err

        conv_id, parsed_summary = _parse_agy_output(proc.stdout or "")
        if proc.returncode != 0:
            err_detail = (proc.stderr or "").strip() or parsed_summary or f"exit code {proc.returncode}"
            err = f"Standalone agy CLI failed (rc={proc.returncode}): {err_detail[:400]}"
            log_event(
                "bridge.dispatch",
                logging.WARNING,
                err,
                event="antigravity.dispatch_cli_error",
                task_id=task.id,
                returncode=proc.returncode,
            )
            return "failed", conv_id, err

        final_conv_id = conv_id or f"agy-cli-{uuid.uuid4().hex[:8]}"
        final_summary = parsed_summary or f"Completed via standalone agy CLI ({final_conv_id})."
        log_event(
            "bridge.dispatch",
            logging.INFO,
            f"Completed task #{task.id} via standalone agy CLI ({final_conv_id})",
            event="antigravity.dispatch_cli",
            task_id=task.id,
            conversation_id=final_conv_id,
        )
        return "completed", final_conv_id, final_summary


@dataclass(frozen=True)
class QueryExecutionResult:
    prompt: str
    target_mode: str
    model_used: str
    response_text: str
    card_title: str
    card_headline: str
    card_subtitle: str
    latency_ms: int
    ok: bool
    error: str = ""
    enqueued_task_id: int | None = None
    card_kind: str = "text"
    timer_sec: int = 0
    timer_label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt": self.prompt,
            "target_mode": self.target_mode,
            "model_used": self.model_used,
            "response_text": self.response_text,
            "card_kind": self.card_kind,
            "card_title": self.card_title,
            "card_headline": self.card_headline,
            "card_subtitle": self.card_subtitle,
            "card": {
                "kind": self.card_kind,
                "title": self.card_title,
                "value": self.card_headline,
                "subtitle": self.card_subtitle,
            },
            "timer_sec": self.timer_sec,
            "timer_label": self.timer_label,
            "latency_ms": self.latency_ms,
            "ok": self.ok,
            "error": self.error,
            "enqueued_task_id": self.enqueued_task_id,
        }


class BackendExecutor:
    """Executes routed prompts against Local Ollama (Gemma), Gemini API, Antigravity Harness, Timers & Workspace CLIs."""

    def __init__(
        self,
        queue_store: AntigravityQueueStore,
        router: SmartIntentRouter,
        dispatcher: AntigravityDispatcher,
        config_store: LocalConfigStore | None = None,
        ollama_url: str | None = None,
        http_client: httpx.Client | None = None,
        memory: ConversationMemory | None = None,
        availability_tracker: AvailabilityTracker | None = None,
        spend_ledger: SpendLedger | None = None,
        timer_manager: TimerManager | None = None,
    ) -> None:
        self._queue_store = queue_store
        self._router = router
        self._dispatcher = dispatcher
        self._config_store = config_store or LocalConfigStore()
        self._ollama_url = (ollama_url or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
        self._http_client = http_client
        self._memory = memory or ConversationMemory()
        self._availability = availability_tracker or AvailabilityTracker()
        self._spend_ledger = spend_ledger or SpendLedger(db_path=queue_store.db_path)
        self._timer_manager = timer_manager or TimerManager(db_path=queue_store.db_path)

    @property
    def memory(self) -> ConversationMemory:
        return self._memory

    @property
    def availability(self) -> AvailabilityTracker:
        return self._availability

    @property
    def spend_ledger(self) -> SpendLedger:
        return self._spend_ledger

    @property
    def timer_manager(self) -> TimerManager:
        return self._timer_manager

    def execute(
        self,
        prompt: str,
        preferred_mode: str | None = None,
        ollama_model: str | None = None,
        gemini_model: str | None = None,
    ) -> QueryExecutionResult:
        t0 = time.monotonic()
        prompt_text = prompt.strip()
        if not prompt_text:
            card = build_pip_card(
                "",
                "Type a question",
                "error",
                connector_meta={"ok": False, "title": "Lyra", "value": "Empty Prompt", "subtitle": "Type a question"},
            )
            return QueryExecutionResult(
                prompt="",
                target_mode="gemma",
                model_used="",
                response_text="",
                card_title=card["title"],
                card_headline=card["value"],
                card_subtitle=card["subtitle"],
                latency_ms=0,
                ok=False,
                error="Prompt cannot be empty.",
                card_kind=card["kind"],
            )

        normalized_pref = (preferred_mode or "").strip().lower()
        mode_arg = normalized_pref if normalized_pref in ("gemma", "gemini", "antigravity") else None

        # Instant zero-cloud-cost local voice timers: cancel first, then set (unless explicitly pinned to Antigravity)
        if mode_arg != "antigravity":
            has_active_timer = bool(self._timer_manager.list_active())
            if is_timer_cancel_command(prompt_text, has_active_timer=has_active_timer):
                self._timer_manager.clear_active()
                reply = "Timer canceled."
                self._memory.add_turn(prompt_text, reply, mode="gemma")
                card = build_pip_card(
                    prompt_text,
                    reply,
                    "timer",
                    connector_meta={"kind": "timer", "canceled": True},
                )
                return QueryExecutionResult(
                    prompt=prompt_text,
                    target_mode="gemma",
                    model_used="local-timer",
                    response_text=reply,
                    card_title=card["title"],
                    card_headline=card["value"],
                    card_subtitle=card["subtitle"],
                    latency_ms=self._elapsed_ms(t0),
                    ok=True,
                    card_kind=card["kind"],
                    timer_sec=-1,
                    timer_label="Timer",
                )

            timer_parsed = parse_timer_command(prompt_text)
            if timer_parsed is not None:
                duration_sec, label = timer_parsed
                timer = self._timer_manager.create(duration_sec, label=label)
                human = _format_duration_human(duration_sec)
                reply = f"Timer set for {human}." if not label else f"Set a {human} timer for {label}."
                self._memory.add_turn(prompt_text, reply, mode="gemma")
                hw_label = _truncate_text(_clean_ascii_text(label), 24) if label else "Timer"
                card = build_pip_card(
                    prompt_text,
                    reply,
                    "timer",
                    connector_meta={
                        "kind": "timer",
                        "timer_id": timer.id,
                        "duration_sec": duration_sec,
                        "label": label,
                    },
                )
                return QueryExecutionResult(
                    prompt=prompt_text,
                    target_mode="gemma",
                    model_used="local-timer",
                    response_text=reply,
                    card_title=card["title"],
                    card_headline=card["value"],
                    card_subtitle=card["subtitle"],
                    latency_ms=self._elapsed_ms(t0),
                    ok=True,
                    card_kind=card["kind"],
                    timer_sec=duration_sec,
                    timer_label=hw_label,
                )

        # Optional quick read-only Google Calendar / Gmail / Drive CLI lookups (smooth fallback if unavailable)
        if mode_arg != "antigravity":
            ws_intent = detect_workspace_intent(prompt_text)
            if ws_intent == "calendar":
                try:
                    cal_summary = lookup_google_calendar(prompt=prompt_text)
                except TypeError:
                    cal_summary = lookup_google_calendar()
                if cal_summary is not None:
                    card = build_pip_card(prompt_text, cal_summary, "gemini", connector_meta={"kind": "calendar"})
                    self._memory.add_turn(prompt_text, cal_summary, mode="gemini")
                    return QueryExecutionResult(
                        prompt=prompt_text,
                        target_mode="gemini",
                        model_used="gcalendar-cli",
                        response_text=cal_summary,
                        card_title=card["title"],
                        card_headline=card["value"],
                        card_subtitle=card["subtitle"],
                        latency_ms=self._elapsed_ms(t0),
                        ok=True,
                        card_kind=card["kind"],
                    )
            elif ws_intent == "tasks":
                try:
                    tasks_summary = lookup_google_tasks(prompt=prompt_text)
                except TypeError:
                    tasks_summary = lookup_google_tasks()
                if tasks_summary is not None:
                    card = build_pip_card(prompt_text, tasks_summary, "gemini", connector_meta={"kind": "tasks"})
                    self._memory.add_turn(prompt_text, tasks_summary, mode="gemini")
                    return QueryExecutionResult(
                        prompt=prompt_text,
                        target_mode="gemini",
                        model_used="google-tasks-oauth",
                        response_text=tasks_summary,
                        card_title=card["title"],
                        card_headline=card["value"],
                        card_subtitle=card["subtitle"],
                        latency_ms=self._elapsed_ms(t0),
                        ok=True,
                        card_kind=card["kind"],
                    )
            elif ws_intent == "gmail":
                try:
                    mail_summary = lookup_gmail_unread(prompt=prompt_text)
                except TypeError:
                    mail_summary = lookup_gmail_unread()
                if mail_summary is not None:
                    card = build_pip_card(prompt_text, mail_summary, "gemini", connector_meta={"kind": "gmail"})
                    self._memory.add_turn(prompt_text, mail_summary, mode="gemini")
                    return QueryExecutionResult(
                        prompt=prompt_text,
                        target_mode="gemini",
                        model_used="gmail-cli",
                        response_text=mail_summary,
                        card_title=card["title"],
                        card_headline=card["value"],
                        card_subtitle=card["subtitle"],
                        latency_ms=self._elapsed_ms(t0),
                        ok=True,
                        card_kind=card["kind"],
                    )
            elif ws_intent == "gdrive":
                try:
                    drive_summary = lookup_google_drive(prompt=prompt_text)
                except TypeError:
                    drive_summary = lookup_google_drive()
                if drive_summary is not None:
                    card = build_pip_card(prompt_text, drive_summary, "gemini", connector_meta={"kind": "drive"})
                    self._memory.add_turn(prompt_text, drive_summary, mode="gemini")
                    return QueryExecutionResult(
                        prompt=prompt_text,
                        target_mode="gemini",
                        model_used="gdrive-cli",
                        response_text=drive_summary,
                        card_title=card["title"],
                        card_headline=card["value"],
                        card_subtitle=card["subtitle"],
                        latency_ms=self._elapsed_ms(t0),
                        ok=True,
                        card_kind=card["kind"],
                    )

        decision = self._router.classify(prompt_text, preferred_mode=mode_arg)
        cfg = self._config_store.load()
        home_city = str(cfg.get("home_city", DEFAULT_HOME_CITY)).strip()
        system_prompt = build_lyra_system_prompt(home_city=home_city)
        resolved_ollama_model = (ollama_model or "").strip() or str(cfg.get("ollama_model") or DEFAULT_OLLAMA_MODEL)

        if decision.target_mode == "gemma":
            return self._execute_gemma(
                prompt_text,
                model=resolved_ollama_model,
                started_at=t0,
                system_prompt=system_prompt,
                home_city=home_city,
            )

        if decision.target_mode == "gemini":
            model = (gemini_model or "").strip() or str(cfg.get("gemini_model") or DEFAULT_GEMINI_MODEL)
            return self._execute_gemini(
                prompt_text,
                model=model,
                started_at=t0,
                system_prompt=system_prompt,
                fallback_ollama_model=resolved_ollama_model,
                home_city=home_city,
            )

        return self._execute_antigravity(prompt_text, started_at=t0)

    def _elapsed_ms(self, started_at: float) -> int:
        return max(0, int((time.monotonic() - started_at) * 1000))

    def _execute_gemma(
        self,
        prompt_text: str,
        model: str,
        started_at: float,
        *,
        system_prompt: str | None = None,
        home_city: str | None = None,
    ) -> QueryExecutionResult:
        url = f"{self._ollama_url}/api/chat"
        city = self._config_store.get_home_city() if home_city is None else home_city
        sys_text = system_prompt or build_lyra_system_prompt(city)
        messages: list[dict[str, str]] = [{"role": "system", "content": sys_text}]
        messages.extend(self._memory.get_messages(mode="gemma"))
        messages.append({"role": "user", "content": prompt_text})

        payload = {
            "model": model,
            "stream": False,
            "messages": messages,
        }
        client = self._http_client or httpx.Client(timeout=60.0)
        close_after = self._http_client is None
        try:
            resp = client.post(url, json=payload)
        except Exception as exc:
            err = f"Could not reach local Ollama at {self._ollama_url}: {exc}"
            log_event("bridge.executor", logging.WARNING, err, event="executor.gemma_error", model=model)
            card = build_pip_card(
                prompt_text,
                "Check local server",
                "gemma",
                connector_meta={"ok": False, "title": "Local Gemma", "value": "Ollama Offline", "subtitle": "Check local server"},
            )
            return QueryExecutionResult(
                prompt=prompt_text,
                target_mode="gemma",
                model_used=model,
                response_text="",
                card_title=card["title"],
                card_headline=card["value"],
                card_subtitle=card["subtitle"],
                latency_ms=self._elapsed_ms(started_at),
                ok=False,
                error=err,
                card_kind=card["kind"],
            )
        finally:
            if close_after:
                client.close()

        if resp.status_code >= 400:
            detail = resp.text[:240]
            try:
                err_json = resp.json()
                if isinstance(err_json, dict) and err_json.get("error"):
                    detail = str(err_json["error"])
            except Exception:
                pass
            err = f"Ollama error (HTTP {resp.status_code}) for '{model}': {detail}"
            log_event("bridge.executor", logging.WARNING, err, event="executor.gemma_http_error", model=model)
            card = build_pip_card(
                prompt_text,
                detail,
                "gemma",
                connector_meta={"ok": False, "title": "Local Gemma", "value": "Gemma Error", "subtitle": detail},
            )
            return QueryExecutionResult(
                prompt=prompt_text,
                target_mode="gemma",
                model_used=model,
                response_text="",
                card_title=card["title"],
                card_headline=card["value"],
                card_subtitle=card["subtitle"],
                latency_ms=self._elapsed_ms(started_at),
                ok=False,
                error=err,
                card_kind=card["kind"],
            )

        try:
            data = resp.json()
        except Exception as exc:
            err = f"Invalid JSON from Ollama ({model}): {exc}"
            card = build_pip_card(
                prompt_text,
                "Invalid JSON",
                "gemma",
                connector_meta={"ok": False, "title": "Local Gemma", "value": "Bad Response", "subtitle": "Invalid JSON"},
            )
            return QueryExecutionResult(
                prompt=prompt_text,
                target_mode="gemma",
                model_used=model,
                response_text="",
                card_title=card["title"],
                card_headline=card["value"],
                card_subtitle=card["subtitle"],
                latency_ms=self._elapsed_ms(started_at),
                ok=False,
                error=err,
                card_kind=card["kind"],
            )

        msg = data.get("message") if isinstance(data, dict) else None
        reply = ""
        if isinstance(msg, dict):
            reply = str(msg.get("content") or msg.get("thinking") or "").strip()
        if not reply and isinstance(data, dict):
            reply = str(data.get("response") or "").strip()

        if not reply:
            err = f"Ollama model '{model}' returned an empty response."
            card = build_pip_card(
                prompt_text,
                model,
                "gemma",
                connector_meta={"ok": False, "title": "Local Gemma", "value": "Empty Reply", "subtitle": model},
            )
            return QueryExecutionResult(
                prompt=prompt_text,
                target_mode="gemma",
                model_used=model,
                response_text="",
                card_title=card["title"],
                card_headline=card["value"],
                card_subtitle=card["subtitle"],
                latency_ms=self._elapsed_ms(started_at),
                ok=False,
                error=err,
                card_kind=card["kind"],
            )

        self._memory.add_turn(prompt_text, reply, mode="gemma")
        card = build_pip_card(
            prompt_text,
            reply,
            "gemma",
            connector_meta={"model": model, "home_city": city},
        )
        latency_ms = self._elapsed_ms(started_at)
        log_event(
            "bridge.executor",
            logging.INFO,
            f"Local Gemma ({model}) replied in {latency_ms}ms",
            event="executor.gemma_ok",
            model=model,
            latency_ms=latency_ms,
        )
        return QueryExecutionResult(
            prompt=prompt_text,
            target_mode="gemma",
            model_used=model,
            response_text=reply,
            card_title=card["title"],
            card_headline=card["value"],
            card_subtitle=card["subtitle"],
            latency_ms=latency_ms,
            ok=True,
            card_kind=card["kind"],
        )

    def _estimate_gemini_cost(self, payload: dict[str, Any]) -> float:
        usage = payload.get("usageMetadata") if isinstance(payload, dict) else None
        if isinstance(usage, dict):
            prompt_toks = int(usage.get("promptTokenCount") or 0)
            cand_toks = int(usage.get("candidatesTokenCount") or 0)
            if prompt_toks or cand_toks:
                est = (prompt_toks * 0.5 + cand_toks * 3.0) / 1_000_000.0
                return max(0.0005, round(est, 6))
        return ESTIMATED_GEMINI_LLM_USD

    def _execute_gemini(
        self,
        prompt_text: str,
        model: str,
        started_at: float,
        *,
        system_prompt: str | None = None,
        fallback_ollama_model: str = DEFAULT_OLLAMA_MODEL,
        home_city: str | None = None,
    ) -> QueryExecutionResult:
        city = self._config_store.get_home_city() if home_city is None else home_city
        api_key = self._config_store.get_gemini_api_key()
        if not api_key:
            err = (
                "Gemini API key is not configured. Set GEMINI_API_KEY in your environment "
                "or save your key in Lyra Charm Manager settings."
            )
            log_event("bridge.executor", logging.WARNING, "Gemini query skipped: API key missing", event="executor.gemini_no_key", model=model)
            card = build_pip_card(
                prompt_text,
                "Add key in Settings",
                "gemini",
                connector_meta={"ok": False, "title": "Gemini 4 Helium", "value": "API Key Needed", "subtitle": "Add key in Settings"},
            )
            return QueryExecutionResult(
                prompt=prompt_text,
                target_mode="gemini",
                model_used=model,
                response_text="",
                card_title=card["title"],
                card_headline=card["value"],
                card_subtitle=card["subtitle"],
                latency_ms=self._elapsed_ms(started_at),
                ok=False,
                error=err,
                card_kind=card["kind"],
            )

        # Monthly spend cap guard -> automatically cascade to Local Gemma 4 (12b)
        monthly_cap = self._config_store.get_monthly_spend_cap_usd()
        budget = self._spend_ledger.get_budget_status(monthly_cap_usd=monthly_cap)
        if budget["cap_reached"]:
            log_event(
                "bridge.executor",
                logging.WARNING,
                f"Monthly Gemini spend cap (${monthly_cap:.2f}) reached; cascading to Local Gemma ({fallback_ollama_model})",
                event="executor.gemini_cap_cascade",
                model=model,
                fallback_model=fallback_ollama_model,
            )
            return self._execute_gemma(
                prompt_text,
                model=fallback_ollama_model,
                started_at=started_at,
                system_prompt=system_prompt,
                home_city=city,
            )

        # Active 429 cooldown guard -> automatically cascade to Local Gemma 4 (12b)
        if self._availability.is_in_cooldown("gemini"):
            log_event(
                "bridge.executor",
                logging.INFO,
                f"Gemini is in 429 cooldown; cascading to Local Gemma ({fallback_ollama_model})",
                event="executor.gemini_cooldown_cascade",
                model=model,
                fallback_model=fallback_ollama_model,
            )
            return self._execute_gemma(
                prompt_text,
                model=fallback_ollama_model,
                started_at=started_at,
                system_prompt=system_prompt,
                home_city=city,
            )

        sys_text = system_prompt or build_lyra_system_prompt(city)
        contents: list[dict[str, Any]] = self._memory.get_gemini_contents(mode="gemini")
        contents.append({"role": "user", "parts": [{"text": prompt_text}]})

        base_body: dict[str, Any] = {
            "systemInstruction": {
                "parts": [{"text": sys_text}],
            },
            "contents": contents,
        }
        grounded_body = dict(base_body, tools=[{"google_search": {}}])

        # Build multi-model Gemini Cloud cascade starting with user's configured model
        candidate_models: list[str] = [model]
        for fallback_m in GEMINI_CLOUD_FALLBACK_MODELS:
            if fallback_m not in candidate_models:
                candidate_models.append(fallback_m)

        client = self._http_client or httpx.Client(timeout=30.0)
        close_after = self._http_client is None
        any_429 = False
        any_daily_429 = False
        any_503 = False
        last_429_msg = ""
        last_err_resp: tuple[int, str, str] | None = None

        try:
            for candidate_model in candidate_models:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{candidate_model}:generateContent"
                try_grounded = not self._availability.is_in_cooldown("gemini_grounding")
                grounded_hit_429 = False
                err_title = "Gemini 4 Helium" if candidate_model == "gemini-4-helium" else "Gemini Cloud"

                try:
                    if try_grounded:
                        resp = client.post(url, headers={"x-goog-api-key": api_key}, json=grounded_body)
                        if resp.status_code in (400, 429):
                            g_msg, g_metrics, _ = _extract_gemini_error_info(resp)
                            grounded_hit_429 = resp.status_code == 429
                            log_event(
                                "bridge.executor",
                                logging.INFO,
                                f"Gemini '{candidate_model}' returned HTTP {resp.status_code} with google_search tool "
                                f"(metrics={g_metrics}, detail={g_msg[:180]}); retrying without tools",
                                event="executor.gemini_grounding_fallback",
                                model=candidate_model,
                                status_code=resp.status_code,
                            )
                            resp = client.post(url, headers={"x-goog-api-key": api_key}, json=base_body)
                    else:
                        resp = client.post(url, headers={"x-goog-api-key": api_key}, json=base_body)
                except Exception as exc:
                    safe_err = _redact_api_key(str(exc))
                    err = f"Gemini API request failed for '{candidate_model}': {safe_err}"
                    log_event("bridge.executor", logging.WARNING, err, event="executor.gemini_error", model=candidate_model)
                    card = build_pip_card(
                        prompt_text,
                        "Check connection",
                        "gemini",
                        connector_meta={"ok": False, "title": err_title, "value": "Network Error", "subtitle": "Check connection"},
                    )
                    return QueryExecutionResult(
                        prompt=prompt_text,
                        target_mode="gemini",
                        model_used=candidate_model,
                        response_text="",
                        card_title=card["title"],
                        card_headline=card["value"],
                        card_subtitle=card["subtitle"],
                        latency_ms=self._elapsed_ms(started_at),
                        ok=False,
                        error=err,
                        card_kind=card["kind"],
                    )

                if resp.status_code == 200:
                    if grounded_hit_429:
                        self._availability.mark_cooldown(
                            "gemini_grounding",
                            cooldown_sec=DEFAULT_COOLDOWN_SEC,
                            detail="Google Search grounding quota exhausted (HTTP 429)",
                        )
                    try:
                        data = resp.json()
                    except Exception as exc:
                        err = f"Invalid JSON from Gemini API ({candidate_model}): {exc}"
                        card = build_pip_card(
                            prompt_text,
                            "Invalid JSON",
                            "gemini",
                            connector_meta={"ok": False, "title": err_title, "value": "Bad Response", "subtitle": "Invalid JSON"},
                        )
                        return QueryExecutionResult(
                            prompt=prompt_text,
                            target_mode="gemini",
                            model_used=candidate_model,
                            response_text="",
                            card_title=card["title"],
                            card_headline=card["value"],
                            card_subtitle=card["subtitle"],
                            latency_ms=self._elapsed_ms(started_at),
                            ok=False,
                            error=err,
                            card_kind=card["kind"],
                        )

                    reply_parts: list[str] = []
                    candidates = data.get("candidates") if isinstance(data, dict) else None
                    if isinstance(candidates, list) and candidates:
                        content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
                        parts = content.get("parts") if isinstance(content, dict) else None
                        if isinstance(parts, list):
                            for part in parts:
                                if isinstance(part, dict) and part.get("text"):
                                    reply_parts.append(str(part["text"]))

                    reply = "\n".join(reply_parts).strip()
                    if not reply:
                        last_err_resp = (200, candidate_model, f"Gemini model '{candidate_model}' returned no text candidates.")
                        continue

                    self._availability.mark_ready("gemini")
                    self._spend_ledger.record_spend("llm", candidate_model, self._estimate_gemini_cost(data))
                    self._memory.add_turn(prompt_text, reply, mode="gemini")
                    card = build_pip_card(
                        prompt_text,
                        reply,
                        "gemini",
                        connector_meta={"model": candidate_model, "home_city": city},
                    )
                    latency_ms = self._elapsed_ms(started_at)
                    log_event(
                        "bridge.executor",
                        logging.INFO,
                        f"Gemini ({candidate_model}) replied in {latency_ms}ms",
                        event="executor.gemini_ok",
                        model=candidate_model,
                        latency_ms=latency_ms,
                    )
                    return QueryExecutionResult(
                        prompt=prompt_text,
                        target_mode="gemini",
                        model_used=candidate_model,
                        response_text=reply,
                        card_title=card["title"],
                        card_headline=card["value"],
                        card_subtitle=card["subtitle"],
                        latency_ms=latency_ms,
                        ok=True,
                        card_kind=card["kind"],
                    )

                api_msg, quota_metrics, is_daily = _extract_gemini_error_info(resp)
                last_err_resp = (resp.status_code, candidate_model, api_msg)

                if resp.status_code in (401, 403):
                    err = f"Gemini API rejected your API key (HTTP {resp.status_code}). Check GEMINI_API_KEY. Detail: {api_msg}"
                    log_event("bridge.executor", logging.WARNING, err, event="executor.gemini_http_error", model=candidate_model, status_code=resp.status_code)
                    card = build_pip_card(
                        prompt_text,
                        "Check Gemini key",
                        "gemini",
                        connector_meta={"ok": False, "title": "Gemini 4 Helium", "value": "Invalid API Key", "subtitle": "Check Gemini key"},
                    )
                    return QueryExecutionResult(
                        prompt=prompt_text,
                        target_mode="gemini",
                        model_used=candidate_model,
                        response_text="",
                        card_title=card["title"],
                        card_headline=card["value"],
                        card_subtitle=card["subtitle"],
                        latency_ms=self._elapsed_ms(started_at),
                        ok=False,
                        error=err,
                        card_kind=card["kind"],
                    )

                if resp.status_code == 429:
                    any_429 = True
                    any_daily_429 = any_daily_429 or is_daily
                    last_429_msg = api_msg
                    log_event(
                        "bridge.executor",
                        logging.WARNING,
                        f"Gemini '{candidate_model}' hit HTTP 429 (daily={is_daily}, metrics={quota_metrics}): {api_msg[:220]}",
                        event="executor.gemini_model_cascade",
                        model=candidate_model,
                        status_code=429,
                    )
                    continue

                if resp.status_code in (404, 503):
                    if resp.status_code == 503:
                        any_503 = True
                    log_event(
                        "bridge.executor",
                        logging.WARNING,
                        f"Gemini '{candidate_model}' returned HTTP {resp.status_code}; cascading to next cloud model. Detail: {api_msg[:180]}",
                        event="executor.gemini_model_cascade",
                        model=candidate_model,
                        status_code=resp.status_code,
                    )
                    continue

                # Unexpected 4xx/5xx error
                err = f"Gemini API error (HTTP {resp.status_code}) for '{candidate_model}': {api_msg}"
                log_event("bridge.executor", logging.WARNING, err, event="executor.gemini_http_error", model=candidate_model, status_code=resp.status_code)
                card = build_pip_card(
                    prompt_text,
                    api_msg,
                    "gemini",
                    connector_meta={"ok": False, "title": err_title, "value": "Gemini Error", "subtitle": api_msg},
                )
                return QueryExecutionResult(
                    prompt=prompt_text,
                    target_mode="gemini",
                    model_used=candidate_model,
                    response_text="",
                    card_title=card["title"],
                    card_headline=card["value"],
                    card_subtitle=card["subtitle"],
                    latency_ms=self._elapsed_ms(started_at),
                    ok=False,
                    error=err,
                    card_kind=card["kind"],
                )
        finally:
            if close_after:
                client.close()

        # All Gemini cloud models in cascade exhausted -> cooldown (60s RPM or 900s RPD) + Local Gemma cascade!
        if any_429:
            cooldown_sec = DEFAULT_COOLDOWN_SEC if any_daily_429 else TRANSIENT_RPM_COOLDOWN_SEC
            cd_label = "Daily quota exhausted (429)" if any_daily_429 else "Rate limited (60s RPM cooldown)"
            self._availability.mark_cooldown("gemini", cooldown_sec=cooldown_sec, detail=cd_label)
            log_event(
                "bridge.executor",
                logging.WARNING,
                f"All Gemini cloud models hit HTTP 429 (cooldown={cooldown_sec}s, detail={last_429_msg[:180]}); "
                f"cascading to Local Gemma ({fallback_ollama_model})",
                event="executor.gemini_429_cascade",
                model=model,
                fallback_model=fallback_ollama_model,
                cooldown_sec=cooldown_sec,
            )
            return self._execute_gemma(
                prompt_text,
                model=fallback_ollama_model,
                started_at=started_at,
                system_prompt=system_prompt,
                home_city=city,
            )

        if any_503:
            log_event(
                "bridge.executor",
                logging.WARNING,
                f"All Gemini cloud models temporarily unavailable (HTTP 503); cascading to Local Gemma ({fallback_ollama_model})",
                event="executor.gemini_503_cascade",
                model=model,
                fallback_model=fallback_ollama_model,
            )
            return self._execute_gemma(
                prompt_text,
                model=fallback_ollama_model,
                started_at=started_at,
                system_prompt=system_prompt,
                home_city=city,
            )

        status_code, failed_model, api_msg = last_err_resp or (404, model, "No Gemini models available.")
        err = (
            f"Gemini model '{failed_model}' was not found (HTTP {status_code}). "
            f"Detail: {api_msg}"
        )
        card = build_pip_card(
            prompt_text,
            "Check Gemini models",
            "gemini",
            connector_meta={"ok": False, "title": "Gemini 4 Helium", "value": "Model Not Found", "subtitle": "Check Gemini models"},
        )
        return QueryExecutionResult(
            prompt=prompt_text,
            target_mode="gemini",
            model_used=failed_model,
            response_text="",
            card_title=card["title"],
            card_headline=card["value"],
            card_subtitle=card["subtitle"],
            latency_ms=self._elapsed_ms(started_at),
            ok=False,
            error=err,
            card_kind=card["kind"],
        )

    def _execute_antigravity(self, prompt_text: str, started_at: float) -> QueryExecutionResult:
        task = self._queue_store.enqueue(prompt_text, source_mode="lyra-executor")
        status, conv_id, summary = self._dispatcher.dispatch(task)
        self._queue_store.update_status(
            task.id,
            status=status,
            result_summary=summary,
            conversation_id=conv_id or None,
        )
        ok = status in ("dispatched", "completed")
        if ok:
            self._memory.add_turn(prompt_text, summary, mode="antigravity", ok=True)
        transport_model_map = {
            "hermes_sidecar": "antigravity-hermes",
            "conversation_service": "antigravity-ls",
            "agy_cli": "antigravity-agy",
            "local_mock": "antigravity-mock",
        }
        model_used = transport_model_map.get(self._dispatcher.transport_kind, "antigravity")
        latency_ms = self._elapsed_ms(started_at)
        card = build_pip_card(
            prompt_text,
            summary,
            "antigravity",
            connector_meta={"kind": "antigravity", "task_id": task.id, "status": status},
        )
        return QueryExecutionResult(
            prompt=prompt_text,
            target_mode="antigravity",
            model_used=model_used,
            response_text=summary,
            card_title=card["title"],
            card_headline=card["value"],
            card_subtitle=card["subtitle"],
            latency_ms=latency_ms,
            ok=ok,
            error="" if ok else summary,
            enqueued_task_id=task.id,
            card_kind=card["kind"],
        )


def probe_backends(
    ollama_url: str | None = None,
    timeout_sec: float = 0.8,
    config_store: LocalConfigStore | None = None,
    hermes_heartbeat_path: Path | str | None = None,
    availability_tracker: AvailabilityTracker | None = None,
    spend_ledger: SpendLedger | None = None,
    timer_manager: TimerManager | None = None,
    memory: ConversationMemory | None = None,
    workspace_client: GoogleWorkspaceClient | None = None,
) -> dict[str, Any]:
    """Probe Ollama, Gemini, Antigravity, live 6-tier availability, monthly spend budget, timers, memory & workspace."""
    store = config_store or LocalConfigStore()
    cfg = store.load()
    default_ollama_model = str(cfg.get("ollama_model") or DEFAULT_OLLAMA_MODEL)
    default_gemini_model = str(cfg.get("gemini_model") or DEFAULT_GEMINI_MODEL)
    monthly_cap = store.get_monthly_spend_cap_usd()

    base_url = (ollama_url or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
    ollama_online = False
    gemma_models: list[str] = []
    all_models: list[str] = []
    ollama_detail = "Unreachable"

    try:
        with httpx.Client(timeout=timeout_sec) as client:
            resp = client.get(f"{base_url}/api/tags")
            if resp.status_code == 200:
                ollama_online = True
                models = resp.json().get("models") or []
                all_models = [str(m.get("name", "")) for m in models if m.get("name")]
                gemma_models = [m for m in all_models if "gemma" in m.lower()]
                if default_ollama_model in gemma_models:
                    gemma_models = [default_ollama_model] + [m for m in gemma_models if m != default_ollama_model]
                    ollama_detail = f"Online ({len(gemma_models)} Gemma model(s); default {default_ollama_model})"
                elif gemma_models:
                    ollama_detail = f"Online ({len(gemma_models)} Gemma model(s))"
                else:
                    ollama_detail = f"Online ({len(all_models)} model(s), no Gemma pulled)"
    except Exception:
        ollama_detail = f"Offline ({base_url})"

    env_gemini_key = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    gemini_key_present = bool(store.get_gemini_api_key())
    key_source = "env" if env_gemini_key else ("config" if gemini_key_present else "none")

    hermes_active = is_hermes_sidecar_active(hermes_heartbeat_path)
    ag_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    agy_path = find_agy_binary()
    ag_live = bool(hermes_active or ag_addr or agy_path)
    if hermes_active:
        ag_transport = "hermes_sidecar"
        ag_address = str(DEFAULT_HERMES_HEARTBEAT_PATH if hermes_heartbeat_path is None else hermes_heartbeat_path)
        ag_detail = "Hermes Desktop Bridge (Sidebar Live)"
    elif ag_addr:
        ag_transport = "conversation_service"
        ag_address = ag_addr
        ag_detail = f"Live LS ({ag_addr})"
    elif agy_path:
        ag_transport = "agy_cli"
        ag_address = agy_path
        ag_detail = f"Standalone agy CLI ({agy_path})"
    else:
        ag_transport = "local_mock"
        ag_address = "local-mock"
        ag_detail = "Local SQLite Harness Mode"

    ledger = spend_ledger or SpendLedger()
    budget = ledger.get_budget_status(monthly_cap_usd=monthly_cap)
    tracker = availability_tracker or AvailabilityTracker()
    local_tts_available = bool(find_local_tts_command() and shutil.which("ffmpeg"))
    availability = tracker.build_availability(
        gemini_configured=gemini_key_present,
        gemini_model=default_gemini_model,
        ollama_online=ollama_online,
        ollama_detail=ollama_detail,
        antigravity_live=ag_live,
        antigravity_detail=ag_detail,
        budget=budget,
        local_tts_available=local_tts_available,
    )

    timers_list = timer_manager.list_active() if timer_manager is not None else []
    mem_summary = memory.summary() if memory is not None else {"turns": 0, "ttl_sec": 300}
    ws_client = workspace_client or get_default_workspace_client()
    try:
        workspace = ws_client.get_workspace_status(probe_calendars=True)
    except Exception:
        workspace = {
            "calendar_oauth": False,
            "calendar_count": 0,
            "drive_oauth": False,
            "tasks_oauth": False,
            "gmail_oauth": False,
            "gcalendar_available": bool(shutil.which("gcalendar")),
            "gmail_available": bool(shutil.which("gmail")),
            "gdrive_available": bool(shutil.which("gdrive")),
            "tasks_available": False,
        }

    return {
        "ollama": {
            "online": ollama_online,
            "url": base_url,
            "default_model": default_ollama_model,
            "gemma_models": gemma_models,
            "models": all_models,
            "detail": ollama_detail,
        },
        "gemini": {
            "configured": gemini_key_present,
            "default_model": default_gemini_model,
            "key_source": key_source,
            "detail": (
                f"API Key Active ({default_gemini_model} ready)"
                if gemini_key_present
                else f"Set GEMINI_API_KEY or save key ({default_gemini_model})"
            ),
        },
        "antigravity": {
            "live_configured": ag_live,
            "hermes_sidecar_active": hermes_active,
            "transport": ag_transport,
            "address": ag_address,
            "agy_cli_path": agy_path or "",
            "detail": ag_detail,
        },
        "availability": availability,
        "budget": budget,
        "timers": timers_list,
        "memory": mem_summary,
        "workspace": workspace,
        "remote_bridge": {
            "tailscale_url": store.get_tailscale_bridge_url(),
            "auth_enabled": bool(store.get_bridge_auth_token()),
        },
    }


class RouteRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    preferred_mode: str | None = None
    auto_enqueue: bool = True


class QueryRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    preferred_mode: str | None = None
    ollama_model: str | None = None
    gemini_model: str | None = None


class TtsRequest(BaseModel):
    text: str = Field(..., min_length=1)


class TimerCreateRequest(BaseModel):
    duration_sec: int = Field(..., ge=1, le=86400)
    label: str = ""


class BudgetConfigRequest(BaseModel):
    monthly_spend_cap_usd: float | None = Field(default=None, ge=0.0)
    home_city: str | None = None


class QueueCreateRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    title: str = ""
    source_mode: str = "antigravity"


def create_bridge_app(
    queue_store: AntigravityQueueStore | None = None,
    router: SmartIntentRouter | None = None,
    dispatcher: AntigravityDispatcher | None = None,
    config_store: LocalConfigStore | None = None,
    executor: BackendExecutor | None = None,
) -> FastAPI:
    """Build the integrated lyra-bridge FastAPI application."""
    store = queue_store or AntigravityQueueStore()
    intent_router = router or SmartIntentRouter()
    ag_dispatcher = dispatcher or AntigravityDispatcher()
    cfg_store = config_store or LocalConfigStore()
    backend_executor = executor or BackendExecutor(
        queue_store=store,
        router=intent_router,
        dispatcher=ag_dispatcher,
        config_store=cfg_store,
    )
    availability_tracker = backend_executor.availability
    spend_ledger = backend_executor.spend_ledger
    timer_manager = backend_executor.timer_manager
    memory = backend_executor.memory

    def _on_tts_tier_event(tier: str, outcome: str, detail: str) -> None:
        if outcome == "cooldown":
            availability_tracker.mark_cooldown(tier, cooldown_sec=DEFAULT_COOLDOWN_SEC, detail=detail or "HTTP 429")
        elif outcome == "ready":
            availability_tracker.mark_ready(tier)
            if tier in ("tts_ursa", "tts_aoede"):
                spend_ledger.record_spend("tts", detail or tier, ESTIMATED_GEMINI_TTS_USD)

    app = FastAPI(title="lyra-bridge", version="0.2.0")
    app.state.queue_store = store
    app.state.router = intent_router
    app.state.dispatcher = ag_dispatcher
    app.state.config_store = cfg_store
    app.state.executor = backend_executor
    app.state.availability = availability_tracker
    app.state.spend_ledger = spend_ledger
    app.state.timer_manager = timer_manager
    app.state.memory = memory

    @app.middleware("http")
    async def _enforce_bridge_auth(request: Request, call_next: Any) -> Response:
        expected = cfg_store.get_bridge_auth_token()
        if not expected or request.url.path == "/health":
            return await call_next(request)

        # Tailscale Funnel proxies via 127.0.0.1 with proxy headers; ALWAYS require auth on proxied or non-local traffic.
        is_proxied = bool(
            request.headers.get("tailscale-funnel-request")
            or request.headers.get("x-forwarded-for")
            or request.headers.get("x-forwarded-host")
            or request.headers.get("x-forwarded-proto")
        )
        client_host = (request.client.host if request.client else "").strip().lower()
        is_direct_local = (not is_proxied) and client_host in ("127.0.0.1", "::1", "localhost", "testclient")
        if is_direct_local:
            return await call_next(request)

        provided = (request.headers.get("x-lyra-token") or "").strip()
        if not provided:
            auth_hdr = (request.headers.get("authorization") or "").strip()
            if auth_hdr.lower().startswith("bearer "):
                provided = auth_hdr[7:].strip()

        if not provided or not hmac.compare_digest(provided, expected):
            log_event(
                "bridge.auth",
                logging.WARNING,
                f"Rejected unauthorized {request.method} {request.url.path} (proxied={is_proxied})",
                event="auth.rejected",
                path=request.url.path,
                proxied=is_proxied,
            )
            return JSONResponse(
                status_code=401,
                content={"detail": "Unauthorized: valid X-Lyra-Token header required."},
            )
        return await call_next(request)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "lyra-bridge",
            "queued_tasks": len(store.list_tasks()),
        }

    @app.get("/backends")
    def backends() -> dict[str, Any]:
        return probe_backends(
            config_store=cfg_store,
            availability_tracker=availability_tracker,
            spend_ledger=spend_ledger,
            timer_manager=timer_manager,
            memory=memory,
        )

    @app.post("/config/budget")
    def update_budget_config(req: BudgetConfigRequest) -> dict[str, Any]:
        saved = cfg_store.save(
            monthly_spend_cap_usd=req.monthly_spend_cap_usd,
            home_city=req.home_city,
        )
        safe_config = {k: v for k, v in saved.items() if k not in ("gemini_api_key", "bridge_auth_token")}
        budget = spend_ledger.get_budget_status(monthly_cap_usd=cfg_store.get_monthly_spend_cap_usd())
        return {"config": safe_config, "budget": budget}

    @app.get("/timers")
    def list_timers() -> dict[str, Any]:
        return {"timers": timer_manager.list_active()}

    @app.post("/timers")
    def create_timer(req: TimerCreateRequest) -> dict[str, Any]:
        timer = timer_manager.create(req.duration_sec, label=req.label)
        return {"timer": timer.to_dict()}

    @app.get("/timers/fired")
    def pop_fired_timers() -> dict[str, Any]:
        return {"fired": timer_manager.pop_fired()}

    @app.delete("/timers/{timer_id}")
    def delete_timer(timer_id: int) -> dict[str, Any]:
        if not timer_manager.delete(timer_id):
            raise HTTPException(status_code=404, detail=f"Timer {timer_id} not found")
        return {"deleted": True, "id": timer_id}

    @app.post("/route")
    def route_prompt(req: RouteRequest) -> dict[str, Any]:
        decision = intent_router.classify(req.prompt, preferred_mode=req.preferred_mode)
        enqueued_id: int | None = None
        if req.auto_enqueue and decision.target_mode == "antigravity":
            task = store.enqueue(req.prompt, source_mode="lyra-router")
            enqueued_id = task.id
        return {
            "target_mode": decision.target_mode,
            "confidence": round(decision.confidence, 3),
            "rationale": decision.rationale,
            "suggested_backend": decision.suggested_backend,
            "enqueued_task_id": enqueued_id,
        }

    @app.post("/query")
    def execute_query(req: QueryRequest) -> dict[str, Any]:
        result = backend_executor.execute(
            prompt=req.prompt,
            preferred_mode=req.preferred_mode,
            ollama_model=req.ollama_model,
            gemini_model=req.gemini_model,
        )
        return result.to_dict()

    @app.post("/tts")
    def synthesize_tts(req: TtsRequest) -> Response:
        api_key = cfg_store.get_gemini_api_key()
        budget = spend_ledger.get_budget_status(monthly_cap_usd=cfg_store.get_monthly_spend_cap_usd())
        try:
            pcm_out = synthesize_ursa_pcm16(
                req.text,
                api_key=api_key,
                skip_gemini_tts=bool(budget["cap_reached"]),
                on_tier_event=_on_tts_tier_event,
            )
        except VoicePipelineError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return Response(
            content=pcm_out,
            media_type="audio/L16",
            headers={
                "X-Lyra-Voice": "Ursa",
                "X-Lyra-Sample-Rate": "16000",
            },
        )

    @app.post("/voice")
    async def handle_voice(request: Request) -> Response:
        test_prompt = (request.headers.get("x-lyra-test-prompt") or "").strip()
        audio_bytes = await request.body()
        api_key = cfg_store.get_gemini_api_key()
        current_mode_hdr = (request.headers.get("x-lyra-current-mode") or "").strip().lower()
        keep_mode = current_mode_hdr if current_mode_hdr in ("gemma", "gemini", "antigravity") else "gemini"

        if test_prompt:
            transcript = test_prompt
            log_event(
                "bridge.voice",
                logging.INFO,
                f"Voice test prompt override: {transcript!r}",
                event="voice.test_prompt",
                transcript=transcript,
                current_mode=keep_mode,
            )
        else:
            if not audio_bytes:
                raise HTTPException(status_code=400, detail="Empty audio payload.")
            if not api_key:
                raise HTTPException(status_code=503, detail="Gemini API key is not configured.")

            content_type = (request.headers.get("content-type") or "").lower()
            is_adpcm = ("ima-adpcm" in content_type) or ("adpcm" in content_type)
            is_wav = (not is_adpcm) and (("wav" in content_type) or audio_bytes[:4] == b"RIFF")

            if is_adpcm:
                try:
                    decoded_audio = decode_ima_adpcm_to_pcm16(audio_bytes)
                except VoicePipelineError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                audio_stats = analyze_pcm16(decoded_audio)
                audio_stats["adpcm_bytes"] = float(len(audio_bytes))
                stt_input = decoded_audio
                stt_is_wav = False
            else:
                audio_stats = analyze_pcm16(audio_bytes) if not is_wav else {"bytes": float(len(audio_bytes))}
                stt_input = audio_bytes
                stt_is_wav = is_wav

            log_event(
                "bridge.voice",
                logging.INFO,
                f"Received /voice audio ({len(audio_bytes)} bytes, adpcm={is_adpcm}, stats={audio_stats})",
                event="voice.rx",
                bytes=len(audio_bytes),
                is_adpcm=is_adpcm,
                is_wav=is_wav,
                current_mode=keep_mode,
                **audio_stats,
            )
            try:
                debug_wav = stt_input if stt_is_wav else pcm16_to_wav(normalize_pcm16(stt_input))
                Path("/tmp/lyra_last_voice.wav").write_bytes(debug_wav)
            except Exception:
                pass

            try:
                transcript = transcribe_audio(stt_input, api_key=api_key, is_wav=stt_is_wav)
            except VoicePipelineError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

            spend_ledger.record_spend("stt", "gemini-stt", ESTIMATED_GEMINI_STT_USD)

            log_event(
                "bridge.voice",
                logging.INFO,
                f"Voice STT transcript: {transcript!r}",
                event="voice.stt_ok",
                transcript=transcript,
                current_mode=keep_mode,
            )

        budget = spend_ledger.get_budget_status(monthly_cap_usd=cfg_store.get_monthly_spend_cap_usd())

        if not transcript:
            reply_text = "I didn't catch that. Hold the button and try again."
            try:
                pcm_out = synthesize_ursa_pcm16(
                    reply_text,
                    api_key=api_key,
                    skip_gemini_tts=bool(budget["cap_reached"]),
                    on_tier_event=_on_tts_tier_event,
                )
            except VoicePipelineError:
                pcm_out = b""
            return Response(
                content=pcm_out,
                media_type="audio/L16",
                headers={
                    "X-Lyra-Mode": keep_mode,
                    "X-Lyra-Transcript": "",
                    "X-Lyra-Reply": _ascii_header(reply_text, 300),
                    "X-Lyra-Card-Kind": "error",
                    "X-Lyra-Card-Title": "Lyra",
                    "X-Lyra-Card-Value": "Try Again",
                    "X-Lyra-Card-Sub": "Speak closer to mic",
                    "X-Lyra-Card-Headline": "Try Again",
                    "X-Lyra-Card-Subtitle": "Speak closer to mic",
                },
            )

        preferred_mode = resolve_voice_mode(
            transcript=transcript,
            current_mode=current_mode_hdr,
            preferred_mode=request.headers.get("x-lyra-preferred-mode"),
        )
        result = backend_executor.execute(transcript, preferred_mode=preferred_mode)
        reply_text = result.response_text if (result.ok and result.response_text) else (result.error or "Done.")
        spoken_text = (
            "Got it! I sent that task to your Antigravity Desktop sidebar."
            if (result.target_mode == "antigravity" and result.ok and "Desktop sidebar" in reply_text)
            else reply_text
        )

        # Re-check budget after LLM execution so TTS respects monthly spend cap immediately
        budget = spend_ledger.get_budget_status(monthly_cap_usd=cfg_store.get_monthly_spend_cap_usd())
        try:
            pcm_out = synthesize_ursa_pcm16(
                spoken_text,
                api_key=api_key,
                skip_gemini_tts=bool(budget["cap_reached"]),
                on_tier_event=_on_tts_tier_event,
            )
        except VoicePipelineError as exc:
            log_event(
                "bridge.voice",
                logging.WARNING,
                f"All TTS tiers failed; returning card headers with silent PCM fallback: {exc}",
                event="voice.tts_degraded",
                mode=result.target_mode,
            )
            pcm_out = b""

        card_value = _ascii_header(result.card_headline, 40)
        card_sub = _ascii_header(result.card_subtitle, 64)
        resp_headers = {
            "X-Lyra-Mode": _ascii_header(result.target_mode, 32),
            "X-Lyra-Transcript": _ascii_header(transcript, 240),
            "X-Lyra-Reply": _ascii_header(reply_text, 360),
            "X-Lyra-Card-Kind": _ascii_header(result.card_kind, 24),
            "X-Lyra-Card-Title": _ascii_header(result.card_title, 40),
            "X-Lyra-Card-Value": card_value,
            "X-Lyra-Card-Sub": card_sub,
            "X-Lyra-Card-Headline": card_value,
            "X-Lyra-Card-Subtitle": card_sub,
        }
        if result.timer_sec != 0:
            resp_headers["X-Lyra-Timer-Sec"] = str(int(result.timer_sec))
            resp_headers["X-Lyra-Timer-Label"] = _ascii_header(result.timer_label or "Timer", 24)
        return Response(
            content=pcm_out,
            media_type="audio/L16",
            headers=resp_headers,
        )

    @app.get("/queue")
    def list_queue() -> dict[str, Any]:
        return {"tasks": [t.to_dict() for t in store.list_tasks()]}

    @app.post("/queue")
    def create_queue_item(req: QueueCreateRequest) -> dict[str, Any]:
        task = store.enqueue(req.prompt, title=req.title, source_mode=req.source_mode)
        return {"task": task.to_dict()}

    @app.post("/queue/{task_id}/dispatch")
    def dispatch_queue_item(task_id: int, force_local_mock: bool = False) -> dict[str, Any]:
        task = store.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
        status, conv_id, summary = ag_dispatcher.dispatch(task, force_local_mock=force_local_mock)
        updated = store.update_status(task_id, status=status, result_summary=summary, conversation_id=conv_id or None)
        return {"task": updated.to_dict() if updated else task.to_dict()}

    @app.delete("/queue/{task_id}")
    def delete_queue_item(task_id: int) -> dict[str, Any]:
        deleted = store.delete_task(task_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
        return {"deleted": True, "id": task_id}

    return app


class EmbeddedBridgeServer:
    """Runs the lyra-bridge FastAPI server in a background daemon thread for the GUI."""

    def __init__(
        self,
        app: FastAPI,
        host: str = "0.0.0.0",
        port: int = 8765,
    ) -> None:
        self.app = app
        self.host = host
        self.port = port
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.is_running:
            return
        # If systemd `lyra-bridge.service` (or another bridge instance) already owns the port, reuse it cleanly.
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                log_event(
                    "bridge.server",
                    logging.INFO,
                    f"External lyra-bridge already listening on port {self.port}; reusing existing daemon",
                    event="bridge.reuse_existing",
                    port=self.port,
                )
                return
        except OSError:
            pass
        config = uvicorn.Config(
            self.app,
            host=self.host,
            port=self.port,
            log_level="warning",
            access_log=False,
        )
        self._server = uvicorn.Server(config)
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._thread = threading.Thread(target=self._server.run, name="lyra-bridge-uvicorn", daemon=True)
        self._thread.start()
        log_event(
            "bridge.server",
            logging.INFO,
            f"Embedded lyra-bridge listening on {self.base_url}",
            event="bridge.start",
            url=self.base_url,
        )

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._server = None
        self._thread = None
