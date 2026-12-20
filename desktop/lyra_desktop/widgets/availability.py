"""Shared live model & voice availability definitions and formatting helpers."""

from __future__ import annotations

from typing import Any

DEFAULT_HOME_CITY = ""
DEFAULT_MONTHLY_SPEND_CAP_USD = 20.0

# (tier_key, display_label, accent_hex, secondary_hex)
AVAILABILITY_TIERS: tuple[tuple[str, str, str, str], ...] = (
    ("gemini", "Gemini 4 Helium", "#4285F4", "#A855F7"),
    ("gemma", "Local Gemma 4 (12b)", "#10B981", "#2DD4BF"),
    ("antigravity", "Antigravity", "#F59E0B", "#EC4899"),
    ("tts_ursa", "Ursa Voice (Gem 3)", "#A855F7", "#C4B5FD"),
    ("tts_aoede", "Aoede Voice (Gem 2.5)", "#38BDF8", "#93C5FD"),
    ("tts_local", "Local Neural Voice", "#2DD4BF", "#86EFAC"),
)

TIER_LOOKUP: dict[str, tuple[str, str, str]] = {
    key: (label, accent, secondary) for key, label, accent, secondary in AVAILABILITY_TIERS
}


def unavailable_reason_text(status: str, cooldown_sec: int = 0) -> str:
    """Return a concise human-readable reason for an unavailable backend/voice tier."""
    normalized = (status or "").strip().lower()
    if normalized == "cooldown":
        if cooldown_sec >= 60:
            mins = max(1, (int(cooldown_sec) + 59) // 60)
            return f"Rate Limited ({mins}m)"
        if cooldown_sec > 0:
            return f"Rate Limited ({int(cooldown_sec)}s)"
        return "Rate Limited"
    if normalized == "cap_reached":
        return "Spend Cap Hit"
    if normalized == "offline":
        return "Offline"
    if normalized == "unconfigured":
        return "Unconfigured"
    return "Offline"


def format_unavailable_label(status: str, cooldown_sec: int = 0) -> str:
    """Return the explicit 'Unavailable • <Reason>' string shown on grayed-out badges."""
    reason = unavailable_reason_text(status, cooldown_sec=cooldown_sec)
    return f"Unavailable • {reason}"


def derive_availability_from_backends(info: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Normalize `GET /backends` -> `availability`, synthesizing fallback entries defensively."""
    raw_avail = info.get("availability")
    ollama = info.get("ollama") or {}
    gemini = info.get("gemini") or {}
    ag = info.get("antigravity") or {}

    gemini_ok = bool(gemini.get("configured", False))
    gemma_ok = bool(ollama.get("online", False))
    ag_ok = True  # Antigravity always falls back to local SQLite harness if LS/agy unavailable

    defaults: dict[str, dict[str, Any]] = {
        "gemini": {
            "available": gemini_ok,
            "status": "ready" if gemini_ok else "unconfigured",
            "label": "Gemini 4 Helium",
            "cooldown_sec": 0,
            "detail": str(gemini.get("detail", "")),
        },
        "gemma": {
            "available": gemma_ok,
            "status": "ready" if gemma_ok else "offline",
            "label": "Local Gemma 4 (12b)",
            "cooldown_sec": 0,
            "detail": str(ollama.get("detail", "")),
        },
        "antigravity": {
            "available": ag_ok,
            "status": "ready",
            "label": "Antigravity",
            "cooldown_sec": 0,
            "detail": str(ag.get("detail", "")),
        },
        "tts_ursa": {
            "available": gemini_ok,
            "status": "ready" if gemini_ok else "unconfigured",
            "label": "Ursa Voice (Gem 3)",
            "cooldown_sec": 0,
            "detail": "Gemini 3 Ursa TTS" if gemini_ok else "Requires Gemini API key",
        },
        "tts_aoede": {
            "available": gemini_ok,
            "status": "ready" if gemini_ok else "unconfigured",
            "label": "Aoede Voice (Gem 2.5)",
            "cooldown_sec": 0,
            "detail": "Gemini 2.5 Aoede TTS" if gemini_ok else "Requires Gemini API key",
        },
        "tts_local": {
            "available": True,
            "status": "ready",
            "label": "Local Neural Voice",
            "cooldown_sec": 0,
            "detail": "Local edge-tts neural fallback",
        },
    }

    if not isinstance(raw_avail, dict):
        return defaults

    merged: dict[str, dict[str, Any]] = {}
    for tier_key, default_entry in defaults.items():
        incoming = raw_avail.get(tier_key)
        if isinstance(incoming, dict):
            entry = dict(default_entry)
            entry.update(incoming)
            entry["available"] = bool(entry.get("available", False))
            entry["status"] = str(entry.get("status") or ("ready" if entry["available"] else "offline"))
            entry["cooldown_sec"] = int(entry.get("cooldown_sec") or 0)
            entry["detail"] = str(entry.get("detail") or "")
            merged[tier_key] = entry
        else:
            merged[tier_key] = default_entry
    return merged


def format_timer_remaining(seconds: int | float) -> str:
    """Format remaining seconds cleanly as MM:SS or H:MM:SS."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"
