"""Unit tests for shared/protocol.json codec and shared/theme.json loader."""

from __future__ import annotations

import pytest

from lyra_desktop.protocol import (
    DEFAULT_BAUD_RATE,
    PROTOCOL_SPEC,
    VALID_FONT_STYLES,
    VALID_MODES,
    DeviceStatus,
    ProtocolError,
    SettingsPayload,
    VisualCardPayload,
    build_get_status_cmd,
    build_reboot_cmd,
    build_set_mode_cmd,
    build_wifi_add_cmd,
    build_wifi_remove_cmd,
    decode_frame,
    encode_frame,
    validate_hex_color,
)
from lyra_desktop.theme import build_stylesheet, load_theme


def test_protocol_spec_loaded_from_shared_json() -> None:
    assert PROTOCOL_SPEC["schema_version"] == "1.0.0"
    assert DEFAULT_BAUD_RATE == 115200
    assert VALID_MODES == ("gemma", "gemini", "antigravity")
    assert VALID_FONT_STYLES == ("rounded", "geometric", "mono", "editorial")


def test_theme_matches_shared_cosmic_lyra_palette() -> None:
    theme = load_theme()
    assert theme.name == "Cosmic Lyra"
    assert theme.color("bg_deep") == "#090B14"
    assert theme.color("bg_card") == "#171C33"
    assert theme.color("border_subtle") == "#2A3256"
    assert theme.color("lyra_lavender") == "#C4B5FD"
    assert theme.mode_colors("gemma")[0] == "#10B981"
    assert theme.mode_colors("gemini") == ("#4285F4", "#A855F7")
    assert theme.mode_colors("antigravity") == ("#F59E0B", "#EC4899")
    qss = build_stylesheet(theme)
    assert "#090B14" in qss
    assert "#C4B5FD" in qss


def test_encode_and_decode_ndjson_roundtrip() -> None:
    frame = encode_frame(build_set_mode_cmd("antigravity"))
    assert frame.endswith(b"\n")
    decoded = decode_frame(frame)
    assert decoded == {"cmd": "set_mode", "mode": "antigravity"}


def test_device_status_roundtrip() -> None:
    sample = dict(PROTOCOL_SPEC["telemetry_status_fields"])
    status = DeviceStatus.from_dict(sample)
    assert status.device_name == "Lyra-Charm"
    assert status.battery_pct == 94
    assert status.voltage_mv == 4120
    assert status.active_mode == "gemini"
    assert status.to_dict()["colors"]["gemma"] == "#10B981"


def test_settings_and_card_payload_validation() -> None:
    settings = SettingsPayload(
        sleep_timeout_sec=180,
        card_timeout_sec=10,
        brightness_pct=75,
        font_style="mono",
        color_gemma="#11aa88",
        color_gemini="#4285f4",
        color_antigravity="#f59e0b",
    )
    cmd = settings.to_command()
    assert cmd["cmd"] == "set_settings"
    assert cmd["color_gemma"] == "#11AA88"

    card = VisualCardPayload("weather_moon", "Sky", "64°F", "Waxing Gibbous").to_command()
    assert card["cmd"] == "show_card"
    assert card["card_type"] == "weather_moon"

    assert build_get_status_cmd() == {"cmd": "get_status"}
    assert build_reboot_cmd("ota_done") == {"cmd": "reboot", "reason": "ota_done"}
    assert build_wifi_add_cmd("MyWiFi", "secret123")["ssid"] == "MyWiFi"
    assert build_wifi_remove_cmd("MyWiFi")["cmd"] == "wifi_remove"


def test_invalid_inputs_raise_protocol_error() -> None:
    with pytest.raises(ProtocolError):
        build_set_mode_cmd("unknown_mode")
    with pytest.raises(ProtocolError):
        validate_hex_color("not-a-color")
    with pytest.raises(ProtocolError):
        SettingsPayload(font_style="comic_sans").to_command()
    with pytest.raises(ProtocolError):
        build_wifi_add_cmd("   ", "pw")
    with pytest.raises(ProtocolError):
        decode_frame("{broken json")
    with pytest.raises(ProtocolError):
        encode_frame({"no_cmd": True})
