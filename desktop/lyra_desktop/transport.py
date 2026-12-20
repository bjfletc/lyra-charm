"""USB-C serial and stateful Mock Lyra Charm transports."""

from __future__ import annotations

import glob
import logging
import os
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import serial
import serial.tools.list_ports

from .logging_setup import log_event
from .protocol import (
    DEFAULT_BAUD_RATE,
    DEFAULT_PORT_GLOB,
    MAX_WIFI_NETWORKS,
    VALID_FONT_STYLES,
    VALID_MODES,
    DeviceStatus,
    ProtocolError,
    SettingsPayload,
    VisualCardPayload,
    WifiNetworkInfo,
    build_dismiss_card_cmd,
    build_get_status_cmd,
    build_reboot_cmd,
    build_set_mode_cmd,
    build_shutdown_cmd,
    build_sleep_cmd,
    build_wake_cmd,
    build_wifi_add_cmd,
    build_wifi_list_cmd,
    build_wifi_remove_cmd,
    decode_frame,
    encode_frame,
    validate_hex_color,
)


class TransportError(RuntimeError):
    """Raised on USB serial or device communication errors."""


VALID_RESPONSE_TYPES: frozenset[str] = frozenset({"status", "ack", "wifi_list", "error"})
_REAL_SERIAL_CLS = serial.Serial


def scan_usb_ports(port_glob: str = DEFAULT_PORT_GLOB) -> list[str]:
    """Return sorted candidate USB-C serial device paths matching Linux /dev/ttyACM*."""
    found = set(glob.glob(port_glob))
    try:
        for port_info in serial.tools.list_ports.comports():
            if port_info.device and (
                port_info.device.startswith("/dev/ttyACM")
                or port_info.device.startswith("/dev/ttyUSB")
            ):
                found.add(port_info.device)
    except Exception:
        pass
    return sorted(found)


def auto_detect_default_port(port_glob: str = DEFAULT_PORT_GLOB) -> str | None:
    """Return the first accessible USB-C serial port matching port_glob, or None."""
    for port in scan_usb_ports(port_glob=port_glob):
        if os.access(port, os.R_OK | os.W_OK):
            return port
    return None


class LyraTransport(ABC):
    """Abstract transport interface shared by real USB-C serial and Mock Lyra Charm."""

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        ...

    @property
    @abstractmethod
    def port_label(self) -> str:
        ...

    @property
    def is_mock(self) -> bool:
        return False

    @abstractmethod
    def connect(self) -> None:
        ...

    @abstractmethod
    def disconnect(self) -> None:
        ...

    @abstractmethod
    def send_command(self, payload: dict[str, Any]) -> dict[str, Any]:
        ...

    def get_status(self) -> DeviceStatus:
        resp = self.send_command(build_get_status_cmd())
        return DeviceStatus.from_dict(resp)

    def set_mode(self, mode: str) -> dict[str, Any]:
        return self.send_command(build_set_mode_cmd(mode))

    def show_card(self, card: VisualCardPayload) -> dict[str, Any]:
        return self.send_command(card.to_command())

    def dismiss_card(self) -> dict[str, Any]:
        return self.send_command(build_dismiss_card_cmd())

    def wifi_list(self) -> list[WifiNetworkInfo]:
        resp = self.send_command(build_wifi_list_cmd())
        active_ssid = str(resp.get("active_ssid", ""))
        raw_items = resp.get("networks") or resp.get("ssids") or []
        return [WifiNetworkInfo.from_item(item, active_ssid=active_ssid) for item in raw_items]

    def wifi_add(self, ssid: str, password: str) -> dict[str, Any]:
        return self.send_command(build_wifi_add_cmd(ssid, password))

    def wifi_remove(self, ssid: str) -> dict[str, Any]:
        return self.send_command(build_wifi_remove_cmd(ssid))

    def set_settings(self, settings: SettingsPayload) -> dict[str, Any]:
        return self.send_command(settings.to_command())

    def wake(self) -> dict[str, Any]:
        return self.send_command(build_wake_cmd())

    def sleep(self) -> dict[str, Any]:
        return self.send_command(build_sleep_cmd())

    def reboot(self, reason: str = "user_requested") -> dict[str, Any]:
        return self.send_command(build_reboot_cmd(reason))

    def shutdown(self, reason: str = "user_requested") -> dict[str, Any]:
        return self.send_command(build_shutdown_cmd(reason))


