"""Unit and mock tests for MockLyraDeviceTransport and UsbSerialTransport."""

from __future__ import annotations

import json

import pytest
import serial

from lyra_desktop.protocol import MAX_WIFI_NETWORKS, SettingsPayload, VisualCardPayload
from lyra_desktop.transport import (
    MockLyraDeviceTransport,
    TransportError,
    UsbSerialTransport,
    auto_detect_default_port,
)


def test_mock_transport_full_lifecycle() -> None:
    mock = MockLyraDeviceTransport()
    with pytest.raises(TransportError):
        mock.get_status()

    mock.connect()
    assert mock.is_connected is True
    assert mock.is_mock is True

    status = mock.get_status()
    assert status.battery_pct == 94
    assert status.voltage_mv == 4120
    assert status.active_mode == "gemini"
    assert status.sleeping is False

    # Mode switching
    mock.set_mode("gemma")
    assert mock.get_status().active_mode == "gemma"
    mock.set_mode("antigravity")
    assert mock.get_status().active_mode == "antigravity"

    # Visual cards
    mock.show_card(VisualCardPayload("inches", "Ruler", "12 in", "30.48 cm"))
    assert mock.active_card is not None
    assert mock.active_card["headline"] == "12 in"
    mock.dismiss_card()
    assert mock.active_card is None

    # Sleep, wake & auto-sleep tick
    mock.sleep()
    assert mock.get_status().sleeping is True
    mock.wake()
    assert mock.get_status().sleeping is False
    mock.simulate_tick(elapsed_sec=160)
    assert mock.get_status().sleeping is True

    # Reboot wakes & increments counter
    reboot_resp = mock.reboot("diagnostics_test")
    assert reboot_resp["rebooting"] is True
    assert mock.reboot_count == 1
    assert mock.last_reboot_reason == "diagnostics_test"
    assert mock.get_status().sleeping is False

    mock.disconnect()
    assert mock.is_connected is False


def test_mock_transport_wifi_crud_and_settings_push() -> None:
    mock = MockLyraDeviceTransport()
    mock.connect()

    initial_nets = mock.wifi_list()
    assert len(initial_nets) == 2

    mock.wifi_add("Studio-WiFi", "supersecret")
    nets = mock.wifi_list()
    assert any(n.ssid == "Studio-WiFi" and n.connected for n in nets)

    mock.wifi_remove("Studio-WiFi")
    nets_after = mock.wifi_list()
    assert not any(n.ssid == "Studio-WiFi" for n in nets_after)

    # Fill up to MAX_WIFI_NETWORKS and verify overflow raises TransportError
    current_count = len(nets_after)
    for idx in range(MAX_WIFI_NETWORKS - current_count):
        mock.wifi_add(f"Extra-Net-{idx}", "pass1234")
    with pytest.raises(TransportError):
        mock.wifi_add("Overflow-Net", "pass1234")

    # Quick settings push
    payload = SettingsPayload(
        sleep_timeout_sec=180,
        card_timeout_sec=12,
        brightness_pct=65,
        font_style="geometric",
        color_gemma="#00CC88",
        color_gemini="#3366FF",
        color_antigravity="#FF8800",
    )
    mock.set_settings(payload)
    st = mock.get_status()
    assert st.sleep_timeout_sec == 180
    assert st.card_timeout_sec == 12
    assert st.brightness_pct == 65
    assert st.font_style == "geometric"
    assert st.colors["gemma"] == "#00CC88"


class _FakeSerialPort:
    def __init__(self, *args, **kwargs) -> None:
        self.is_open = True
        self.written: list[bytes] = []
        self.reply_queue: list[bytes] = []

    def reset_input_buffer(self) -> None:
        pass

    def reset_output_buffer(self) -> None:
        pass

    def write(self, data: bytes) -> int:
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        pass

    def readline(self) -> bytes:
        return self.reply_queue.pop(0) if self.reply_queue else b""

    def close(self) -> None:
        self.is_open = False


def test_usb_serial_transport_ndjson_framing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_port = _FakeSerialPort()
    fake_port.reply_queue.append(
        (json.dumps({"type": "status", "device_name": "Lyra-Charm", "battery_pct": 88, "voltage_mv": 4070}) + "\n").encode("utf-8")
    )
    monkeypatch.setattr("lyra_desktop.transport.serial.Serial", lambda **kwargs: fake_port)

    usb = UsbSerialTransport("/dev/ttyACM0")
    usb.connect()
    assert usb.is_connected is True
    status = usb.get_status()
    assert status.battery_pct == 88
    assert fake_port.written[0] == b'{"cmd":"get_status"}\n'

    # Empty timeout reply raises TransportError
    with pytest.raises(TransportError):
        usb.wake()

    usb.disconnect()
    assert usb.is_connected is False


