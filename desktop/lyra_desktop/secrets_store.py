"""Local configuration & API key store for Lyra Charm Manager (0600 permissions)."""

from __future__ import annotations

import json
import os
import secrets
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "lyra-charm" / "config.json"

DEFAULT_OLLAMA_MODEL = "gemma4:12b"
DEFAULT_GEMINI_MODEL = "gemini-4-helium"
DEFAULT_HOME_CITY = ""
DEFAULT_MONTHLY_SPEND_CAP_USD = 20.0

GEMINI_MODEL_OPTIONS: tuple[tuple[str, str], ...] = (
    ("gemini-4-helium", "Gemini 4 Helium"),
    ("gemini-2.5-flash", "Gemini 2.5 Flash"),
    ("gemini-2.5-pro", "Gemini 2.5 Pro"),
)

DEFAULT_CONFIG: dict[str, Any] = {
    "gemini_api_key": "",
    "ollama_model": DEFAULT_OLLAMA_MODEL,
    "gemini_model": DEFAULT_GEMINI_MODEL,
    "home_city": DEFAULT_HOME_CITY,
    "monthly_spend_cap_usd": DEFAULT_MONTHLY_SPEND_CAP_USD,
    "bridge_auth_token": "",
    "tailscale_bridge_url": "",
}


def _parse_spend_cap(value: Any, default: float = DEFAULT_MONTHLY_SPEND_CAP_USD) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if parsed < 0.0:
        return 0.0
    return round(parsed, 2)


class LocalConfigStore:
    """Stores Lyra model preferences, home city, spend cap, and optional Gemini API key in 0600 JSON."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_CONFIG_PATH

    def load(self) -> dict[str, Any]:
        """Load config merged over defaults without raising on missing or corrupt files."""
        merged: dict[str, Any] = dict(DEFAULT_CONFIG)
        if not self.path.exists():
            return merged
        try:
            raw = self.path.read_text(encoding="utf-8")
            parsed = json.loads(raw)
        except (OSError, json.JSONDecodeError):
            return merged

        if not isinstance(parsed, dict):
            return merged

        for key, value in parsed.items():
            if not isinstance(key, str) or value is None:
                continue
            if key == "monthly_spend_cap_usd":
                merged[key] = _parse_spend_cap(value)
                continue
            str_val = str(value).strip()
            if key in ("ollama_model", "gemini_model") and not str_val:
                continue
            merged[key] = str_val
        return merged

    def save(
        self,
        gemini_api_key: str | None = None,
        ollama_model: str | None = None,
        gemini_model: str | None = None,
        home_city: str | None = None,
        monthly_spend_cap_usd: float | None = None,
        bridge_auth_token: str | None = None,
        tailscale_bridge_url: str | None = None,
    ) -> dict[str, Any]:
        """Persist updated config values atomically and enforce 0o600 permissions."""
        data = self.load()
        if gemini_api_key is not None:
            data["gemini_api_key"] = gemini_api_key.strip()
        if ollama_model is not None:
            cleaned_ollama = ollama_model.strip()
            data["ollama_model"] = cleaned_ollama or DEFAULT_OLLAMA_MODEL
        if gemini_model is not None:
            cleaned_gemini = gemini_model.strip()
            data["gemini_model"] = cleaned_gemini or DEFAULT_GEMINI_MODEL
        if home_city is not None:
            data["home_city"] = home_city.strip()
        if monthly_spend_cap_usd is not None:
            data["monthly_spend_cap_usd"] = _parse_spend_cap(monthly_spend_cap_usd)
        if bridge_auth_token is not None:
            data["bridge_auth_token"] = bridge_auth_token.strip()
        if tailscale_bridge_url is not None:
            data["tailscale_bridge_url"] = tailscale_bridge_url.strip().rstrip("/")

        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, indent=2, sort_keys=True) + "\n"

        fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(self.path.parent))
        tmp_path = Path(tmp_name)
        try:
            os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_path, self.path)
            os.chmod(self.path, 0o600)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        return data

    def get_gemini_api_key(self) -> str:
        """Return Gemini API key from env (GEMINI_API_KEY / GOOGLE_API_KEY) or config file."""
        env_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        if env_key:
            return env_key
        return str(self.load().get("gemini_api_key", "")).strip()

    def get_home_city(self) -> str:
        """Return configured home city (empty string when unset)."""
        return str(self.load().get("home_city", DEFAULT_HOME_CITY)).strip()

    def get_monthly_spend_cap_usd(self) -> float:
        """Return configured monthly Gemini API spend cap in USD (defaults to 20.0)."""
        return _parse_spend_cap(self.load().get("monthly_spend_cap_usd", DEFAULT_MONTHLY_SPEND_CAP_USD))

    def get_bridge_auth_token(self) -> str:
        """Return shared bridge auth token from LYRA_BRIDGE_TOKEN env or 0600 config."""
        env_tok = (os.environ.get("LYRA_BRIDGE_TOKEN") or "").strip()
        if env_tok:
            return env_tok
        return str(self.load().get("bridge_auth_token", "")).strip()

    def ensure_bridge_auth_token(self) -> str:
        """Return existing bridge auth token or generate & persist a fresh 256-bit secret."""
        existing = self.get_bridge_auth_token()
        if existing:
            return existing
        token = secrets.token_hex(32)
        self.save(bridge_auth_token=token)
        return token

    def get_tailscale_bridge_url(self) -> str:
        """Return configured Tailscale Funnel HTTPS base URL (without trailing slash)."""
        env_url = (os.environ.get("LYRA_TAILSCALE_BRIDGE_URL") or "").strip().rstrip("/")
        if env_url:
            return env_url
        return str(self.load().get("tailscale_bridge_url", "")).strip().rstrip("/")
