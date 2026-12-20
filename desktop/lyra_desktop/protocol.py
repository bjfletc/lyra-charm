"""Lyra Charm USB-C / BLE JSON protocol codec driven by shared/protocol.json."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .paths import PROTOCOL_PATH

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
VALID_CARD_TYPES = ("inches", "weather_moon", "constellation", "text")


class ProtocolError(ValueError):
    """Raised when a Lyra protocol command or response is invalid."""


def load_protocol_spec(path: Path | None = None) -> dict[str, Any]:
    spec_path = path or PROTOCOL_PATH
    with spec_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


PROTOCOL_SPEC = load_protocol_spec()
VALID_MODES: tuple[str, ...] = tuple(PROTOCOL_SPEC["modes"])
VALID_FONT_STYLES: tuple[str, ...] = tuple(PROTOCOL_SPEC["font_styles"])
DEFAULT_BAUD_RATE: int = int(PROTOCOL_SPEC["usb_serial"]["baud_rate"])
DEFAULT_PORT_GLOB: str = str(PROTOCOL_SPEC["usb_serial"]["port_glob_linux"])
MAX_WIFI_NETWORKS: int = int(PROTOCOL_SPEC["defaults"]["max_wifi_networks"])


def validate_hex_color(value: str) -> str:
    cleaned = value.strip().upper()
    if not HEX_COLOR_RE.match(cleaned):
        raise ProtocolError(f"Invalid hex color '{value}'; expected #RRGGBB.")
    return cleaned


@dataclass
class DeviceStatus:
    device_name: str = "Lyra-Charm"
    firmware_version: str = "0.1.0-lyra"
    battery_pct: int = 94
    charging: bool = False
    voltage_mv: int = 4120
    active_mode: str = "gemini"
    sleeping: bool = False
    idle_sec: int = 0
    sleep_timeout_sec: int = 150
    card_timeout_sec: int = 8
    brightness_pct: int = 85
    font_style: str = "rounded"
    mic_ready: bool = True
    speaker_ready: bool = True
    wifi_connected: bool = True
    active_ssid: str = "Home-5G"
    rssi: int = -54
    saved_wifi_count: int = 2
    colors: dict[str, str] = field(
        default_factory=lambda: {
            "gemma": "#10B981",
            "gemini": "#4285F4",
            "antigravity": "#F59E0B",
        }
    )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DeviceStatus":
        if data.get("type") not in (None, "status"):
            raise ProtocolError(f"Expected status payload, got type={data.get('type')!r}")
        raw_colors = data.get("colors") or {}
        colors = {
            "gemma": str(raw_colors.get("gemma", "#10B981")),
            "gemini": str(raw_colors.get("gemini", "#4285F4")),
            "antigravity": str(raw_colors.get("antigravity", "#F59E0B")),
        }
        return cls(
            device_name=str(data.get("device_name", "Lyra-Charm")),
            firmware_version=str(data.get("firmware_version", "0.1.0-lyra")),
            battery_pct=int(data.get("battery_pct", 0)),
            charging=bool(data.get("charging", False)),
            voltage_mv=int(data.get("voltage_mv", 0)),
            active_mode=str(data.get("active_mode", "gemini")),
            sleeping=bool(data.get("sleeping", False)),
            idle_sec=int(data.get("idle_sec", 0)),
            sleep_timeout_sec=int(data.get("sleep_timeout_sec", 150)),
            card_timeout_sec=int(data.get("card_timeout_sec", 8)),
            brightness_pct=int(data.get("brightness_pct", 85)),
            font_style=str(data.get("font_style", "rounded")),
            mic_ready=bool(data.get("mic_ready", True)),
            speaker_ready=bool(data.get("speaker_ready", True)),
            wifi_connected=bool(data.get("wifi_connected", False)),
            active_ssid=str(data.get("active_ssid", "")),
            rssi=int(data.get("rssi", 0)),
            saved_wifi_count=int(data.get("saved_wifi_count", 0)),
            colors=colors,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "status",
            "device_name": self.device_name,
            "firmware_version": self.firmware_version,
            "battery_pct": self.battery_pct,
            "charging": self.charging,
            "voltage_mv": self.voltage_mv,
            "active_mode": self.active_mode,
            "sleeping": self.sleeping,
            "idle_sec": self.idle_sec,
            "sleep_timeout_sec": self.sleep_timeout_sec,
            "card_timeout_sec": self.card_timeout_sec,
            "brightness_pct": self.brightness_pct,
            "font_style": self.font_style,
            "mic_ready": self.mic_ready,
            "speaker_ready": self.speaker_ready,
            "wifi_connected": self.wifi_connected,
            "active_ssid": self.active_ssid,
            "rssi": self.rssi,
            "saved_wifi_count": self.saved_wifi_count,
            "colors": dict(self.colors),
        }


@dataclass(frozen=True)
class WifiNetworkInfo:
    ssid: str
    connected: bool = False
    rssi: int | None = None

    @classmethod
    def from_item(cls, item: Any, active_ssid: str = "") -> "WifiNetworkInfo":
        if isinstance(item, str):
            return cls(ssid=item, connected=(item == active_ssid))
        if isinstance(item, dict):
            ssid = str(item.get("ssid", ""))
            connected = bool(item.get("connected", ssid == active_ssid and bool(ssid)))
            rssi_val = item.get("rssi")
            return cls(ssid=ssid, connected=connected, rssi=int(rssi_val) if rssi_val is not None else None)
        raise ProtocolError(f"Unsupported Wi-Fi entry: {item!r}")


@dataclass(frozen=True)
class SettingsPayload:
    sleep_timeout_sec: int = 150
    card_timeout_sec: int = 8
    brightness_pct: int = 85
    font_style: str = "rounded"
    color_gemma: str = "#10B981"
    color_gemini: str = "#4285F4"
    color_antigravity: str = "#F59E0B"

    def to_command(self) -> dict[str, Any]:
        if not (30 <= self.sleep_timeout_sec <= 900):
            raise ProtocolError("sleep_timeout_sec must be between 30 and 900 seconds.")
        if not (2 <= self.card_timeout_sec <= 60):
            raise ProtocolError("card_timeout_sec must be between 2 and 60 seconds.")
        if not (5 <= self.brightness_pct <= 100):
            raise ProtocolError("brightness_pct must be between 5 and 100.")
        if self.font_style not in VALID_FONT_STYLES:
            raise ProtocolError(f"Unsupported font_style '{self.font_style}'. Must be one of {VALID_FONT_STYLES}.")
        return {
            "cmd": "set_settings",
            "sleep_timeout_sec": int(self.sleep_timeout_sec),
            "card_timeout_sec": int(self.card_timeout_sec),
            "brightness_pct": int(self.brightness_pct),
            "font_style": self.font_style,
            "color_gemma": validate_hex_color(self.color_gemma),
            "color_gemini": validate_hex_color(self.color_gemini),
            "color_antigravity": validate_hex_color(self.color_antigravity),
        }


@dataclass(frozen=True)
class VisualCardPayload:
    card_type: str
    title: str
    headline: str
    subtitle: str = ""

    def to_command(self) -> dict[str, Any]:
        if self.card_type not in VALID_CARD_TYPES:
            raise ProtocolError(f"Unsupported card_type '{self.card_type}'. Must be one of {VALID_CARD_TYPES}.")
        return {
            "cmd": "show_card",
            "card_type": self.card_type,
            "title": self.title,
            "headline": self.headline,
            "subtitle": self.subtitle,
        }


def build_get_status_cmd() -> dict[str, Any]:
    return {"cmd": "get_status"}


def build_set_mode_cmd(mode: str) -> dict[str, Any]:
    normalized = mode.strip().lower()
    if normalized not in VALID_MODES:
        raise ProtocolError(f"Unsupported mode '{mode}'. Expected one of {VALID_MODES}.")
    return {"cmd": "set_mode", "mode": normalized}


def build_dismiss_card_cmd() -> dict[str, Any]:
    return {"cmd": "dismiss_card"}


def build_wifi_list_cmd() -> dict[str, Any]:
    return {"cmd": "wifi_list"}


def build_wifi_add_cmd(ssid: str, password: str) -> dict[str, Any]:
    cleaned_ssid = ssid.strip()
    if not cleaned_ssid:
        raise ProtocolError("SSID must not be empty.")
    if len(cleaned_ssid) > 32:
        raise ProtocolError("SSID cannot exceed 32 characters.")
    if len(password) > 64:
        raise ProtocolError("Wi-Fi password cannot exceed 64 characters.")
    return {"cmd": "wifi_add", "ssid": cleaned_ssid, "password": password}


def build_wifi_remove_cmd(ssid: str) -> dict[str, Any]:
    cleaned_ssid = ssid.strip()
    if not cleaned_ssid:
        raise ProtocolError("SSID must not be empty.")
    return {"cmd": "wifi_remove", "ssid": cleaned_ssid}


def build_wake_cmd() -> dict[str, Any]:
    return {"cmd": "wake"}


def build_sleep_cmd() -> dict[str, Any]:
    return {"cmd": "sleep"}


def build_reboot_cmd(reason: str = "user_requested") -> dict[str, Any]:
    return {"cmd": "reboot", "reason": reason.strip() or "user_requested"}


def build_shutdown_cmd(reason: str = "user_requested") -> dict[str, Any]:
    return {"cmd": "shutdown", "reason": reason.strip() or "user_requested"}


def encode_frame(payload: dict[str, Any]) -> bytes:
    """Encode a command dictionary into newline-delimited UTF-8 JSON bytes."""
    if not isinstance(payload, dict) or "cmd" not in payload:
        raise ProtocolError("Command payload must be a dict containing a 'cmd' key.")
    serialized = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return (serialized + "\n").encode("utf-8")


def decode_frame(raw: bytes | str) -> dict[str, Any]:
    """Decode a newline-delimited JSON response frame."""
    text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    stripped = text.strip()
    if not stripped:
        raise ProtocolError("Empty JSON frame received.")
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise ProtocolError(f"Malformed JSON frame: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ProtocolError("Decoded protocol frame must be a JSON object.")
    return parsed