class UsbSerialTransport(LyraTransport):
    """Real newline-delimited JSON USB-C CDC transport at 115200 baud."""

    def __init__(
        self,
        port: str,
        baud_rate: int = DEFAULT_BAUD_RATE,
        timeout_sec: float = 2.0,
    ) -> None:
        self._port = port
        self._baud_rate = baud_rate
        self._timeout_sec = timeout_sec
        self._serial: serial.Serial | None = None
        self._lock = threading.Lock()

    @property
    def is_connected(self) -> bool:
        return bool(self._serial and self._serial.is_open)

    @property
    def port_label(self) -> str:
        return self._port

    def connect(self) -> None:
        with self._lock:
            if self.is_connected:
                return
            try:
                self._serial = serial.Serial(
                    port=self._port,
                    baudrate=self._baud_rate,
                    timeout=self._timeout_sec,
                    write_timeout=self._timeout_sec,
                )
                self._serial.reset_input_buffer()
                self._serial.reset_output_buffer()
                log_event(
                    "transport.usb",
                    logging.INFO,
                    f"Connected to Lyra Charm over USB-C at {self._port}",
                    event="usb.connect",
                    port=self._port,
                    baud_rate=self._baud_rate,
                )
            except serial.SerialException as exc:
                self._serial = None
                log_event(
                    "transport.usb",
                    logging.ERROR,
                    f"Failed to open USB-C port {self._port}: {exc}",
                    event="usb.connect_error",
                    port=self._port,
                )
                raise TransportError(f"Could not open {self._port}: {exc}") from exc

    def disconnect(self) -> None:
        with self._lock:
            if self._serial is not None:
                try:
                    self._serial.close()
                except Exception:
                    pass
                self._serial = None
                log_event(
                    "transport.usb",
                    logging.INFO,
                    f"Disconnected USB-C port {self._port}",
                    event="usb.disconnect",
                    port=self._port,
                )

    def send_command(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if not self.is_connected or self._serial is None:
                raise TransportError("USB-C transport is not connected.")
            frame = encode_frame(payload)
            cmd = str(payload.get("cmd", "")).strip()
            if cmd == "get_status":
                expected_type = "status"
            elif cmd == "wifi_list":
                expected_type = "wifi_list"
            else:
                expected_type = "ack"

            try:
                if isinstance(self._serial, _REAL_SERIAL_CLS):
                    self._serial.reset_input_buffer()
                self._serial.write(frame)
                self._serial.flush()
            except serial.SerialException as exc:
                raise TransportError(f"USB-C I/O failed on {self._port}: {exc}") from exc

            deadline = time.monotonic() + max(0.01, float(self._timeout_sec))
            has_timeout_attr = hasattr(self._serial, "timeout")
            original_timeout = getattr(self._serial, "timeout", self._timeout_sec)

            try:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    if has_timeout_attr:
                        try:
                            self._serial.timeout = remaining
                        except Exception:
                            pass

                    try:
                        raw_line = self._serial.readline()
                    except serial.SerialException as exc:
                        raise TransportError(f"USB-C I/O failed on {self._port}: {exc}") from exc

                    if not raw_line:
                        break

                    if isinstance(raw_line, (bytes, bytearray)):
                        line = raw_line.decode("utf-8", errors="replace").strip()
                    else:
                        line = str(raw_line).strip()

                    if not line:
                        continue

                    candidate = line
                    prefix_idx = line.find('{"type":')
                    if prefix_idx > 0:
                        log_event(
                            "transport.usb",
                            logging.DEBUG,
                            f"Stripped stray serial prefix on {self._port}: {line[:prefix_idx]!r}",
                            event="usb.skip_prefix",
                            port=self._port,
                        )
                        candidate = line[prefix_idx:]

                    try:
                        response = decode_frame(candidate)
                    except ProtocolError:
                        log_event(
                            "transport.usb",
                            logging.DEBUG,
                            f"Skipped non-JSON serial line on {self._port}: {line[:200]}",
                            event="usb.skip_diagnostic",
                            port=self._port,
                        )
                        continue

                    resp_type = response.get("type")
                    if resp_type not in VALID_RESPONSE_TYPES:
                        log_event(
                            "transport.usb",
                            logging.DEBUG,
                            f"Skipped non-protocol JSON line on {self._port}: {line[:200]}",
                            event="usb.skip_diagnostic",
                            port=self._port,
                        )
                        continue

                    if resp_type == "error":
                        raise TransportError(str(response.get("error", "Device returned an error response.")))

                    if response.get("ok") is False:
                        resp_cmd = response.get("cmd")
                        if resp_cmd is None or str(resp_cmd) in ("", "unknown", cmd):
                            raise TransportError(str(response.get("error", "Device returned an error response.")))
                        log_event(
                            "transport.usb",
                            logging.DEBUG,
                            f"Skipped stale error ack for cmd={resp_cmd!r} while waiting for cmd={cmd!r} on {self._port}",
                            event="usb.skip_unsolicited",
                            port=self._port,
                        )
                        continue

                    if resp_type != expected_type:
                        log_event(
                            "transport.usb",
                            logging.DEBUG,
                            f"Skipped unsolicited '{resp_type}' frame while waiting for '{expected_type}' (cmd={cmd}) on {self._port}",
                            event="usb.skip_unsolicited",
                            port=self._port,
                        )
                        continue

                    if expected_type == "ack":
                        resp_cmd = response.get("cmd")
                        if resp_cmd is not None and str(resp_cmd) != cmd:
                            log_event(
                                "transport.usb",
                                logging.DEBUG,
                                f"Skipped mismatched ack for cmd={resp_cmd!r} while waiting for cmd={cmd!r} on {self._port}",
                                event="usb.skip_unsolicited",
                                port=self._port,
                            )
                            continue

                    return response
            finally:
                if has_timeout_attr:
                    try:
                        self._serial.timeout = original_timeout
                    except Exception:
                        pass

            raise TransportError(
                f"Timed out waiting for JSON reply on {self._port} for cmd={payload.get('cmd')}"
            )


@dataclass
class _MockWifiRecord:
    ssid: str
    password: str
    rssi: int


class MockLyraDeviceTransport(LyraTransport):
    """Stateful in-memory simulator implementing the full shared/protocol.json contract."""

    def __init__(self) -> None:
        self._connected = False
        self._lock = threading.Lock()
        self._status = DeviceStatus(
            device_name="Lyra-Charm",
            firmware_version="0.1.0-lyra",
            battery_pct=94,
            charging=False,
            voltage_mv=4120,
            active_mode="gemini",
            sleeping=False,
            idle_sec=12,
            sleep_timeout_sec=150,
            card_timeout_sec=8,
            brightness_pct=85,
            font_style="rounded",
            mic_ready=True,
            speaker_ready=True,
            wifi_connected=True,
            active_ssid="Home-5G",
            rssi=-54,
            saved_wifi_count=2,
            colors={
                "gemma": "#10B981",
                "gemini": "#4285F4",
                "antigravity": "#F59E0B",
            },
        )
        self._wifi_store: list[_MockWifiRecord] = [
            _MockWifiRecord(ssid="Home-5G", password="mock-home-password", rssi=-54),
            _MockWifiRecord(ssid="ArchLab-LAN", password="mock-lab-password", rssi=-66),
        ]
        self.active_card: dict[str, Any] | None = None
        self._card_expires_at: float | None = None
        self.reboot_count: int = 0
        self.last_reboot_reason: str | None = None
        self.shutdown_count: int = 0
        self.last_shutdown_reason: str | None = None

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def port_label(self) -> str:
        return "Mock Lyra Charm (Simulated USB-C)"

    @property
    def is_mock(self) -> bool:
        return True

    def connect(self) -> None:
        with self._lock:
            self._connected = True
            log_event(
                "transport.mock",
                logging.INFO,
                "Connected to Mock Lyra Charm simulator",
                event="mock.connect",
                firmware=self._status.firmware_version,
            )

    def disconnect(self) -> None:
        with self._lock:
            self._connected = False
            log_event(
                "transport.mock",
                logging.INFO,
                "Disconnected Mock Lyra Charm simulator",
                event="mock.disconnect",
            )

    def set_charging(self, charging: bool) -> None:
        with self._lock:
            self._status.charging = charging
            self._status.voltage_mv = 4215 if charging else max(3500, 3600 + int(self._status.battery_pct * 5.5))

    def simulate_tick(self, elapsed_sec: int = 1) -> None:
        """Advance simulated device clock: handles auto-sleep, card timeout, and battery telemetry."""
        with self._lock:
            if not self._connected:
                return
            if not self._status.sleeping:
                self._status.idle_sec += max(0, elapsed_sec)
                if self._status.idle_sec >= self._status.sleep_timeout_sec:
                    self._status.sleeping = True
                    self.active_card = None
                    self._card_expires_at = None
                    log_event(
                        "transport.mock",
                        logging.INFO,
                        "Mock Lyra Charm entered auto-sleep dormant state",
                        event="mock.auto_sleep",
                        idle_sec=self._status.idle_sec,
                    )

            if self._card_expires_at is not None and time.monotonic() >= self._card_expires_at:
                self.active_card = None
                self._card_expires_at = None

            if self._status.charging and self._status.battery_pct < 100:
                self._status.battery_pct = min(100, self._status.battery_pct + 1)
                self._status.voltage_mv = 4200 + int(self._status.battery_pct * 0.4)

    def _sync_wifi_status(self) -> None:
        self._status.saved_wifi_count = len(self._wifi_store)
        if not self._wifi_store:
            self._status.wifi_connected = False
            self._status.active_ssid = ""
            self._status.rssi = 0
        elif not any(w.ssid == self._status.active_ssid for w in self._wifi_store):
            primary = self._wifi_store[0]
            self._status.wifi_connected = True
            self._status.active_ssid = primary.ssid
            self._status.rssi = primary.rssi

    def send_command(self, payload: dict[str, Any]) -> dict[str, Any]:
        # Validate exact wire framing round-trip on every command
        wire_bytes = encode_frame(payload)
        decoded = decode_frame(wire_bytes)
        cmd = str(decoded.get("cmd", ""))

        with self._lock:
            if not self._connected:
                raise TransportError("Mock Lyra Charm is not connected.")

            if cmd == "get_status":
                self._sync_wifi_status()
                return self._status.to_dict()

            if cmd == "set_mode":
                mode = str(decoded.get("mode", "")).lower()
                if mode not in VALID_MODES:
                    raise ProtocolError(f"Unknown mode '{mode}'")
                self._status.active_mode = mode
                self._status.sleeping = False
                self._status.idle_sec = 0
                log_event("transport.mock", logging.INFO, f"Switched mode to {mode}", event="device.set_mode", mode=mode)
                return {"type": "ack", "cmd": "set_mode", "ok": True, "active_mode": mode}

            if cmd == "show_card":
                self._status.sleeping = False
                self._status.idle_sec = 0
                self.active_card = {
                    "card_type": decoded.get("card_type", "text"),
                    "title": decoded.get("title", ""),
                    "headline": decoded.get("headline", ""),
                    "subtitle": decoded.get("subtitle", ""),
                }
                self._card_expires_at = time.monotonic() + self._status.card_timeout_sec
                log_event(
                    "transport.mock",
                    logging.INFO,
                    f"Displayed PiP card: {self.active_card['title']} ({self.active_card['card_type']})",
                    event="device.show_card",
                    **self.active_card,
                )
                return {"type": "ack", "cmd": "show_card", "ok": True, "card": dict(self.active_card)}

            if cmd == "dismiss_card":
                self.active_card = None
                self._card_expires_at = None
                log_event("transport.mock", logging.INFO, "Dismissed active PiP card", event="device.dismiss_card")
                return {"type": "ack", "cmd": "dismiss_card", "ok": True}

            if cmd == "wifi_list":
                self._sync_wifi_status()
                networks = [
                    {
                        "ssid": rec.ssid,
                        "connected": rec.ssid == self._status.active_ssid,
                        "rssi": rec.rssi,
                    }
                    for rec in self._wifi_store
                ]
                return {
                    "type": "wifi_list",
                    "active_ssid": self._status.active_ssid,
                    "networks": networks,
                }

            if cmd == "wifi_add":
                ssid = str(decoded.get("ssid", "")).strip()
                password = str(decoded.get("password", ""))
                if not ssid:
                    raise ProtocolError("SSID must not be empty.")
                existing = next((r for r in self._wifi_store if r.ssid == ssid), None)
                if existing:
                    existing.password = password
                else:
                    if len(self._wifi_store) >= MAX_WIFI_NETWORKS:
                        raise TransportError(f"Maximum of {MAX_WIFI_NETWORKS} Wi-Fi networks reached.")
                    self._wifi_store.append(_MockWifiRecord(ssid=ssid, password=password, rssi=-58))
                self._status.wifi_connected = True
                self._status.active_ssid = ssid
                self._status.rssi = -58
                self._sync_wifi_status()
                log_event("transport.mock", logging.INFO, f"Saved Wi-Fi network '{ssid}'", event="device.wifi_add", ssid=ssid)
                return {"type": "ack", "cmd": "wifi_add", "ok": True, "ssid": ssid, "saved_wifi_count": self._status.saved_wifi_count}

            if cmd == "wifi_remove":
                ssid = str(decoded.get("ssid", "")).strip()
                before = len(self._wifi_store)
                self._wifi_store = [r for r in self._wifi_store if r.ssid != ssid]
                if len(self._wifi_store) == before:
                    raise TransportError(f"Wi-Fi network '{ssid}' not found on device.")
                self._sync_wifi_status()
                log_event("transport.mock", logging.INFO, f"Removed Wi-Fi network '{ssid}'", event="device.wifi_remove", ssid=ssid)
                return {"type": "ack", "cmd": "wifi_remove", "ok": True, "ssid": ssid, "saved_wifi_count": self._status.saved_wifi_count}

            if cmd == "set_settings":
                sleep_sec = int(decoded.get("sleep_timeout_sec", self._status.sleep_timeout_sec))
                card_sec = int(decoded.get("card_timeout_sec", self._status.card_timeout_sec))
                brightness = int(decoded.get("brightness_pct", self._status.brightness_pct))
                font_style = str(decoded.get("font_style", self._status.font_style))
                if font_style not in VALID_FONT_STYLES:
                    raise ProtocolError(f"Invalid font_style '{font_style}'")
                color_gemma = validate_hex_color(str(decoded.get("color_gemma", self._status.colors["gemma"])))
                color_gemini = validate_hex_color(str(decoded.get("color_gemini", self._status.colors["gemini"])))
                color_antigravity = validate_hex_color(str(decoded.get("color_antigravity", self._status.colors["antigravity"])))

                self._status.sleep_timeout_sec = sleep_sec
                self._status.card_timeout_sec = card_sec
                self._status.brightness_pct = brightness
                self._status.font_style = font_style
                self._status.colors = {
                    "gemma": color_gemma,
                    "gemini": color_gemini,
                    "antigravity": color_antigravity,
                }
                self._status.idle_sec = 0
                log_event(
                    "transport.mock",
                    logging.INFO,
                    "Applied quick appearance & sleep settings",
                    event="device.set_settings",
                    font_style=font_style,
                    brightness_pct=brightness,
                    sleep_timeout_sec=sleep_sec,
                    card_timeout_sec=card_sec,
                )
                return {"type": "ack", "cmd": "set_settings", "ok": True}

            if cmd == "wake":
                self._status.sleeping = False
                self._status.idle_sec = 0
                log_event("transport.mock", logging.INFO, "Woke Lyra Charm from dormant state", event="device.wake")
                return {"type": "ack", "cmd": "wake", "ok": True, "sleeping": False}

            if cmd == "sleep":
                self._status.sleeping = True
                self.active_card = None
                self._card_expires_at = None
                log_event("transport.mock", logging.INFO, "Put Lyra Charm into dormant sleep state", event="device.sleep")
                return {"type": "ack", "cmd": "sleep", "ok": True, "sleeping": True}

            if cmd == "reboot":
                reason = str(decoded.get("reason", "user_requested"))
                self.reboot_count += 1
                self.last_reboot_reason = reason
                self._status.sleeping = False
                self._status.idle_sec = 0
                self.active_card = None
                self._card_expires_at = None
                log_event(
                    "transport.mock",
                    logging.WARNING,
                    f"Rebooting Mock Lyra Charm (reason={reason}, count={self.reboot_count})",
                    event="device.reboot",
                    reason=reason,
                    reboot_count=self.reboot_count,
                )
                return {
                    "type": "ack",
                    "cmd": "reboot",
                    "ok": True,
                    "rebooting": True,
                    "reason": reason,
                    "reboot_count": self.reboot_count,
                }

            if cmd == "shutdown":
                reason = str(decoded.get("reason", "user_requested"))
                self.shutdown_count += 1
                self.last_shutdown_reason = reason
                self._status.sleeping = True
                self.active_card = None
                self._card_expires_at = None
                log_event(
                    "transport.mock",
                    logging.WARNING,
                    f"Shutting down Mock Lyra Charm (reason={reason}, count={self.shutdown_count})",
                    event="device.shutdown",
                    reason=reason,
                    shutdown_count=self.shutdown_count,
                )
                return {
                    "type": "ack",
                    "cmd": "shutdown",
                    "ok": True,
                    "shutting_down": True,
                    "reason": reason,
                    "shutdown_count": self.shutdown_count,
                }

            raise ProtocolError(f"Unsupported command '{cmd}'")
