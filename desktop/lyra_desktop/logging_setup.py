"""Structured rotating file logger and in-memory live log store."""

from __future__ import annotations

import json
import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable

from .paths import DEFAULT_LOG_FILE, ensure_runtime_dirs


@dataclass(frozen=True)
class LogRecordEntry:
    timestamp: str
    level: str
    logger: str
    message: str
    event: str = ""
    extra: dict | None = None

    def format_line(self) -> str:
        ev = f" [{self.event}]" if self.event else ""
        ex = f" {json.dumps(self.extra, sort_keys=True)}" if self.extra else ""
        return f"{self.timestamp} | {self.level:<8} | {self.logger}{ev} | {self.message}{ex}"


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line structured JSON for rotating log files."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        event = getattr(record, "event", None)
        if event:
            payload["event"] = event
        extra_data = getattr(record, "extra_data", None)
        if extra_data:
            payload["data"] = extra_data
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class InMemoryLogHandler(logging.Handler):
    """Stores recent structured log entries and notifies UI listeners."""

    def __init__(self, maxlen: int = 1000) -> None:
        super().__init__()
        self._entries: deque[LogRecordEntry] = deque(maxlen=maxlen)
        self._listeners: list[Callable[[LogRecordEntry], None]] = []

    def emit(self, record: logging.LogRecord) -> None:
        entry = LogRecordEntry(
            timestamp=datetime.fromtimestamp(record.created, tz=timezone.utc).strftime("%H:%M:%S.%f")[:-3],
            level=record.levelname,
            logger=record.name,
            message=record.getMessage(),
            event=str(getattr(record, "event", "") or ""),
            extra=getattr(record, "extra_data", None),
        )
        self._entries.append(entry)
        for callback in list(self._listeners):
            try:
                callback(entry)
            except Exception:
                pass

    def entries(self) -> list[LogRecordEntry]:
        return list(self._entries)

    def clear(self) -> None:
        self._entries.clear()

    def add_listener(self, callback: Callable[[LogRecordEntry], None]) -> None:
        if callback not in self._listeners:
            self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[LogRecordEntry], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)


_MEMORY_HANDLER: InMemoryLogHandler | None = None


def setup_logging(
    log_file: Path | None = None,
    level: int = logging.INFO,
    max_bytes: int = 2 * 1024 * 1024,
    backup_count: int = 5,
) -> tuple[logging.Logger, InMemoryLogHandler]:
    """Configure root 'lyra_desktop' logger with rotating structured JSON file + memory buffer."""
    global _MEMORY_HANDLER
    ensure_runtime_dirs()
    target_file = log_file or DEFAULT_LOG_FILE
    target_file.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("lyra_desktop")
    logger.setLevel(level)
    logger.propagate = False

    # Close and clear existing handlers so re-initialization in tests is clean
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    file_handler = RotatingFileHandler(
        filename=str(target_file),
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(StructuredJsonFormatter())
    logger.addHandler(file_handler)

    mem_handler = InMemoryLogHandler(maxlen=1500)
    mem_handler.setLevel(level)
    logger.addHandler(mem_handler)
    _MEMORY_HANDLER = mem_handler

    logger.info(
        "Structured logging initialized",
        extra={"event": "logging.init", "extra_data": {"log_file": str(target_file)}},
    )
    return logger, mem_handler


def get_memory_log_handler() -> InMemoryLogHandler:
    global _MEMORY_HANDLER
    if _MEMORY_HANDLER is None:
        _, _MEMORY_HANDLER = setup_logging()
    return _MEMORY_HANDLER


def log_event(
    logger_name: str,
    level: int,
    message: str,
    event: str = "",
    **data: object,
) -> None:
    """Helper to emit structured log events."""
    logger = logging.getLogger(f"lyra_desktop.{logger_name}" if not logger_name.startswith("lyra_desktop") else logger_name)
    logger.log(level, message, extra={"event": event, "extra_data": data or None})
