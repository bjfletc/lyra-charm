"""Unit tests for hardware shutdown protocol command and transport handling."""

from __future__ import annotations

import pytest

from lyra_desktop.protocol import (
    VisualCardPayload,
    build_shutdown_cmd,
    decode_frame,
    encode_frame,
)
from lyra_desktop.transport import (
    MockLyraDeviceTransport,
    TransportError,
    UsbSerialTransport,
)


def test_build_shutdown_cmd_and_ndjson_roundtrip() -> None:
    assert build_shutdown_cmd() == {"cmd": "shutdown", "reason": "user_requested"}
    assert build_shutdown_cmd("  overnight_battery_save  ") == {
        "cmd": "shutdown",
        "reason": "overnight_battery_save",
    }
    assert build_shutdown_cmd("   ") == {"cmd": "shutdown", "reason": "user_requested"}

    frame = encode_frame(build_shutdown_cmd("user_requested"))
    assert frame == b'{"cmd":"shutdown","reason":"user_requested"}\n'
    assert decode_frame(frame) == {"cmd": "shutdown", "reason": "user_requested"}


def test_mock_transport_shutdown_tracking() -> None:
    mock = MockLyraDeviceTransport()
    with pytest.raises(TransportError):
        mock.shutdown()

    mock.connect()
    mock.show_card(VisualCardPayload("text", "Hello", "Lyra", "Active"))
    assert mock.active_card is not None

    resp = mock.shutdown("overnight")
    assert resp["type"] == "ack"
    assert resp["cmd"] == "shutdown"
    assert resp["ok"] is True
    assert resp["shutting_down"] is True
    assert resp["reason"] == "overnight"
    assert resp["shutdown_count"] == 1
    assert mock.shutdown_count == 1
    assert mock.last_shutdown_reason == "overnight"
    assert mock.active_card is None
    assert mock.get_status().sleeping is True

    mock.disconnect()


class _FakeSerialPort:
    def __init__(self) -> None:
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


def test_usb_serial_transport_shutdown_framing_and_ack(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_port = _FakeSerialPort()
    fake_port.reply_queue.extend(
        [
            b'{"type":"status","device_name":"Lyra-Charm","battery_pct":90}\n',
            b'{"type":"ack","cmd":"shutdown","ok":true,"reason":"user_requested"}\n',
        ]
    )
    monkeypatch.setattr("lyra_desktop.transport.serial.Serial", lambda **kwargs: fake_port)

    usb = UsbSerialTransport("/dev/ttyACM0", timeout_sec=1.0)
    usb.connect()
    resp = usb.shutdown("user_requested")
    assert fake_port.written[0] == b'{"cmd":"shutdown","reason":"user_requested"}\n'
    assert resp == {"type": "ack", "cmd": "shutdown", "ok": True, "reason": "user_requested"}
    usb.disconnect()
