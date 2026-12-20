"""Firmware flasher wrapper for PlatformIO / esptool with dry-run support."""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .logging_setup import log_event
from .paths import FIRMWARE_DIR


@dataclass(frozen=True)
class FlashResult:
    ok: bool
    dry_run: bool
    tool: str
    command: list[str]
    output: str


class FirmwareFlasher:
    """Wraps PlatformIO (`pio`) and `esptool` to flash Waveshare ESP32-S3-Touch-AMOLED-1.75-B."""

    def __init__(self, firmware_dir: Path | None = None) -> None:
        self.firmware_dir = firmware_dir or FIRMWARE_DIR

    def detect_tools(self) -> dict[str, str | None]:
        return {
            "pio": shutil.which("pio") or shutil.which("platformio"),
            "esptool": shutil.which("esptool.py") or shutil.which("esptool"),
        }

    def build_command(
        self,
        port: str,
        tool: str = "platformio",
        firmware_bin: Path | None = None,
    ) -> list[str]:
        if tool == "esptool":
            bin_path = str(firmware_bin or (self.firmware_dir / "build" / "lyra_firmware.bin"))
            return [
                self.detect_tools()["esptool"] or "esptool.py",
                "--chip",
                "esp32s3",
                "--port",
                port,
                "--baud",
                "921600",
                "write_flash",
                "-z",
                "0x10000",
                bin_path,
            ]
        return [
            self.detect_tools()["pio"] or "pio",
            "run",
            "-d",
            str(self.firmware_dir),
            "-t",
            "upload",
            "--upload-port",
            port,
        ]

    def flash(
        self,
        port: str,
        tool: str = "platformio",
        dry_run: bool = True,
        firmware_bin: Path | None = None,
    ) -> FlashResult:
        cmd = self.build_command(port=port, tool=tool, firmware_bin=firmware_bin)
        if dry_run:
            msg = (
                f"[DRY-RUN] Would flash Waveshare ESP32-S3-Touch-AMOLED-1.75-B via {tool}:\n"
                f"  $ {' '.join(cmd)}"
            )
            log_event(
                "flasher",
                logging.INFO,
                f"Firmware flash dry-run prepared ({tool} on {port})",
                event="flasher.dry_run",
                tool=tool,
                port=port,
            )
            return FlashResult(ok=True, dry_run=True, tool=tool, command=cmd, output=msg)

        executable = cmd[0]
        if not shutil.which(executable) and not Path(executable).exists():
            msg = f"Tool '{executable}' not found in PATH. Install PlatformIO or esptool, or run in dry-run mode."
            log_event("flasher", logging.ERROR, msg, event="flasher.missing_tool", tool=tool)
            return FlashResult(ok=False, dry_run=False, tool=tool, command=cmd, output=msg)

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
            ok = proc.returncode == 0
            log_event(
                "flasher",
                logging.INFO if ok else logging.ERROR,
                f"Firmware flash {'succeeded' if ok else 'failed'} (exit={proc.returncode})",
                event="flasher.complete",
                returncode=proc.returncode,
                tool=tool,
            )
            return FlashResult(
                ok=ok,
                dry_run=False,
                tool=tool,
                command=cmd,
                output=combined.strip() or f"Exited with status {proc.returncode}",
            )
        except Exception as exc:
            msg = f"Firmware flash error: {exc}"
            log_event("flasher", logging.ERROR, msg, event="flasher.exception", tool=tool)
            return FlashResult(ok=False, dry_run=False, tool=tool, command=cmd, output=msg)
