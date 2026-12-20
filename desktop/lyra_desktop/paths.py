"""Canonical filesystem path helpers for Lyra Charm Manager."""

from __future__ import annotations

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
DESKTOP_DIR = PACKAGE_DIR.parent
REPO_ROOT = DESKTOP_DIR.parent
SHARED_DIR = REPO_ROOT / "shared"
ASSETS_DIR = SHARED_DIR / "assets"
PROTOCOL_PATH = SHARED_DIR / "protocol.json"
THEME_PATH = SHARED_DIR / "theme.json"
FIRMWARE_DIR = REPO_ROOT / "firmware"
LOGS_DIR = DESKTOP_DIR / "logs"
DATA_DIR = DESKTOP_DIR / "data"
DEFAULT_LOG_FILE = LOGS_DIR / "lyra_desktop.log"
DEFAULT_QUEUE_DB = DATA_DIR / "antigravity_queue.db"

APP_ICON_PATH = ASSETS_DIR / "lyra_app_icon.png"
AVATAR_PATHS = {
    "gemma": ASSETS_DIR / "lyra_avatar_gemma.png",
    "gemini": ASSETS_DIR / "lyra_avatar_gemini.png",
    "antigravity": ASSETS_DIR / "lyra_avatar_antigravity.png",
}


def ensure_runtime_dirs() -> None:
    """Create local logs and data directories if missing."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
