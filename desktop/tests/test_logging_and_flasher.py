"""Tests for structured rotating JSON logger and FirmwareFlasher dry-run wrapper."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from lyra_desktop.flasher import FirmwareFlasher
from lyra_desktop.logging_setup import log_event, setup_logging


def test_structured_rotating_file_logger(tmp_path: Path) -> None:
    log_path = tmp_path / "lyra_desktop.log"
    _, mem_handler = setup_logging(log_file=log_path, max_bytes=16_384, backup_count=2)

    received: list[str] = []
    mem_handler.add_listener(lambda entry: received.append(entry.event))

    log_event("test_mod", logging.INFO, "Connected charm", event="usb.ready", port="/dev/ttyACM0")
    log_event("test_mod", logging.WARNING, "Battery low", event="power.low", pct=12)

    assert "usb.ready" in received
    assert "power.low" in received
    assert log_path.exists()

    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    events = {row.get("event"): row for row in lines}
    assert "usb.ready" in events
    assert events["usb.ready"]["data"]["port"] == "/dev/ttyACM0"
    assert events["power.low"]["level"] == "WARNING"


def test_firmware_flasher_dry_run_pio_and_esptool() -> None:
    flasher = FirmwareFlasher()

    pio_res = flasher.flash(port="/dev/ttyACM0", tool="platformio", dry_run=True)
    assert pio_res.ok is True
    assert pio_res.dry_run is True
    assert "--upload-port" in pio_res.command
    assert "/dev/ttyACM0" in pio_res.command
    assert "[DRY-RUN]" in pio_res.output

    esp_res = flasher.flash(port="/dev/ttyACM0", tool="esptool", dry_run=True)
    assert esp_res.ok is True
    assert "esp32s3" in esp_res.command
    assert "write_flash" in esp_res.command