def test_usb_serial_skips_esp_idf_diagnostic_lines_and_stray_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_port = _FakeSerialPort()
    fake_port.reply_queue.extend(
        [
            b"\r\n",
            b"I (412) wifi:mode : sta (aa:bb:cc:dd:ee:ff)\n",
            b"E (450) esp_netif_lwip: random diagnostic line\n",
            b'{"debug":"not_a_protocol_response"}\n',
            b'W (501) LYRA: stray prefix {"type":"status","device_name":"Lyra-Charm","battery_pct":77,"voltage_mv":3980}\n',
        ]
    )
    monkeypatch.setattr("lyra_desktop.transport.serial.Serial", lambda **kwargs: fake_port)

    usb = UsbSerialTransport("/dev/ttyACM0", timeout_sec=1.0)
    usb.connect()
    status = usb.get_status()
    assert status.battery_pct == 77
    assert status.voltage_mv == 3980

    # Protocol error frame still raises TransportError cleanly
    fake_port.reply_queue.extend(
        [
            b"D (600) lyra: noise before error\n",
            b'{"type":"error","ok":false,"error":"unknown_cmd"}\n',
        ]
    )
    with pytest.raises(TransportError, match="unknown_cmd"):
        usb.send_command({"cmd": "get_status"})

    # Diagnostic-only stream with no valid protocol JSON times out cleanly
    fake_port.reply_queue.extend(
        [
            b"I (700) boot: still booting...\n",
            b"   \n",
        ]
    )
    with pytest.raises(TransportError, match="Timed out waiting for JSON reply"):
        usb.wake()

    usb.disconnect()


def test_auto_detect_default_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "lyra_desktop.transport.scan_usb_ports",
        lambda port_glob="/dev/ttyACM*": ["/dev/ttyACM0", "/dev/ttyACM1"],
    )
    monkeypatch.setattr(
        "lyra_desktop.transport.os.access",
        lambda path, mode: path == "/dev/ttyACM1",
    )
    assert auto_detect_default_port() == "/dev/ttyACM1"

    monkeypatch.setattr("lyra_desktop.transport.os.access", lambda path, mode: False)
    assert auto_detect_default_port() is None


def test_usb_serial_skips_unsolicited_status_and_mismatched_acks(monkeypatch: pytest.MonkeyPatch) -> None:
    real_serial_cls = serial.Serial
    fake_port = _FakeSerialPort()
    monkeypatch.setattr("lyra_desktop.transport.serial.Serial", lambda **kwargs: fake_port)

    usb = UsbSerialTransport("/dev/ttyACM0", timeout_sec=1.0)
    usb.connect()

    # 1. set_mode receives unsolicited charging status broadcast + stale ack before matching ack
    fake_port.reply_queue.extend(
        [
            b'{"type":"status","battery_pct":45,"charging":true,"voltage_mv":4190}\n',
            b'{"type":"ack","cmd":"wake","ok":true,"sleeping":false}\n',
            b'{"type":"ack","cmd":"set_mode","ok":true,"active_mode":"gemma"}\n',
        ]
    )
    resp = usb.set_mode("gemma")
    assert resp["type"] == "ack"
    assert resp["cmd"] == "set_mode"
    assert resp["active_mode"] == "gemma"

    # 2. sleep emits onStateChanged status telemetry right before sleep ack
    fake_port.reply_queue.extend(
        [
            b'{"type":"status","sleeping":true,"battery_pct":45}\n',
            b'{"type":"ack","cmd":"sleep","ok":true,"sleeping":true}\n',
        ]
    )
    sleep_resp = usb.sleep()
    assert sleep_resp["type"] == "ack"
    assert sleep_resp["cmd"] == "sleep"
    assert sleep_resp["sleeping"] is True

    # 3. wifi_list skips unsolicited status broadcast and returns wifi_list frame
    fake_port.reply_queue.extend(
        [
            b'{"type":"status","battery_pct":46,"charging":true}\n',
            b'{"type":"wifi_list","networks":[{"ssid":"Home-WiFi","has_password":true}]}\n',
        ]
    )
    nets = usb.wifi_list()
    assert [n.ssid for n in nets] == ["Home-WiFi"]

    # 4. get_status skips stray ack and returns status frame
    fake_port.reply_queue.extend(
        [
            b'{"type":"ack","cmd":"show_card","ok":true}\n',
            b'{"type":"status","device_name":"Lyra-Charm","battery_pct":47,"charging":true}\n',
        ]
    )
    st = usb.get_status()
    assert st.battery_pct == 47
    assert st.charging is True

    # 5. Real serial.Serial subclass flushes stale RX buffer before writing
    events: list[str] = []

    class _RealSerialSubclass(real_serial_cls):
        def __init__(self) -> None:
            self._open = True
            self._timeout = 1.0

        def _reconfigure_port(self, force_update: bool = False) -> None:
            pass

        @property
        def is_open(self) -> bool:
            return self._open

        def reset_input_buffer(self) -> None:
            events.append("reset_input_buffer")

        def reset_output_buffer(self) -> None:
            pass

        def write(self, data: bytes) -> int:
            events.append("write")
            return len(data)

        def flush(self) -> None:
            events.append("flush")

        def readline(self, size: int = -1) -> bytes:
            events.append("readline")
            return b'{"type":"status","device_name":"Lyra-Charm","battery_pct":50}\n'

        def close(self) -> None:
            self._open = False

    real_sub = _RealSerialSubclass()
    monkeypatch.setattr("lyra_desktop.transport.serial.Serial", lambda **kwargs: real_sub)
    usb2 = UsbSerialTransport("/dev/ttyACM0", timeout_sec=1.0)
    usb2.connect()
    events.clear()
    st2 = usb2.get_status()
    assert st2.battery_pct == 50
    assert events == ["reset_input_buffer", "write", "flush", "readline"]
    usb2.disconnect()

    usb.disconnect()
