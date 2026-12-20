"""Shared pytest configuration for headless Qt6 and isolated SQLite/log fixtures."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from lyra_desktop.bridge import AntigravityQueueStore
from lyra_desktop.logging_setup import InMemoryLogHandler, setup_logging


@pytest.fixture()
def temp_queue_store(tmp_path: Path) -> AntigravityQueueStore:
    return AntigravityQueueStore(db_path=tmp_path / "test_queue.db")


@pytest.fixture()
def temp_log_handler(tmp_path: Path) -> tuple[InMemoryLogHandler, Path]:
    log_file = tmp_path / "lyra_test.log"
    _, handler = setup_logging(log_file=log_file)
    return handler, log_file
