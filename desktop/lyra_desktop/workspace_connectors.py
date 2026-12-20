"""24/7 standalone Google OAuth2 Workspace connectors (Calendar, Drive, Tasks, Gmail) with auto-refresh."""

from __future__ import annotations

import argparse
import html
import http.server
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .logging_setup import log_event

def _resolve_default_google_auth_dir() -> Path:
    env_dir = (os.environ.get("LYRA_GOOGLE_AUTH_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    local_cfg_auth = Path.home() / ".config" / "lyra-charm" / "google_auth"
    if local_cfg_auth.is_dir() and any(local_cfg_auth.glob("*.json")):
        return local_cfg_auth
    return Path.home() / "Antigravity Projects" / "gemma_agents" / "data" / "auth"


DEFAULT_GOOGLE_AUTH_DIR = _resolve_default_google_auth_dir()
DEFAULT_CREDENTIALS_PATH = DEFAULT_GOOGLE_AUTH_DIR / "credentials.json"
DEFAULT_CALENDAR_DRIVE_TOKEN_PATHS: tuple[Path, ...] = (
    DEFAULT_GOOGLE_AUTH_DIR / "token_calendar_drive.json",
    DEFAULT_GOOGLE_AUTH_DIR / "token_calendar.json",
)
DEFAULT_TASKS_TOKEN_PATHS: tuple[Path, ...] = (
    DEFAULT_GOOGLE_AUTH_DIR / "token_tasks.json",
    DEFAULT_GOOGLE_AUTH_DIR / "token_calendar_tasks.json",
)
DEFAULT_GMAIL_TOKEN_PATH = Path.home() / ".config" / "lyra-charm" / "token_gmail.json"

GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"

CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar"
DRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
TASKS_SCOPE = "https://www.googleapis.com/auth/tasks"
GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"

CALENDAR_LIST_CACHE_TTL_SEC = 600.0  # 10 minutes
LONG_BANNER_THRESHOLD_DAYS = 14

_WEEKDAYS: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}

_MONTHS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_WEEKDAY_RE = re.compile(
    r"\b(?:(this|next|on)\s+)?(monday|mon|tuesday|tues?|wednesday|wed|thursday|thurs?|friday|fri|saturday|sat|sunday|sun)\b",
    re.IGNORECASE,
)
_MONTH_DAY_RE = re.compile(
    r"\b(january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|"
    r"september|sept|sep|october|oct|november|nov|december|dec)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b",
    re.IGNORECASE,
)
_SLASH_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")

_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "this",
        "that",
        "what",
        "whats",
        "when",
        "have",
        "calendar",
        "schedule",
        "events",
        "today",
        "tomorrow",
        "yesterday",
        "week",
        "next",
        "rates",
        "time",
        "day",
    }
)


@dataclass(frozen=True)
class DateRangeResult:
    start: datetime
    end: datetime
    label: str
    is_multi_day: bool = False


def _get_tz(tz_name: str = "America/Chicago") -> Any:
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return datetime.now().astimezone().tzinfo or timezone.utc


def _day_bounds(start_d: date, end_d: date, tz: Any, label: str) -> DateRangeResult:
    start_dt = datetime(start_d.year, start_d.month, start_d.day, 0, 0, 0, tzinfo=tz)
    end_dt = datetime(end_d.year, end_d.month, end_d.day, 23, 59, 59, tzinfo=tz)
    return DateRangeResult(start=start_dt, end=end_dt, label=label, is_multi_day=(end_d > start_d))


def _format_day_label(target: date, today_d: date) -> str:
    if target == today_d:
        return "today"
    if target == today_d + timedelta(days=1):
        return "tomorrow"
    if target == today_d - timedelta(days=1):
        return "yesterday"
    return target.strftime("%A, %b %d").replace(" 0", " ")


