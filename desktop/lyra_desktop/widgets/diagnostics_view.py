"""Diagnostics & live filterable structured log console view."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..logging_setup import InMemoryLogHandler, LogRecordEntry
from ..paths import DEFAULT_LOG_FILE
from ..theme import CosmicTheme


class DiagnosticsView(QWidget):
    """Live filterable structured log console backed by InMemoryLogHandler + rotating file log."""

    _record_received = Signal(object)

    def __init__(
        self,
        theme: CosmicTheme,
        log_handler: InMemoryLogHandler,
        log_file: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self._log_handler = log_handler
        self._log_file = log_file or DEFAULT_LOG_FILE
        self._build_ui()
        self._record_received.connect(self._append_if_matches)
        self._log_handler.add_listener(self._on_log_entry_from_any_thread)
        self.refresh_console()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Diagnostics & Structured Logs")
        title.setProperty("role", "title")
        subtitle = QLabel(f"Rotating JSON log file: {self._log_file}")
        subtitle.setProperty("role", "mono")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col)
        header.addStretch()
        root.addLayout(header)

        toolbar_card = QFrame()
        toolbar_card.setProperty("card", True)
        tb = QHBoxLayout(toolbar_card)
        tb.setContentsMargins(14, 10, 14, 10)
        tb.setSpacing(10)

        tb.addWidget(QLabel("Level:"))
        self.level_filter = QComboBox()
        self.level_filter.addItems(["ALL", "INFO", "WARNING", "ERROR"])
        self.level_filter.currentTextChanged.connect(self.refresh_console)
        tb.addWidget(self.level_filter)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Filter logs by event, subsystem, or message...")
        self.search_input.textChanged.connect(self.refresh_console)
        tb.addWidget(self.search_input, stretch=1)

        self.count_pill = QLabel("0 entries")
        self.count_pill.setProperty("pill", True)
        tb.addWidget(self.count_pill)

        self.clear_btn = QPushButton("Clear Buffer")
        self.clear_btn.clicked.connect(self._clear_logs)
        tb.addWidget(self.clear_btn)
        root.addWidget(toolbar_card)

        console_card = QFrame()
        console_card.setProperty("card", True)
        console_layout = QVBoxLayout(console_card)
        console_layout.setContentsMargins(12, 12, 12, 12)

        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setStyleSheet(
            "QPlainTextEdit { font-family: 'JetBrains Mono', 'Fira Code', monospace; "
            "font-size: 12px; background-color: #090B14; color: #C4B5FD; border: 1px solid #2A3256; }"
        )
        console_layout.addWidget(self.console)
        root.addWidget(console_card, stretch=1)

    def _on_log_entry_from_any_thread(self, entry: LogRecordEntry) -> None:
        self._record_received.emit(entry)

    def _matches(self, entry: LogRecordEntry) -> bool:
        lvl = self.level_filter.currentText()
        if lvl != "ALL" and entry.level != lvl:
            return False
        query = self.search_input.text().strip().lower()
        if query and query not in entry.format_line().lower():
            return False
        return True

    def _append_if_matches(self, entry: LogRecordEntry) -> None:
        if self._matches(entry):
            self.console.appendPlainText(entry.format_line())
            self._update_count()

    def refresh_console(self) -> None:
        lines = [e.format_line() for e in self._log_handler.entries() if self._matches(e)]
        self.console.setPlainText("\n".join(lines))
        self.count_pill.setText(f"{len(lines)} entries")

    def _update_count(self) -> None:
        total = sum(1 for e in self._log_handler.entries() if self._matches(e))
        self.count_pill.setText(f"{total} entries")

    def _clear_logs(self) -> None:
        self._log_handler.clear()
        self.refresh_console()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._log_handler.remove_listener(self._on_log_entry_from_any_thread)
        super().closeEvent(event)