def resolve_date_range(
    prompt: str,
    tz_name: str = "America/Chicago",
    *,
    now: datetime | None = None,
) -> DateRangeResult:
    """Resolve natural-language date or range phrases in a prompt into timezone-aware bounds."""
    tz = _get_tz(tz_name)
    local_now = now.astimezone(tz) if now is not None else datetime.now(tz)
    today_d = local_now.date()
    text = (prompt or "").strip()
    lower = text.lower()

    # 1. Explicit named month/day: "Dec 25", "December 24th", "Jan 3, 2027"
    m_named = _MONTH_DAY_RE.search(text)
    if m_named:
        month = _MONTHS[m_named.group(1).lower()]
        day = int(m_named.group(2))
        explicit_year = int(m_named.group(3)) if m_named.group(3) else None
        year = explicit_year or today_d.year
        try:
            target = date(year, month, day)
            if explicit_year is None and (today_d - target).days > 30:
                target = date(year + 1, month, day)
            return _day_bounds(target, target, tz, _format_day_label(target, today_d))
        except ValueError:
            pass

    # 2. Explicit numeric slash date: "12/25", "12/25/2026"
    m_slash = _SLASH_DATE_RE.search(text)
    if m_slash:
        month = int(m_slash.group(1))
        day = int(m_slash.group(2))
        raw_year = m_slash.group(3)
        explicit_year = (2000 + int(raw_year)) if (raw_year and len(raw_year) == 2) else (int(raw_year) if raw_year else None)
        year = explicit_year or today_d.year
        try:
            target = date(year, month, day)
            if explicit_year is None and (today_d - target).days > 30:
                target = date(year + 1, month, day)
            return _day_bounds(target, target, tz, _format_day_label(target, today_d))
        except ValueError:
            pass

    # 3. Relative multi-day ranges
    if re.search(r"\bthis\s+weekend\b", lower):
        wd = today_d.weekday()
        if wd == 6:  # Sunday
            sat, sun = today_d, today_d
        elif wd == 5:  # Saturday
            sat, sun = today_d, today_d + timedelta(days=1)
        else:
            sat = today_d + timedelta(days=(5 - wd))
            sun = sat + timedelta(days=1)
        return _day_bounds(sat, sun, tz, "this weekend")

    if re.search(r"\bnext\s+week\b", lower):
        days_to_next_mon = 7 - today_d.weekday()
        start_d = today_d + timedelta(days=days_to_next_mon)
        end_d = start_d + timedelta(days=6)
        return _day_bounds(start_d, end_d, tz, "next week")

    if re.search(r"\bthis\s+week\b", lower):
        days_to_sun = 6 - today_d.weekday()
        end_d = today_d + timedelta(days=days_to_sun)
        return _day_bounds(today_d, end_d, tz, "this week")

    # 4. Named weekdays: "next Thursday", "this Friday", "on Monday", bare "Thursday"
    m_wd = _WEEKDAY_RE.search(text)
    if m_wd:
        qualifier = (m_wd.group(1) or "").lower()
        target_wd = _WEEKDAYS[m_wd.group(2).lower()]
        delta = (target_wd - today_d.weekday()) % 7
        if delta == 0 and qualifier == "next":
            delta = 7
        target = today_d + timedelta(days=delta)
        return _day_bounds(target, target, tz, _format_day_label(target, today_d))

    # 5. Relative single days
    if re.search(r"\btomorrow\b", lower):
        target = today_d + timedelta(days=1)
        return _day_bounds(target, target, tz, "tomorrow")

    if re.search(r"\byesterday\b", lower):
        target = today_d - timedelta(days=1)
        return _day_bounds(target, target, tz, "yesterday")

    # 6. Default: today
    return _day_bounds(today_d, today_d, tz, "today")


_CALENDAR_FILTER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bon\s+(?:my\s+|the\s+)?([a-zA-Z0-9'’\s-]{2,32}?)\s+calendar\b", re.IGNORECASE),
    re.compile(r"\b(?:my|the)\s+([a-zA-Z0-9'’\s-]{2,28}?)\s+calendar\b", re.IGNORECASE),
    re.compile(r"\b([a-zA-Z0-9'’]+)\s+calendar\b", re.IGNORECASE),
    re.compile(
        r"\bon\s+(personal|work|family|dinner|birthdays?|holidays?|healthcare|moon)\b",
        re.IGNORECASE,
    ),
)

_GENERIC_CALENDAR_WORDS = frozenset(
    {
        "my",
        "the",
        "a",
        "all",
        "any",
        "google",
        "full",
        "main",
        "on",
        "in",
        "for",
        "what",
        "whats",
        "check",
        "calendar",
        "schedule",
        "events",
        "appointments",
    }
)
_DYNAMIC_CAL_SKIP_WORDS = _GENERIC_CALENDAR_WORDS | frozenset({"personal"})


def extract_calendar_filter(
    prompt: str,
    available_calendars: list[dict[str, Any]] | None = None,
) -> str | None:
    """Extract an explicit calendar filter name (e.g. 'personal', 'work', or a live calendar name), or None for ALL."""
    text = (prompt or "").strip()
    if not text:
        return None
    for pat in _CALENDAR_FILTER_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        raw = m.group(1).strip().strip("'\"").replace("’", "'")
        cleaned = re.sub(r"\b(?:my|the|google)\b", "", raw, flags=re.IGNORECASE).strip()
        cleaned = re.sub(r"'s$", "", cleaned, flags=re.IGNORECASE).strip()
        if not cleaned or cleaned.lower() in _GENERIC_CALENDAR_WORDS:
            continue
        if cleaned.lower() in _WEEKDAYS or cleaned.lower() in ("today", "tomorrow", "yesterday", "week", "next"):
            continue
        return cleaned.lower()

    # Dynamic match against any live calendar summary (e.g. "on Alice's schedule" or "on Dinner")
    if available_calendars:
        lower_prompt = text.lower().replace("’", "'")
        prompt_tokens = set(re.findall(r"[a-z0-9]+", lower_prompt))
        for cal in available_calendars:
            summary = str(cal.get("summary") or "").strip()
            if not summary:
                continue
            sum_low = summary.lower().replace("’", "'")
            if len(sum_low) >= 4 and sum_low in lower_prompt:
                return sum_low
            # Match distinctive words from calendar summary (e.g. possessive owner name or team name)
            cal_words = [
                re.sub(r"'s$", "", w)
                for w in re.findall(r"[a-z0-9']+", sum_low)
            ]
            for w in cal_words:
                if len(w) < 3 or w in _DYNAMIC_CAL_SKIP_WORDS or w in _STOPWORDS or w in _WEEKDAYS:
                    continue
                if w in prompt_tokens and re.search(
                    rf"\b(?:on\s+{re.escape(w)}|{re.escape(w)}(?:'s)?\s+(?:calendar|schedule|events|appointments))\b",
                    lower_prompt,
                ):
                    return w
    return None


def _atomic_write_json_0600(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".token-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _parse_iso_expiry(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _load_installed_client_creds(credentials_path: Path = DEFAULT_CREDENTIALS_PATH) -> dict[str, str]:
    if not credentials_path.is_file():
        return {}
    try:
        raw = json.loads(credentials_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    inner = raw.get("installed") or raw.get("web") or raw
    if not isinstance(inner, dict):
        return {}
    return {
        "client_id": str(inner.get("client_id") or "").strip(),
        "client_secret": str(inner.get("client_secret") or "").strip(),
        "auth_uri": str(inner.get("auth_uri") or GOOGLE_AUTH_URI).strip(),
        "token_uri": str(inner.get("token_uri") or GOOGLE_TOKEN_URI).strip(),
    }


class OAuth2TokenManager:
    """Thread-safe Google OAuth2 token loader & auto-refresher using stdlib + httpx."""

    def __init__(
        self,
        token_paths: tuple[Path, ...] | list[Path],
        *,
        credentials_path: Path = DEFAULT_CREDENTIALS_PATH,
        http_client: httpx.Client | None = None,
        timeout_sec: float = 10.0,
    ) -> None:
        self._token_paths = tuple(Path(p) for p in token_paths)
        self._credentials_path = Path(credentials_path)
        self._http_client = http_client
        self._timeout_sec = float(timeout_sec)
        self._lock = threading.Lock()
        self._active_path: Path | None = None
        self._cached_data: dict[str, Any] | None = None

    def _find_token_file(self) -> Path | None:
        for path in self._token_paths:
            if path.is_file():
                return path
        return None

    def _load_locked(self) -> tuple[Path | None, dict[str, Any] | None]:
        path = self._find_token_file()
        if path is None:
            self._active_path = None
            self._cached_data = None
            return None, None
        if self._cached_data is not None and self._active_path == path:
            return path, self._cached_data
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None, None
        if not isinstance(data, dict):
            return None, None
        self._active_path = path
        self._cached_data = data
        return path, data

    def is_configured(self, *, required_scope_substr: str | None = None) -> bool:
        with self._lock:
            _, data = self._load_locked()
            if not data:
                return False
            has_usable = bool(data.get("refresh_token")) or bool(data.get("token"))
            if not has_usable:
                return False
            if required_scope_substr:
                scopes = data.get("scopes") or []
                if isinstance(scopes, str):
                    scopes = scopes.split()
                if not any(required_scope_substr in str(s) for s in scopes):
                    return False
            return True

    def get_access_token(self, *, force_refresh: bool = False) -> str | None:
        """Return a valid Bearer access token, automatically refreshing via refresh_token if expired."""
        with self._lock:
            path, data = self._load_locked()
            if not path or not data:
                return None

            token = str(data.get("token") or data.get("access_token") or "").strip()
            expiry = _parse_iso_expiry(data.get("expiry"))
            now_utc = datetime.now(timezone.utc)
            needs_refresh = force_refresh or (not token) or (expiry is None) or (expiry <= now_utc + timedelta(seconds=120))

            if not needs_refresh:
                return token

            refresh_token = str(data.get("refresh_token") or "").strip()
            if not refresh_token:
                return token or None

            fallback_creds = _load_installed_client_creds(self._credentials_path)
            client_id = str(data.get("client_id") or fallback_creds.get("client_id") or "").strip()
            client_secret = str(data.get("client_secret") or fallback_creds.get("client_secret") or "").strip()
            token_uri = str(data.get("token_uri") or fallback_creds.get("token_uri") or GOOGLE_TOKEN_URI).strip()

            if not client_id or not client_secret:
                log_event(
                    "workspace.oauth",
                    logging.WARNING,
                    f"Missing OAuth2 client credentials for {path.name}",
                    event="workspace.oauth_missing_client",
                )
                return token or None

            client = self._http_client or httpx.Client(timeout=self._timeout_sec)
            close_after = self._http_client is None
            try:
                resp = client.post(
                    token_uri,
                    data={
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "refresh_token": refresh_token,
                        "grant_type": "refresh_token",
                    },
                )
            except Exception as exc:
                log_event(
                    "workspace.oauth",
                    logging.WARNING,
                    f"OAuth2 token refresh network error for {path.name}: {exc}",
                    event="workspace.oauth_refresh_error",
                )
                return token or None
            finally:
                if close_after:
                    client.close()

            if resp.status_code != 200:
                log_event(
                    "workspace.oauth",
                    logging.WARNING,
                    f"OAuth2 token refresh failed for {path.name} (HTTP {resp.status_code})",
                    event="workspace.oauth_refresh_http_error",
                    status_code=resp.status_code,
                )
                return token or None

            try:
                refreshed = resp.json()
            except Exception:
                return token or None

            new_token = str(refreshed.get("access_token") or "").strip()
            if not new_token:
                return token or None

            expires_in = int(refreshed.get("expires_in") or 3600)
            new_expiry = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat().replace("+00:00", "Z")
            updated = dict(data)
            updated["token"] = new_token
            updated["expiry"] = new_expiry
            if refreshed.get("refresh_token"):
                updated["refresh_token"] = str(refreshed["refresh_token"]).strip()
            self._cached_data = updated
            try:
                _atomic_write_json_0600(path, updated)
            except OSError as exc:
                log_event(
                    "workspace.oauth",
                    logging.WARNING,
                    f"Could not persist refreshed OAuth2 token to {path.name}: {exc}",
                    event="workspace.oauth_save_error",
                )
            log_event(
                "workspace.oauth",
                logging.INFO,
                f"Refreshed OAuth2 access token ({path.name})",
                event="workspace.oauth_refreshed",
            )
            return new_token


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


def _parse_gmail_cli_table(stdout: str, max_items: int = 3) -> str:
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
        return " | ".join(lines[:max_items])[:260]

    spans = [(m.start(), m.end()) for m in re.finditer(r"-+", lines[sep_idx])]
    data_rows = lines[sep_idx + 1 :]
    if not data_rows:
        return "You have no unread emails."

    summaries: list[str] = []
    for row in data_rows[:max_items]:
        if len(spans) >= 3:
            frm_s, frm_e = spans[1]
            sub_s, sub_e = spans[2]
            sender = re.sub(r"\s*<.*$", "", row[frm_s:frm_e].strip()).strip()
            subject = row[sub_s:sub_e].strip()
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


def _is_long_banner_event(ev: dict[str, Any]) -> bool:
    """Return True for multi-week background all-day banners (> 14 days duration)."""
    start_obj = ev.get("start") if isinstance(ev.get("start"), dict) else {}
    end_obj = ev.get("end") if isinstance(ev.get("end"), dict) else {}
    s_date_raw = str(start_obj.get("date") or "").strip()
    e_date_raw = str(end_obj.get("date") or "").strip()
    if not s_date_raw or not e_date_raw:
        return False
    try:
        s_d = date.fromisoformat(s_date_raw)
        e_d = date.fromisoformat(e_date_raw)
    except ValueError:
        return False
    return (e_d - s_d).days > LONG_BANNER_THRESHOLD_DAYS


def _prompt_mentions_summary(prompt: str, summary: str) -> bool:
    prompt_words = {w for w in re.findall(r"[a-z0-9]+", (prompt or "").lower()) if len(w) >= 3 and w not in _STOPWORDS}
    summary_words = {w for w in re.findall(r"[a-z0-9]+", (summary or "").lower()) if len(w) >= 3 and w not in _STOPWORDS}
    return bool(prompt_words & summary_words)


class GoogleWorkspaceClient:
    """Unified standalone Google Workspace client (Calendar across all calendars, Drive, Tasks, Gmail)."""

    def __init__(
        self,
        *,
        calendar_drive_tokens: tuple[Path, ...] | list[Path] = DEFAULT_CALENDAR_DRIVE_TOKEN_PATHS,
        tasks_tokens: tuple[Path, ...] | list[Path] = DEFAULT_TASKS_TOKEN_PATHS,
        gmail_token_path: Path = DEFAULT_GMAIL_TOKEN_PATH,
        credentials_path: Path = DEFAULT_CREDENTIALS_PATH,
        tz_name: str = "America/Chicago",
        http_client: httpx.Client | None = None,
        timeout_sec: float = 10.0,
    ) -> None:
        self._tz_name = tz_name
        self._http_client = http_client
        self._timeout_sec = float(timeout_sec)
        self._cal_drive_mgr = OAuth2TokenManager(
            calendar_drive_tokens,
            credentials_path=credentials_path,
            http_client=http_client,
            timeout_sec=timeout_sec,
        )
        self._tasks_mgr = OAuth2TokenManager(
            tasks_tokens,
            credentials_path=credentials_path,
            http_client=http_client,
            timeout_sec=timeout_sec,
        )
        self._gmail_mgr = OAuth2TokenManager(
            (gmail_token_path,),
            credentials_path=credentials_path,
            http_client=http_client,
            timeout_sec=timeout_sec,
        )
        self._cal_cache_lock = threading.Lock()
        self._cal_cache: list[dict[str, Any]] = []
        self._cal_cache_at: float = 0.0

    def _authed_get(
        self,
        token_mgr: OAuth2TokenManager,
        url: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response | None:
        token = token_mgr.get_access_token()
        if not token:
            return None
        client = self._http_client or httpx.Client(timeout=self._timeout_sec)
        close_after = self._http_client is None
        try:
            resp = client.get(url, headers={"Authorization": f"Bearer {token}"}, params=params)
            if resp.status_code == 401:
                refreshed = token_mgr.get_access_token(force_refresh=True)
                if refreshed:
                    resp = client.get(url, headers={"Authorization": f"Bearer {refreshed}"}, params=params)
            return resp
        except Exception as exc:
            log_event(
                "workspace.api",
                logging.WARNING,
                f"Workspace API GET failed ({url.split('?')[0]}): {exc}",
                event="workspace.api_error",
            )
            return None
        finally:
            if close_after:
                client.close()

    def list_calendars(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Return cached list of accessible Google Calendars (10-minute TTL)."""
        now = time.monotonic()
        with self._cal_cache_lock:
            if not force_refresh and self._cal_cache and (now - self._cal_cache_at) < CALENDAR_LIST_CACHE_TTL_SEC:
                return list(self._cal_cache)

        resp = self._authed_get(
            self._cal_drive_mgr,
            "https://www.googleapis.com/calendar/v3/users/me/calendarList",
            params={"minAccessRole": "reader", "showHidden": "false"},
        )
        if resp is None or resp.status_code != 200:
            with self._cal_cache_lock:
                return list(self._cal_cache)

        try:
            items = resp.json().get("items") or []
        except Exception:
            items = []

        calendars: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            cal_id = str(item["id"])
            summary = str(item.get("summaryOverride") or item.get("summary") or cal_id).strip()
            calendars.append(
                {
                    "id": cal_id,
                    "summary": summary,
                    "primary": bool(item.get("primary", False)),
                }
            )

        with self._cal_cache_lock:
            self._cal_cache = calendars
            self._cal_cache_at = time.monotonic()
        return list(calendars)

    def _select_calendars(self, calendars: list[dict[str, Any]], cal_filter: str | None) -> list[dict[str, Any]]:
        if not cal_filter:
            return calendars
        needle = cal_filter.lower().strip()
        matched: list[dict[str, Any]] = []
        for cal in calendars:
            name_low = cal["summary"].lower()
            if needle in name_low:
                matched.append(cal)
            elif needle == "personal" and cal.get("primary"):
                matched.append(cal)
        return matched if matched else calendars

    def lookup_calendar(
        self,
        prompt: str = "",
        *,
        now: datetime | None = None,
        max_items: int = 5,
    ) -> str | None:
        """Aggregate events across ALL accessible Google Calendars (or filtered calendar) for natural dates."""
        if not self._cal_drive_mgr.is_configured(required_scope_substr="calendar"):
            return None

        date_range = resolve_date_range(prompt, tz_name=self._tz_name, now=now)
        calendars = self.list_calendars()
        if not calendars:
            calendars = [{"id": "primary", "summary": "Personal", "primary": True}]
        cal_filter = extract_calendar_filter(prompt, available_calendars=calendars)
        target_cals = self._select_calendars(calendars, cal_filter)

        params = {
            "timeMin": date_range.start.isoformat(),
            "timeMax": date_range.end.isoformat(),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": "25",
        }

        def _fetch_one(cal: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
            encoded_id = urllib.parse.quote(cal["id"], safe="")
            url = f"https://www.googleapis.com/calendar/v3/calendars/{encoded_id}/events"
            resp = self._authed_get(self._cal_drive_mgr, url, params=params)
            if resp is None or resp.status_code != 200:
                return []
            try:
                items = resp.json().get("items") or []
            except Exception:
                return []
            return [(cal, ev) for ev in items if isinstance(ev, dict) and ev.get("status") != "cancelled"]

        raw_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        if len(target_cals) == 1 or self._http_client is not None:
            for cal in target_cals:
                raw_pairs.extend(_fetch_one(cal))
        else:
            with ThreadPoolExecutor(max_workers=min(8, len(target_cals))) as pool:
                for batch in pool.map(_fetch_one, target_cals):
                    raw_pairs.extend(batch)

        tz = _get_tz(self._tz_name)
        seen: set[tuple[str, str]] = set()
        timed: list[tuple[str, str]] = []
        all_day: list[tuple[str, str]] = []

        for cal, ev in raw_pairs:
            summary = str(ev.get("summary") or "Untitled event").strip()
            if _is_long_banner_event(ev) and not _prompt_mentions_summary(prompt, summary):
                continue

            start_obj = ev.get("start") if isinstance(ev.get("start"), dict) else {}
            start_dt_str = str(start_obj.get("dateTime") or "").strip()
            start_d_str = str(start_obj.get("date") or "").strip()
            if start_dt_str:
                dedup_key = (summary.lower(), start_dt_str)
            else:
                dedup_key = (summary.lower(), start_d_str if date_range.is_multi_day else "all_day")
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            cal_name = cal["summary"]
            is_primary = bool(cal.get("primary"))
            show_cal_tag = (not is_primary) and (cal_name.lower() not in summary.lower())
            cal_suffix = f" ({cal_name})" if show_cal_tag else ""

            if start_dt_str:
                sort_key = start_dt_str
                try:
                    dt_local = datetime.fromisoformat(start_dt_str.replace("Z", "+00:00")).astimezone(tz)
                    sort_key = dt_local.isoformat()
                    time_part = dt_local.strftime("%I:%M %p").lstrip("0")
                    if date_range.is_multi_day:
                        day_part = dt_local.strftime("%a")
                        prefix_time = f"{day_part} {time_part}"
                    else:
                        prefix_time = time_part
                except ValueError:
                    prefix_time = start_dt_str
                timed.append((sort_key, f"{prefix_time}: {summary}{cal_suffix}"))
            else:
                sort_key = start_d_str or "9999-99-99"
                if date_range.is_multi_day and start_d_str:
                    try:
                        d_obj = date.fromisoformat(start_d_str)
                        prefix_d = f"{d_obj.strftime('%a')} all day"
                    except ValueError:
                        prefix_d = "All day"
                else:
                    prefix_d = "All day"
                all_day.append((sort_key, f"{prefix_d}: {summary}{cal_suffix}"))

        timed.sort(key=lambda item: item[0])
        all_day.sort(key=lambda item: item[0])
        ordered = [label for _, label in timed] + [label for _, label in all_day]

        filter_note = f" on {cal_filter}" if cal_filter else ""
        if not ordered:
            return f"You have no events on your calendar{filter_note} for {date_range.label}."

        shown = ordered[:max_items]
        noun = "event" if len(ordered) == 1 else "events"
        more = f" (+{len(ordered) - len(shown)} more)" if len(ordered) > len(shown) else ""
        return f"{len(ordered)} {noun} for {date_range.label}{filter_note}: {'; '.join(shown)}{more}."

    def lookup_drive(self, prompt: str = "", *, max_items: int = 5) -> str | None:
        """Query Google Drive recent files or name-contains search via standalone OAuth2."""
        if not self._cal_drive_mgr.is_configured(required_scope_substr="drive"):
            return None

        search_term = _extract_drive_search_term(prompt)
        q_parts = ["trashed = false"]
        if search_term:
            escaped = search_term.replace("\\", "\\\\").replace("'", "\\'")
            q_parts.append(f"name contains '{escaped}'")

        resp = self._authed_get(
            self._cal_drive_mgr,
            "https://www.googleapis.com/drive/v3/files",
            params={
                "q": " and ".join(q_parts),
                "orderBy": "modifiedTime desc",
                "pageSize": str(max_items),
                "fields": "files(id,name,mimeType,modifiedTime)",
            },
        )
        if resp is None or resp.status_code != 200:
            return None

        try:
            files = resp.json().get("files") or []
        except Exception:
            files = []

        names = [str(f.get("name", "")).strip() for f in files if isinstance(f, dict) and f.get("name")]
        if not names:
            if search_term:
                return f"I couldn't find any Google Drive files matching {search_term}."
            return "You have no recent Google Drive files."

        if search_term:
            return f"Found Google Drive files matching {search_term}: {'; '.join(names[:max_items])}."
        return f"Your recent Google Drive files are: {'; '.join(names[:max_items])}."

    def lookup_tasks(self, prompt: str = "", *, max_items: int = 5) -> str | None:
        """Query open Google Tasks across all task lists via standalone OAuth2."""
        if not self._tasks_mgr.is_configured(required_scope_substr="tasks"):
            return None

        lists_resp = self._authed_get(
            self._tasks_mgr,
            "https://tasks.googleapis.com/tasks/v1/users/@me/lists",
            params={"maxResults": "20"},
        )
        if lists_resp is None or lists_resp.status_code != 200:
            return None

        try:
            task_lists = lists_resp.json().get("items") or []
        except Exception:
            task_lists = []

        valid_lists = [
            {"id": str(tl["id"]), "title": str(tl.get("title") or "Tasks").strip()}
            for tl in task_lists
            if isinstance(tl, dict) and tl.get("id")
        ]
        if not valid_lists:
            return "You have no open tasks on your list."

        def _fetch_list(tl: dict[str, Any]) -> list[tuple[str, str]]:
            encoded_id = urllib.parse.quote(tl["id"], safe="")
            resp = self._authed_get(
                self._tasks_mgr,
                f"https://tasks.googleapis.com/tasks/v1/lists/{encoded_id}/tasks",
                params={"showCompleted": "false", "showHidden": "false", "maxResults": "20"},
            )
            if resp is None or resp.status_code != 200:
                return []
            try:
                items = resp.json().get("items") or []
            except Exception:
                return []
            found: list[tuple[str, str]] = []
            for item in items:
                if not isinstance(item, dict) or item.get("status") == "completed":
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                due_raw = str(item.get("due") or "").strip()
                due_tag = ""
                sort_key = "9999-99-99"
                if due_raw:
                    sort_key = due_raw
                    try:
                        due_d = datetime.fromisoformat(due_raw.replace("Z", "+00:00")).date()
                        due_tag = f" (due {due_d.strftime('%b %d').replace(' 0', ' ')})"
                    except ValueError:
                        pass
                list_tag = f" [{tl['title']}]" if len(valid_lists) > 1 and tl["title"].lower() != "my tasks" else ""
                found.append((sort_key, f"{title}{due_tag}{list_tag}"))
            return found

        all_tasks: list[tuple[str, str]] = []
        if len(valid_lists) == 1 or self._http_client is not None:
            for tl in valid_lists:
                all_tasks.extend(_fetch_list(tl))
        else:
            with ThreadPoolExecutor(max_workers=min(6, len(valid_lists))) as pool:
                for batch in pool.map(_fetch_list, valid_lists):
                    all_tasks.extend(batch)

        if not all_tasks:
            return "You have no open tasks on your list."

        all_tasks.sort(key=lambda item: item[0])
        shown = [label for _, label in all_tasks[:max_items]]
        noun = "open task" if len(all_tasks) == 1 else "open tasks"
        more = f" (+{len(all_tasks) - len(shown)} more)" if len(all_tasks) > len(shown) else ""
        return f"You have {len(all_tasks)} {noun}: {'; '.join(shown)}{more}."

    def lookup_gmail_unread(self, prompt: str = "", *, max_items: int = 5) -> str | None:
        """Query unread Gmail messages via standalone OAuth2 (`token_gmail.json`), falling back to `gmail` CLI."""
        if self._gmail_mgr.is_configured(required_scope_substr="gmail"):
            list_resp = self._authed_get(
                self._gmail_mgr,
                "https://gmail.googleapis.com/gmail/v1/users/me/messages",
                params={"q": "is:unread", "maxResults": str(max_items)},
            )
            if list_resp is not None and list_resp.status_code == 200:
                try:
                    data = list_resp.json()
                    messages = data.get("messages") or []
                    est_total = int(data.get("resultSizeEstimate") or len(messages))
                except Exception:
                    messages, est_total = [], 0

                if not messages:
                    return "You have no unread emails."

                def _fetch_meta(msg: dict[str, Any]) -> str:
                    mid = str(msg.get("id") or "")
                    if not mid:
                        return ""
                    r = self._authed_get(
                        self._gmail_mgr,
                        f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{mid}",
                        params={"format": "metadata", "metadataHeaders": ["From", "Subject"]},
                    )
                    if r is None or r.status_code != 200:
                        return ""
                    try:
                        hdrs = r.json().get("payload", {}).get("headers") or []
                    except Exception:
                        hdrs = []
                    sender = ""
                    subject = ""
                    for h in hdrs:
                        if not isinstance(h, dict):
                            continue
                        name = str(h.get("name") or "").lower()
                        val = str(h.get("value") or "").strip()
                        if name == "from":
                            sender = re.sub(r"\s*<.*$", "", val).strip().strip('"')
                        elif name == "subject":
                            subject = val
                    if sender and subject:
                        return f"{sender} - {subject}"
                    return subject or sender

                summaries: list[str] = []
                msg_slice = [m for m in messages[:max_items] if isinstance(m, dict)]
                if len(msg_slice) == 1 or self._http_client is not None:
                    summaries = [s for s in (_fetch_meta(m) for m in msg_slice) if s]
                else:
                    with ThreadPoolExecutor(max_workers=min(5, len(msg_slice))) as pool:
                        summaries = [s for s in pool.map(_fetch_meta, msg_slice) if s]

                count = max(len(msg_slice), est_total)
                noun = "unread email" if count == 1 else "unread emails"
                if summaries:
                    return f"You have {count} {noun}: {'; '.join(summaries)}."
                return f"You have {count} {noun}."

        # Fallback: `gmail` plugin CLI if on PATH
        cli = shutil.which("gmail")
        if not cli:
            return None
        try:
            proc = subprocess.run(
                [cli, "readonly", "search", "is:unread", "--max", str(max_items)],
                capture_output=True,
                text=True,
                timeout=8.0,
                check=False,
            )
        except Exception:
            return None
        if proc.returncode != 0:
            return None
        return _parse_gmail_cli_table(proc.stdout, max_items=max_items)

    def get_workspace_status(self, *, probe_calendars: bool = True) -> dict[str, Any]:
        """Return live connector readiness dict for `probe_backends()`."""
        cal_oauth = self._cal_drive_mgr.is_configured(required_scope_substr="calendar")
        drive_oauth = self._cal_drive_mgr.is_configured(required_scope_substr="drive")
        tasks_oauth = self._tasks_mgr.is_configured(required_scope_substr="tasks")
        gmail_oauth = self._gmail_mgr.is_configured(required_scope_substr="gmail")

        cal_count = 0
        if cal_oauth:
            with self._cal_cache_lock:
                cal_count = len(self._cal_cache)
            if cal_count == 0 and probe_calendars:
                try:
                    cal_count = len(self.list_calendars())
                except Exception:
                    cal_count = 0

        gcal_cli = bool(shutil.which("gcalendar"))
        gdrive_cli = bool(shutil.which("gdrive"))
        gmail_cli = bool(shutil.which("gmail"))

        return {
            "calendar_oauth": cal_oauth,
            "calendar_count": cal_count,
            "drive_oauth": drive_oauth,
            "tasks_oauth": tasks_oauth,
            "gmail_oauth": gmail_oauth,
            "gcalendar_available": cal_oauth or gcal_cli,
            "gdrive_available": drive_oauth or gdrive_cli,
            "tasks_available": tasks_oauth,
            "gmail_available": gmail_oauth or gmail_cli,
        }


_DEFAULT_WORKSPACE_CLIENT: GoogleWorkspaceClient | None = None
_DEFAULT_WORKSPACE_LOCK = threading.Lock()


def get_default_workspace_client() -> GoogleWorkspaceClient:
    global _DEFAULT_WORKSPACE_CLIENT
    with _DEFAULT_WORKSPACE_LOCK:
        if _DEFAULT_WORKSPACE_CLIENT is None:
            _DEFAULT_WORKSPACE_CLIENT = GoogleWorkspaceClient()
        return _DEFAULT_WORKSPACE_CLIENT


def run_oauth_browser_flow(
    scopes: list[str],
    output_path: Path,
    *,
    credentials_path: Path = DEFAULT_CREDENTIALS_PATH,
    timeout_sec: float = 180.0,
    open_browser: bool = True,
) -> Path:
    """Run local 127.0.0.1 OAuth2 installed-app flow and save refreshable token JSON with 0o600 permissions."""
    creds = _load_installed_client_creds(credentials_path)
    client_id = creds.get("client_id", "")
    client_secret = creds.get("client_secret", "")
    auth_uri = creds.get("auth_uri", GOOGLE_AUTH_URI)
    token_uri = creds.get("token_uri", GOOGLE_TOKEN_URI)
    if not client_id or not client_secret:
        raise RuntimeError(f"OAuth2 client credentials missing in {credentials_path}")

    state = secrets.token_urlsafe(24)
    result_box: dict[str, str] = {}
    done_event = threading.Event()

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            err = (qs.get("error") or [""])[0]
            got_state = (qs.get("state") or [""])[0]
            code = (qs.get("code") or [""])[0]
            if err:
                result_box["error"] = err
                body_text = f"Authorization failed: {html.escape(err)}. You may close this tab."
            elif got_state != state:
                result_box["error"] = "state_mismatch"
                body_text = "Authorization failed (state mismatch). You may close this tab."
            elif not code:
                result_box["error"] = "missing_code"
                body_text = "Authorization failed (missing code). You may close this tab."
            else:
                result_box["code"] = code
                body_text = "Lyra Charm Google Workspace authorization complete! You may close this tab."

            payload = f"<html><body style='font-family:sans-serif;padding:2rem;'><h2>{body_text}</h2></body></html>".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            done_event.set()

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"

    query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(scopes),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    auth_url = f"{auth_uri}?{query}"

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    try:
        print(f"Opening browser for Google OAuth2 authorization ({', '.join(scopes)})...")
        print(f"If your browser does not open automatically, visit:\n{auth_url}")
        if open_browser:
            webbrowser.open(auth_url)

        if not done_event.wait(timeout=timeout_sec):
            raise TimeoutError(f"Timed out waiting {timeout_sec:.0f}s for OAuth2 callback.")
    finally:
        server.shutdown()
        server.server_close()

    if result_box.get("error"):
        raise RuntimeError(f"Google OAuth2 error: {result_box['error']}")

    code = result_box["code"]
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(
            token_uri,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        resp.raise_for_status()
        tok = resp.json()

    expires_in = int(tok.get("expires_in") or 3600)
    expiry = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat().replace("+00:00", "Z")
    record = {
        "token": str(tok.get("access_token") or ""),
        "refresh_token": str(tok.get("refresh_token") or ""),
        "token_uri": token_uri,
        "client_id": client_id,
        "client_secret": client_secret,
        "scopes": list(scopes),
        "expiry": expiry,
        "universe_domain": "googleapis.com",
    }
    _atomic_write_json_0600(output_path, record)
    print(f"Saved OAuth2 token cleanly to {output_path} (mode 0600).")
    return output_path


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lyra Charm standalone Google Workspace OAuth2 connector helper.")
    parser.add_argument("--auth-gmail", action="store_true", help="Authorize Gmail read-only token (~/.config/lyra-charm/token_gmail.json).")
    parser.add_argument("--auth-all", action="store_true", help="Authorize Calendar + Drive + Tasks + Gmail tokens.")
    parser.add_argument("--status", action="store_true", help="Print live connector status JSON.")
    args = parser.parse_args(argv)

    if args.status:
        client = get_default_workspace_client()
        print(json.dumps(client.get_workspace_status(), indent=2))
        return 0

    if args.auth_gmail:
        run_oauth_browser_flow([GMAIL_READONLY_SCOPE], DEFAULT_GMAIL_TOKEN_PATH)
        return 0

    if args.auth_all:
        run_oauth_browser_flow(
            [CALENDAR_SCOPE, DRIVE_READONLY_SCOPE],
            DEFAULT_CALENDAR_DRIVE_TOKEN_PATHS[0],
        )
        run_oauth_browser_flow([TASKS_SCOPE], DEFAULT_TASKS_TOKEN_PATHS[0])
        run_oauth_browser_flow([GMAIL_READONLY_SCOPE], DEFAULT_GMAIL_TOKEN_PATH)
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
