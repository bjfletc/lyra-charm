"""Embedded lyra-bridge Router, live AI backend executor, availability & spend guard, and SQLite Queue view."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..bridge import QueuedTask, RouteDecision
from ..theme import CosmicTheme
from .availability import (
    AVAILABILITY_TIERS,
    DEFAULT_HOME_CITY,
    DEFAULT_MONTHLY_SPEND_CAP_USD,
    derive_availability_from_backends,
    format_unavailable_label,
)

if TYPE_CHECKING:
    from ..bridge import QueryExecutionResult

DEFAULT_OLLAMA_MODEL = "gemma4:12b"
DEFAULT_GEMINI_MODEL = "gemini-4-helium"

GEMINI_MODEL_PRESETS: list[tuple[str, str]] = [
    ("Gemini 4 Helium (gemini-4-helium)", "gemini-4-helium"),
    ("Gemini 2.5 Flash (gemini-2.5-flash)", "gemini-2.5-flash"),
    ("Gemini 2.5 Pro (gemini-2.5-pro)", "gemini-2.5-pro"),
]

SPEND_CAP_PRESETS: list[tuple[str, float]] = [
    ("$20", 20.0),
    ("$50", 50.0),
    ("$100", 100.0),
]


class RouterQueueView(QWidget):
    """Displays Ollama/Gemini/Antigravity health, availability, spend guard, live query runner, and SQLite queue."""

    probe_backends_requested = Signal()
    route_prompt_requested = Signal(str, str)  # prompt, preferred_mode ("" for auto)
    execute_query_requested = Signal(str, str, str, str)  # prompt, preferred_mode, ollama_model, gemini_model
    save_backend_settings_requested = Signal(str, str, str, str, float)  # api_key, ollama, gemini, home_city, cap_usd
    reauth_gmail_requested = Signal()
    enqueue_task_requested = Signal(str)
    dispatch_task_requested = Signal(int)
    delete_task_requested = Signal(int)

    def __init__(self, theme: CosmicTheme, bridge_url: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._bridge_url = bridge_url
        self.backend_cards: dict[str, QFrame] = {}
        self.availability_cards: dict[str, QFrame] = {}
        self.availability_titles: dict[str, QLabel] = {}
        self.availability_badges: dict[str, QLabel] = {}
        self._availability_opacity: dict[str, QGraphicsOpacityEffect] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        container.setObjectName("ScrollContent")
        root = QVBoxLayout(container)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(10)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Router & Antigravity Harness Queue")
        title.setProperty("role", "title")
        subtitle = QLabel("Live Gemma 4 / Gemini 4 Helium / Antigravity executor, availability, spend guard & SQLite queue.")
        subtitle.setProperty("role", "subtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col)
        header.addStretch()

        self.bridge_pill = QLabel(f"lyra-bridge • {self._bridge_url}")
        self.bridge_pill.setProperty("pill", True)
        self.probe_btn = QPushButton("↻ Probe Backends")
        self.probe_btn.clicked.connect(self.probe_backends_requested.emit)
        header.addWidget(self.bridge_pill)
        header.addWidget(self.probe_btn)
        root.addLayout(header)

        # 3 Backend status cards
        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        ollama_card, self.ollama_status_lbl, self.ollama_detail_lbl = self._backend_card(
            status_row, "gemma", "Local Ollama (Gemma)", "Checking...", "#10B981"
        )
        gemini_card, self.gemini_status_lbl, self.gemini_detail_lbl = self._backend_card(
            status_row, "gemini", "Gemini AI Pro", "Checking...", "#4285F4"
        )
        ag_card, self.ag_status_lbl, self.ag_detail_lbl = self._backend_card(
            status_row, "antigravity", "Antigravity Harness", "Checking...", "#F59E0B"
        )
        self.backend_cards = {
            "gemma": ollama_card,
            "gemini": gemini_card,
            "antigravity": ag_card,
        }
        root.addLayout(status_row)

        # Live Model & Voice Availability Panel (6 tiers with grayed-out / Unavailable state)
        avail_card = QFrame()
        avail_card.setProperty("card", True)
        avail_layout = QVBoxLayout(avail_card)
        avail_layout.setContentsMargins(14, 10, 14, 10)
        avail_layout.setSpacing(8)

        avail_header = QHBoxLayout()
        avail_title = QLabel("Live Model & Voice Availability")
        avail_title.setProperty("role", "sectionTitle")
        self.avail_summary_label = QLabel("Monitoring Gemini, Gemma, Antigravity & Voice cascade tiers")
        self.avail_summary_label.setProperty("role", "muted")
        avail_header.addWidget(avail_title)
        avail_header.addStretch()
        avail_header.addWidget(self.avail_summary_label)
        avail_layout.addLayout(avail_header)

        avail_grid = QGridLayout()
        avail_grid.setHorizontalSpacing(8)
        avail_grid.setVerticalSpacing(6)
        for idx, (tier_key, label_txt, accent, _secondary) in enumerate(AVAILABILITY_TIERS):
            pill_card = QFrame()
            pill_card.setObjectName(f"AvailCard_{tier_key}")
            pill_card.setProperty("unavailable", False)
            pill_card.setStyleSheet(
                f"QFrame#AvailCard_{tier_key} {{ background-color: #111526; "
                f"border: 1px solid #2A3256; border-radius: 10px; }}"
            )
            eff = QGraphicsOpacityEffect(pill_card)
            eff.setOpacity(1.0)
            pill_card.setGraphicsEffect(eff)
            self._availability_opacity[tier_key] = eff

            p_row = QHBoxLayout(pill_card)
            p_row.setContentsMargins(10, 6, 10, 6)
            p_row.setSpacing(8)

            t_lbl = QLabel(label_txt)
            t_lbl.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {accent}; background: transparent; border: none;")
            b_lbl = QLabel("● Checking")
            b_lbl.setStyleSheet("font-size: 11px; font-weight: 600; color: #A5B0D6; background: transparent; border: none;")

            p_row.addWidget(t_lbl)
            p_row.addStretch()
            p_row.addWidget(b_lbl)

            self.availability_cards[tier_key] = pill_card
            self.availability_titles[tier_key] = t_lbl
            self.availability_badges[tier_key] = b_lbl
            avail_grid.addWidget(pill_card, idx // 3, idx % 3)

        avail_layout.addLayout(avail_grid)
        root.addWidget(avail_card)

        # Live AI Backend Settings & Monthly Spend Guard strip
        settings_card = QFrame()
        settings_card.setProperty("card", True)
        settings_layout = QVBoxLayout(settings_card)
        settings_layout.setContentsMargins(14, 10, 14, 10)
        settings_layout.setSpacing(8)

        settings_header = QHBoxLayout()
        settings_title = QLabel("Live AI Backend Settings & Monthly Spend Guard")
        settings_title.setProperty("role", "sectionTitle")
        self.settings_feedback_label = QLabel("Keys stored locally with 0600 permissions")
        self.settings_feedback_label.setProperty("role", "muted")
        settings_header.addWidget(settings_title)
        settings_header.addStretch()
        settings_header.addWidget(self.settings_feedback_label)
        settings_layout.addLayout(settings_header)

        settings_row = QHBoxLayout()
        settings_row.setSpacing(8)

        ollama_lbl = QLabel("Local Gemma:")
        ollama_lbl.setProperty("role", "subtitle")
        self.ollama_model_combo = QComboBox()
        self.ollama_model_combo.setMinimumWidth(148)
        self.ollama_model_combo.addItem(DEFAULT_OLLAMA_MODEL, DEFAULT_OLLAMA_MODEL)

        gemini_lbl = QLabel("Gemini Model:")
        gemini_lbl.setProperty("role", "subtitle")
        self.gemini_model_combo = QComboBox()
        self.gemini_model_combo.setEditable(True)
        self.gemini_model_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.gemini_model_combo.setMinimumWidth(256)
        for display_label, model_id in GEMINI_MODEL_PRESETS:
            self.gemini_model_combo.addItem(display_label, model_id)
        self.gemini_model_combo.currentIndexChanged.connect(self._reset_gemini_combo_cursor)
        self.gemini_model_combo.setCurrentIndex(0)
        self._reset_gemini_combo_cursor()

        key_lbl = QLabel("Gemini API Key:")
        key_lbl.setProperty("role", "subtitle")
        self.gemini_api_key_input = QLineEdit()
        self.gemini_api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.gemini_api_key_input.setPlaceholderText("AI Studio key (masked)")
        self.gemini_api_key_input.setMinimumWidth(145)

        self.save_settings_btn = QPushButton("Save Settings")
        self.save_settings_btn.setProperty("variant", "lavender")
        self.save_settings_btn.clicked.connect(self._on_save_settings_clicked)

        settings_row.addWidget(ollama_lbl)
        settings_row.addWidget(self.ollama_model_combo)
        settings_row.addSpacing(4)
        settings_row.addWidget(gemini_lbl)
        settings_row.addWidget(self.gemini_model_combo)
        settings_row.addSpacing(4)
        settings_row.addWidget(key_lbl)
        settings_row.addWidget(self.gemini_api_key_input, stretch=1)
        settings_row.addWidget(self.save_settings_btn)
        settings_layout.addLayout(settings_row)

        # Row 2: Monthly Spend Guard bar + Cap selector ($20 / $50 / custom) + Home City
        guard_row = QHBoxLayout()
        guard_row.setSpacing(8)

        spend_title = QLabel("Monthly Spend Guard:")
        spend_title.setProperty("role", "subtitle")
        self.spend_progress_bar = QProgressBar()
        self.spend_progress_bar.setRange(0, 100)
        self.spend_progress_bar.setValue(0)
        self.spend_progress_bar.setTextVisible(False)
        self.spend_progress_bar.setFixedWidth(120)
        self.spend_progress_bar.setFixedHeight(12)

        self.spend_guard_label = QLabel(f"$0.00 / ${DEFAULT_MONTHLY_SPEND_CAP_USD:.2f} cap")
        self.spend_guard_label.setProperty("pill", True)

        cap_lbl = QLabel("Monthly Cap:")
        cap_lbl.setProperty("role", "subtitle")
        self.spend_cap_combo = QComboBox()
        self.spend_cap_combo.setEditable(True)
        self.spend_cap_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.spend_cap_combo.setFixedWidth(92)
        for cap_label, cap_val in SPEND_CAP_PRESETS:
            self.spend_cap_combo.addItem(cap_label, cap_val)
        self.spend_cap_combo.setCurrentIndex(0)

        city_lbl = QLabel("Home City:")
        city_lbl.setProperty("role", "subtitle")
        self.home_city_input = QLineEdit(DEFAULT_HOME_CITY)
        self.home_city_input.setPlaceholderText("e.g. Austin, TX")
        self.home_city_input.setMinimumWidth(165)

        guard_row.addWidget(spend_title)
        guard_row.addWidget(self.spend_progress_bar)
        guard_row.addWidget(self.spend_guard_label)
        guard_row.addSpacing(8)
        guard_row.addWidget(cap_lbl)
        guard_row.addWidget(self.spend_cap_combo)
        guard_row.addSpacing(8)
        guard_row.addWidget(city_lbl)
        guard_row.addWidget(self.home_city_input, stretch=1)
        settings_layout.addLayout(guard_row)

        # Row 3: Google Workspace Connectors status + Re-Auth Gmail button
        workspace_row = QHBoxLayout()
        workspace_row.setSpacing(8)
        self.workspace_status_label = QLabel("Connectors: Checking Google Calendar, Drive, Tasks & Gmail...")
        self.workspace_status_label.setProperty("role", "subtitle")
        self.reauth_gmail_btn = QPushButton("🔑 Re-Auth Gmail")
        self.reauth_gmail_btn.setProperty("variant", "lavender")
        self.reauth_gmail_btn.clicked.connect(self.reauth_gmail_requested.emit)
        workspace_row.addWidget(self.workspace_status_label, stretch=1)
        workspace_row.addWidget(self.reauth_gmail_btn)
        settings_layout.addLayout(workspace_row)

        root.addWidget(settings_card)

        # Smart Intent Routing & Live Execution Card
        route_card = QFrame()
        route_card.setProperty("card", True)
        route_layout = QVBoxLayout(route_card)
        route_layout.setContentsMargins(14, 10, 14, 10)
        route_layout.setSpacing(8)

        route_title = QLabel("Smart Intent Routing Tester & Live Execution")
        route_title.setProperty("role", "sectionTitle")
        route_layout.addWidget(route_title)

        prompt_row = QHBoxLayout()
        prompt_row.setSpacing(8)
        self.prompt_input = QLineEdit()
        self.prompt_input.setPlaceholderText("Try: 'How many inches are in a foot?' or 'Set a 5 minute timer'")
        self.prompt_input.returnPressed.connect(self._on_run_live_clicked)
        self.mode_override_combo = QComboBox()
        self.mode_override_combo.addItem("Auto Route", "")
        self.mode_override_combo.addItem("Pin: Local Gemma", "gemma")
        self.mode_override_combo.addItem("Pin: Gemini AI Pro", "gemini")
        self.mode_override_combo.addItem("Pin: Antigravity", "antigravity")

        self.run_live_btn = QPushButton("▶ Run Live && Push to Lyra")
        self.run_live_btn.setProperty("variant", "primary")
        self.run_live_btn.clicked.connect(self._on_run_live_clicked)

        self.route_btn = QPushButton("✦ Route Only")
        self.route_btn.setProperty("variant", "lavender")
        self.route_btn.clicked.connect(self._on_route_clicked)

        self.enqueue_btn = QPushButton("+ Queue Direct")
        self.enqueue_btn.setProperty("variant", "warning")
        self.enqueue_btn.clicked.connect(self._on_enqueue_clicked)

        prompt_row.addWidget(self.prompt_input, stretch=1)
        prompt_row.addWidget(self.mode_override_combo)
        prompt_row.addWidget(self.run_live_btn)
        prompt_row.addWidget(self.route_btn)
        prompt_row.addWidget(self.enqueue_btn)
        route_layout.addLayout(prompt_row)

        self.route_result_label = QLabel("Enter a query above to run live against Gemma 4 / Gemini 4 Helium / Antigravity and push to Lyra.")
        self.route_result_label.setProperty("role", "subtitle")
        self.route_result_label.setWordWrap(True)
        route_layout.addWidget(self.route_result_label)

        # Live Backend Response panel
        self.response_frame = QFrame()
        self.response_frame.setObjectName("LiveResponseFrame")
        self.response_frame.setStyleSheet(
            "QFrame#LiveResponseFrame { background-color: #111526; border: 1px solid #2A3256; border-radius: 12px; }"
        )
        resp_layout = QVBoxLayout(self.response_frame)
        resp_layout.setContentsMargins(12, 8, 12, 8)
        resp_layout.setSpacing(6)

        resp_meta_row = QHBoxLayout()
        resp_meta_row.setSpacing(8)
        resp_heading = QLabel("Live Backend Response")
        resp_heading.setStyleSheet("font-size: 11px; font-weight: 700; color: #A5B0D6; border: none; background: transparent;")
        self.response_backend_badge = QLabel("● READY")
        self.response_backend_badge.setStyleSheet(
            "background-color: #1F2644; border: 1px solid #2A3256; border-radius: 9px; "
            "padding: 2px 9px; font-size: 11px; font-weight: 700; color: #A5B0D6;"
        )
        self.response_model_pill = QLabel(DEFAULT_OLLAMA_MODEL)
        self.response_model_pill.setProperty("pill", True)
        self.response_latency_pill = QLabel("— ms")
        self.response_latency_pill.setProperty("pill", True)
        self.response_push_pill = QLabel("Awaiting query")
        self.response_push_pill.setStyleSheet(
            "font-size: 11px; font-weight: 600; color: #6E79A3; border: none; background: transparent;"
        )

        resp_meta_row.addWidget(resp_heading)
        resp_meta_row.addWidget(self.response_backend_badge)
        resp_meta_row.addWidget(self.response_model_pill)
        resp_meta_row.addWidget(self.response_latency_pill)
        resp_meta_row.addStretch()
        resp_meta_row.addWidget(self.response_push_pill)
        resp_layout.addLayout(resp_meta_row)

        self.response_box = QTextEdit()
        self.response_box.setReadOnly(True)
        self.response_box.setMinimumHeight(58)
        self.response_box.setMaximumHeight(82)
        self.response_box.setPlaceholderText(
            "Live responses from Local Ollama (Gemma 4), Gemini 4 Helium, or Antigravity Harness will appear here..."
        )
        self.response_box.setStyleSheet(
            "QTextEdit { background-color: #0B0E1A; border: 1px solid #1F2644; border-radius: 8px; "
            "padding: 6px 8px; font-size: 12px; color: #F4F6FF; }"
        )
        resp_layout.addWidget(self.response_box)
        route_layout.addWidget(self.response_frame)
        root.addWidget(route_card)

        # Persistent SQLite Queue Table Card
        queue_card = QFrame()
        queue_card.setProperty("card", True)
        queue_layout = QVBoxLayout(queue_card)
        queue_layout.setContentsMargins(14, 10, 14, 10)
        queue_layout.setSpacing(8)

        q_header = QHBoxLayout()
        q_title = QLabel("Persistent SQLite Antigravity Queue")
        q_title.setProperty("role", "sectionTitle")
        self.queue_count_pill = QLabel("0 tasks")
        self.queue_count_pill.setProperty("pill", True)
        self.dispatch_btn = QPushButton("⚡ Dispatch Selected")
        self.dispatch_btn.setProperty("variant", "warning")
        self.dispatch_btn.clicked.connect(self._on_dispatch_clicked)
        self.delete_btn = QPushButton("✕ Delete")
        self.delete_btn.setProperty("variant", "danger")
        self.delete_btn.clicked.connect(self._on_delete_clicked)

        q_header.addWidget(q_title)
        q_header.addWidget(self.queue_count_pill)
        q_header.addStretch()
        q_header.addWidget(self.dispatch_btn)
        q_header.addWidget(self.delete_btn)
        queue_layout.addLayout(q_header)

        self.queue_table = QTableWidget(0, 5)
        self.queue_table.setMinimumHeight(130)
        self.queue_table.setHorizontalHeaderLabels(["ID", "Task Title", "Status", "Conversation ID", "Dispatch Summary"])
        self.queue_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.queue_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue_table.verticalHeader().setVisible(False)
        hdr = self.queue_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        queue_layout.addWidget(self.queue_table, stretch=1)

        root.addWidget(queue_card, stretch=1)
        scroll.setWidget(container)
        outer.addWidget(scroll)

    def _backend_card(
        self, parent_layout: QHBoxLayout, key: str, title: str, initial: str, accent: str
    ) -> tuple[QFrame, QLabel, QLabel]:
        card = QFrame()
        card.setObjectName(f"BackendCard_{key}")
        card.setProperty("card", True)
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(14, 10, 14, 10)
        vbox.setSpacing(3)
        top = QLabel(title)
        top.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {accent};")
        status_lbl = QLabel(initial)
        status_lbl.setStyleSheet("font-size: 14px; font-weight: 700; color: #F4F6FF;")
        detail_lbl = QLabel("")
        detail_lbl.setProperty("role", "muted")
        detail_lbl.setWordWrap(True)
        vbox.addWidget(top)
        vbox.addWidget(status_lbl)
        vbox.addWidget(detail_lbl)
        parent_layout.addWidget(card, stretch=1)
        return card, status_lbl, detail_lbl

    def selected_ollama_model(self) -> str:
        data = self.ollama_model_combo.currentData()
        if data:
            return str(data).strip()
        return self.ollama_model_combo.currentText().strip() or DEFAULT_OLLAMA_MODEL

    def set_ollama_model(self, model_name: str) -> None:
        cleaned = (model_name or DEFAULT_OLLAMA_MODEL).strip()
        idx = self.ollama_model_combo.findData(cleaned)
        if idx < 0:
            idx = self.ollama_model_combo.findText(cleaned)
        if idx < 0:
            self.ollama_model_combo.addItem(cleaned, cleaned)
            idx = self.ollama_model_combo.count() - 1
        self.ollama_model_combo.setCurrentIndex(idx)

    def selected_gemini_model(self) -> str:
        idx = self.gemini_model_combo.currentIndex()
        text = self.gemini_model_combo.currentText().strip()
        if idx >= 0 and self.gemini_model_combo.itemText(idx) == text:
            data = self.gemini_model_combo.itemData(idx)
            if data:
                return str(data).strip()
        return text or DEFAULT_GEMINI_MODEL

    def _reset_gemini_combo_cursor(self) -> None:
        edit = self.gemini_model_combo.lineEdit()
        if edit is not None:
            edit.setCursorPosition(0)

    def set_gemini_model(self, model_id: str) -> None:
        cleaned = (model_id or DEFAULT_GEMINI_MODEL).strip()
        idx = self.gemini_model_combo.findData(cleaned)
        if idx >= 0:
            self.gemini_model_combo.setCurrentIndex(idx)
            self._reset_gemini_combo_cursor()
            return
        idx = self.gemini_model_combo.findText(cleaned)
        if idx >= 0:
            self.gemini_model_combo.setCurrentIndex(idx)
            self._reset_gemini_combo_cursor()
            return
        self.gemini_model_combo.addItem(cleaned, cleaned)
        self.gemini_model_combo.setCurrentIndex(self.gemini_model_combo.count() - 1)
        self._reset_gemini_combo_cursor()

    def selected_spend_cap(self) -> float:
        text = self.spend_cap_combo.currentText().strip()
        idx = self.spend_cap_combo.currentIndex()
        if idx >= 0 and self.spend_cap_combo.itemText(idx) == text:
            data = self.spend_cap_combo.itemData(idx)
            if isinstance(data, (int, float)) and data > 0:
                return float(data)
        match = re.search(r"\d+(?:\.\d+)?", text)
        if match:
            try:
                val = float(match.group(0))
                if val > 0:
                    return round(val, 2)
            except ValueError:
                pass
        return DEFAULT_MONTHLY_SPEND_CAP_USD

    def set_spend_cap(self, cap_usd: float) -> None:
        try:
            val = max(1.0, float(cap_usd))
        except (TypeError, ValueError):
            val = DEFAULT_MONTHLY_SPEND_CAP_USD
        for i in range(self.spend_cap_combo.count()):
            data = self.spend_cap_combo.itemData(i)
            if isinstance(data, (int, float)) and abs(float(data) - val) < 0.01:
                self.spend_cap_combo.setCurrentIndex(i)
                return
        formatted = f"${val:.0f}" if val.is_integer() else f"${val:.2f}"
        self.spend_cap_combo.setCurrentText(formatted)

    def selected_home_city(self) -> str:
        return self.home_city_input.text().strip() or DEFAULT_HOME_CITY

    def load_config(self, config: dict[str, Any]) -> None:
        ollama_model = str(config.get("ollama_model") or DEFAULT_OLLAMA_MODEL)
        gemini_model = str(config.get("gemini_model") or DEFAULT_GEMINI_MODEL)
        gemini_api_key = str(config.get("gemini_api_key") or "")
        home_city = str(config.get("home_city") or DEFAULT_HOME_CITY)
        try:
            cap_usd = float(config.get("monthly_spend_cap_usd") or DEFAULT_MONTHLY_SPEND_CAP_USD)
        except (TypeError, ValueError):
            cap_usd = DEFAULT_MONTHLY_SPEND_CAP_USD

        self.set_ollama_model(ollama_model)
        self.set_gemini_model(gemini_model)
        self.gemini_api_key_input.setText(gemini_api_key)
        self.home_city_input.setText(home_city)
        self.set_spend_cap(cap_usd)
        self.update_budget_status(
            {
                "monthly_cap_usd": cap_usd,
                "estimated_month_usd": 0.0,
                "month_calls": 0,
                "cap_reached": False,
            }
        )
        if gemini_api_key:
            self.set_settings_feedback("Gemini API key loaded (masked, 0600)", ok=True)
        else:
            self.set_settings_feedback("No Gemini API key saved yet (Ollama local ready)", ok=None)

    def set_settings_feedback(self, message: str, ok: bool | None = True) -> None:
        if ok is True:
            color = "#86EFAC"
        elif ok is False:
            color = "#FCA5A5"
        else:
            color = "#A5B0D6"
        self.settings_feedback_label.setText(message)
        self.settings_feedback_label.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {color};")

    def _on_save_settings_clicked(self) -> None:
        self.save_backend_settings_requested.emit(
            self.gemini_api_key_input.text().strip(),
            self.selected_ollama_model(),
            self.selected_gemini_model(),
            self.selected_home_city(),
            self.selected_spend_cap(),
        )

    def _on_run_live_clicked(self) -> None:
        prompt = self.prompt_input.text().strip()
        if not prompt:
            return
        preferred = str(self.mode_override_combo.currentData() or "")
        self.execute_query_requested.emit(
            prompt,
            preferred,
            self.selected_ollama_model(),
            self.selected_gemini_model(),
        )

    def _on_route_clicked(self) -> None:
        prompt = self.prompt_input.text().strip()
        if not prompt:
            return
        preferred = str(self.mode_override_combo.currentData() or "")
        self.route_prompt_requested.emit(prompt, preferred)

    def _on_enqueue_clicked(self) -> None:
        prompt = self.prompt_input.text().strip()
        if not prompt:
            return
        self.enqueue_task_requested.emit(prompt)
        self.prompt_input.clear()

    def _selected_task_id(self) -> int | None:
        row = self.queue_table.currentRow()
        if row < 0:
            return None
        item = self.queue_table.item(row, 0)
        if item is None:
            return None
        try:
            return int(item.text())
        except ValueError:
            return None

    def _on_dispatch_clicked(self) -> None:
        tid = self._selected_task_id()
        if tid is not None:
            self.dispatch_task_requested.emit(tid)

    def _on_delete_clicked(self) -> None:
        tid = self._selected_task_id()
        if tid is not None:
            self.delete_task_requested.emit(tid)

    def set_execution_busy(self, busy: bool, prompt: str = "") -> None:
        self.run_live_btn.setEnabled(not busy)
        self.run_live_btn.setText("⏳ Running Live..." if busy else "▶ Run Live && Push to Lyra")
        if busy:
            self.response_frame.setStyleSheet(
                "QFrame#LiveResponseFrame { background-color: #111526; border: 1px solid #C4B5FD; border-radius: 12px; }"
            )
            self.response_backend_badge.setText("● EXECUTING")
            self.response_backend_badge.setStyleSheet(
                "background-color: #1F2644; border: 1px solid #C4B5FD; border-radius: 9px; "
                "padding: 2px 9px; font-size: 11px; font-weight: 700; color: #C4B5FD;"
            )
            self.response_latency_pill.setText("...")
            self.response_push_pill.setText("Querying backend...")
            self.response_push_pill.setStyleSheet(
                "font-size: 11px; font-weight: 600; color: #C4B5FD; border: none; background: transparent;"
            )
            preview = prompt[:90] + ("..." if len(prompt) > 90 else "")
            self.response_box.setPlainText(f"Sending query to live AI backend: {preview}")

    def show_execution_result(self, result: QueryExecutionResult, pushed_to_device: bool = False) -> None:
        accent, secondary = self._theme.mode_colors(result.target_mode)
        mode_name = self._theme.mode_label(result.target_mode).upper()
        self.response_model_pill.setText(result.model_used or "unknown")
        self.response_latency_pill.setText(f"{result.latency_ms} ms")

        if result.ok:
            self.response_frame.setStyleSheet(
                f"QFrame#LiveResponseFrame {{ background-color: #111526; border: 1px solid {accent}; border-radius: 12px; }}"
            )
            self.response_backend_badge.setText(f"● {mode_name}")
            self.response_backend_badge.setStyleSheet(
                f"background-color: #1F2644; border: 1px solid {accent}; border-radius: 9px; "
                f"padding: 2px 9px; font-size: 11px; font-weight: 700; color: {secondary};"
            )
            if pushed_to_device:
                self.response_push_pill.setText("✦ Pushed to Lyra AMOLED")
                self.response_push_pill.setStyleSheet(
                    "font-size: 11px; font-weight: 700; color: #86EFAC; border: none; background: transparent;"
                )
            else:
                self.response_push_pill.setText("Device disconnected (local reply)")
                self.response_push_pill.setStyleSheet(
                    "font-size: 11px; font-weight: 600; color: #A5B0D6; border: none; background: transparent;"
                )
            self.response_box.setStyleSheet(
                "QTextEdit { background-color: #0B0E1A; border: 1px solid #1F2644; border-radius: 8px; "
                "padding: 6px 8px; font-size: 12px; color: #F4F6FF; }"
            )
            self.response_box.setPlainText(result.response_text or "(Empty response)")
            extra = f"  •  Task #{result.enqueued_task_id}" if result.enqueued_task_id else ""
            push_note = "  •  AMOLED updated" if pushed_to_device else ""
            self.route_result_label.setText(
                f"Executed on {mode_name} ({result.model_used}) in {result.latency_ms} ms{extra}{push_note}"
            )
            self.route_result_label.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {accent};")
        else:
            self.response_frame.setStyleSheet(
                "QFrame#LiveResponseFrame { background-color: #1A1020; border: 1px solid #EF4444; border-radius: 12px; }"
            )
            self.response_backend_badge.setText(f"⚠ {mode_name} ATTENTION")
            self.response_backend_badge.setStyleSheet(
                "background-color: rgba(239, 68, 68, 0.22); border: 1px solid #EF4444; border-radius: 9px; "
                "padding: 2px 9px; font-size: 11px; font-weight: 700; color: #FCA5A5;"
            )
            self.response_push_pill.setText("Needs Attention")
            self.response_push_pill.setStyleSheet(
                "font-size: 11px; font-weight: 700; color: #FCA5A5; border: none; background: transparent;"
            )
            self.response_box.setStyleSheet(
                "QTextEdit { background-color: #140B14; border: 1px solid #7F1D1D; border-radius: 8px; "
                "padding: 6px 8px; font-size: 12px; color: #FECACA; }"
            )
            err_msg = result.error or result.response_text or "Backend execution failed."
            self.response_box.setPlainText(err_msg)
            self.route_result_label.setText(f"Backend error ({mode_name}): {err_msg}")
            self.route_result_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #FCA5A5;")

    def update_availability(self, availability: dict[str, Any]) -> None:
        """Update all 6 live model & voice availability pills, graying out any unavailable tier."""
        ready_count = 0
        unavailable_count = 0
        for tier_key, default_label, accent, secondary in AVAILABILITY_TIERS:
            entry = availability.get(tier_key)
            if not isinstance(entry, dict):
                continue
            available = bool(entry.get("available", False))
            status = str(entry.get("status") or ("ready" if available else "offline"))
            cooldown_sec = int(entry.get("cooldown_sec") or 0)
            detail = str(entry.get("detail") or "")
            label_text = str(entry.get("label") or default_label)

            card = self.availability_cards[tier_key]
            t_lbl = self.availability_titles[tier_key]
            b_lbl = self.availability_badges[tier_key]
            eff = self._availability_opacity[tier_key]

            t_lbl.setText(label_text)
            if detail:
                card.setToolTip(detail)

            if available:
                ready_count += 1
                card.setProperty("unavailable", False)
                eff.setOpacity(1.0)
                card.setStyleSheet(
                    f"QFrame#AvailCard_{tier_key} {{ background-color: #111526; "
                    f"border: 1px solid {accent}; border-radius: 10px; }}"
                )
                t_lbl.setStyleSheet(
                    f"font-size: 11px; font-weight: 700; color: {secondary}; background: transparent; border: none;"
                )
                b_lbl.setText("● Ready")
                b_lbl.setStyleSheet(
                    "font-size: 11px; font-weight: 700; color: #86EFAC; background: transparent; border: none;"
                )
            else:
                unavailable_count += 1
                card.setProperty("unavailable", True)
                eff.setOpacity(0.55)
                card.setStyleSheet(
                    f"QFrame#AvailCard_{tier_key} {{ background-color: #0F1322; "
                    f"border: 1px dashed #3A4258; border-radius: 10px; }}"
                )
                t_lbl.setStyleSheet(
                    "font-size: 11px; font-weight: 600; color: #64748B; background: transparent; border: none;"
                )
                b_lbl.setText(format_unavailable_label(status, cooldown_sec=cooldown_sec))
                b_lbl.setStyleSheet(
                    "font-size: 11px; font-weight: 700; color: #94A3B8; background: transparent; border: none;"
                )

            # Mirror grayed-out card styling onto the top 3 backend summary cards
            top_card = self.backend_cards.get(tier_key)
            if top_card is not None:
                top_card.setProperty("unavailable", not available)
                if not available:
                    top_card.setStyleSheet(
                        f"QFrame#BackendCard_{tier_key} {{ background-color: #111526; "
                        f"border: 1px dashed #3A4258; border-radius: 14px; }}"
                    )
                else:
                    top_card.setStyleSheet("")

        if unavailable_count > 0:
            self.avail_summary_label.setText(
                f"{ready_count}/{len(AVAILABILITY_TIERS)} ready • {unavailable_count} unavailable (auto-cascade active)"
            )
            self.avail_summary_label.setStyleSheet("font-size: 11px; font-weight: 600; color: #FDE047;")
        else:
            self.avail_summary_label.setText(f"All {ready_count}/{len(AVAILABILITY_TIERS)} tiers ready")
            self.avail_summary_label.setStyleSheet("font-size: 11px; font-weight: 600; color: #86EFAC;")

    def update_budget_status(self, budget: dict[str, Any]) -> None:
        """Render live Monthly Spend Guard progress bar and status pill."""
        try:
            cap = max(0.01, float(budget.get("monthly_cap_usd") or self.selected_spend_cap()))
        except (TypeError, ValueError):
            cap = DEFAULT_MONTHLY_SPEND_CAP_USD
        try:
            spent = max(0.0, float(budget.get("estimated_month_usd") or 0.0))
        except (TypeError, ValueError):
            spent = 0.0
        calls = int(budget.get("month_calls") or 0)
        cap_reached = bool(budget.get("cap_reached") or spent >= cap)

        pct = min(100, int(round((spent / cap) * 100.0)))
        self.spend_progress_bar.setValue(pct)

        if cap_reached:
            self.spend_guard_label.setText(f"${spent:.2f} / ${cap:.2f} • Cap Hit")
            self.spend_guard_label.setStyleSheet(
                "background-color: rgba(239, 68, 68, 0.2); border: 1px solid #EF4444; "
                "border-radius: 11px; padding: 3px 10px; font-size: 11px; font-weight: 700; color: #FCA5A5;"
            )
            self.spend_progress_bar.setStyleSheet(
                "QProgressBar::chunk { border-radius: 5px; background: #EF4444; }"
            )
        elif pct >= 80:
            self.spend_guard_label.setText(f"${spent:.2f} / ${cap:.2f} ({calls} calls)")
            self.spend_guard_label.setStyleSheet(
                "background-color: rgba(245, 158, 11, 0.2); border: 1px solid #F59E0B; "
                "border-radius: 11px; padding: 3px 10px; font-size: 11px; font-weight: 700; color: #FDE047;"
            )
            self.spend_progress_bar.setStyleSheet(
                "QProgressBar::chunk { border-radius: 5px; background: #F59E0B; }"
            )
        else:
            calls_note = f" ({calls} calls)" if calls else ""
            self.spend_guard_label.setText(f"${spent:.2f} / ${cap:.2f} cap{calls_note}")
            self.spend_guard_label.setStyleSheet(
                "background-color: #1F2644; border: 1px solid #2A3256; "
                "border-radius: 11px; padding: 3px 10px; font-size: 11px; font-weight: 600; color: #86EFAC;"
            )
            self.spend_progress_bar.setStyleSheet("")

    def update_backend_status(self, info: dict) -> None:
        availability = derive_availability_from_backends(info)

        ollama = info.get("ollama", {})
        gemma_avail = availability.get("gemma", {})
        if gemma_avail.get("available"):
            self.ollama_status_lbl.setText("Reachable ●")
            self.ollama_status_lbl.setStyleSheet("font-size: 14px; font-weight: 700; color: #F4F6FF;")
        else:
            self.ollama_status_lbl.setText(
                format_unavailable_label(str(gemma_avail.get("status", "offline")), int(gemma_avail.get("cooldown_sec", 0)))
            )
            self.ollama_status_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #94A3B8;")
        self.ollama_detail_lbl.setText(str(ollama.get("detail", "")))

        gemma_models = [str(m).strip() for m in (ollama.get("gemma_models") or []) if str(m).strip()]
        if gemma_models:
            current = self.selected_ollama_model()
            ordered: list[str] = []
            for candidate in [DEFAULT_OLLAMA_MODEL, *gemma_models]:
                if candidate in gemma_models and candidate not in ordered:
                    ordered.append(candidate)
            if current and current not in ordered:
                ordered.append(current)
            self.ollama_model_combo.blockSignals(True)
            self.ollama_model_combo.clear()
            for model in ordered:
                self.ollama_model_combo.addItem(model, model)
            target = current if current in ordered else ordered[0]
            idx = self.ollama_model_combo.findData(target)
            if idx >= 0:
                self.ollama_model_combo.setCurrentIndex(idx)
            self.ollama_model_combo.blockSignals(False)

        gemini = info.get("gemini", {})
        gemini_avail = availability.get("gemini", {})
        if gemini_avail.get("available"):
            self.gemini_status_lbl.setText("Direct API ●")
            self.gemini_status_lbl.setStyleSheet("font-size: 14px; font-weight: 700; color: #F4F6FF;")
        else:
            self.gemini_status_lbl.setText(
                format_unavailable_label(str(gemini_avail.get("status", "unconfigured")), int(gemini_avail.get("cooldown_sec", 0)))
            )
            self.gemini_status_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #94A3B8;")
        self.gemini_detail_lbl.setText(str(gemini.get("detail", "")))

        ag = info.get("antigravity", {})
        ag_avail = availability.get("antigravity", {})
        if ag_avail.get("available", True):
            self.ag_status_lbl.setText("Live Harness ●" if ag.get("live_configured") else "Local Harness ●")
            self.ag_status_lbl.setStyleSheet("font-size: 14px; font-weight: 700; color: #F4F6FF;")
        else:
            self.ag_status_lbl.setText(
                format_unavailable_label(str(ag_avail.get("status", "offline")), int(ag_avail.get("cooldown_sec", 0)))
            )
            self.ag_status_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #94A3B8;")
        self.ag_detail_lbl.setText(str(ag.get("detail", "")))

        self.update_availability(availability)
        budget = info.get("budget")
        if isinstance(budget, dict):
            self.update_budget_status(budget)
        workspace = info.get("workspace")
        if isinstance(workspace, dict):
            self.update_workspace_status(workspace)

        remote = info.get("remote_bridge")
        if isinstance(remote, dict):
            ts_url = str(remote.get("tailscale_url") or "").strip()
            auth_on = bool(remote.get("auth_enabled"))
            if ts_url:
                host = ts_url.replace("https://", "").replace("http://", "")
                lock_tag = "🔒 Token" if auth_on else "Open"
                self.bridge_pill.setText(f"LAN + Tailscale ({host}) • {lock_tag}")
                self.bridge_pill.setToolTip(f"LAN: {self._bridge_url}\nTailscale Funnel: {ts_url}")
            else:
                self.bridge_pill.setText(f"lyra-bridge • {self._bridge_url}")

    def update_workspace_status(self, workspace: dict[str, Any]) -> None:
        """Render compact Google Workspace connector readiness (Calendar/Drive/Tasks/Gmail)."""
        cal_ok = bool(workspace.get("calendar_oauth") or workspace.get("gcalendar_available"))
        cal_count = int(workspace.get("calendar_count") or 0)
        drive_ok = bool(workspace.get("drive_oauth") or workspace.get("gdrive_available"))
        tasks_ok = bool(workspace.get("tasks_oauth") or workspace.get("gtasks_available"))
        gmail_ok = bool(workspace.get("gmail_oauth") or workspace.get("gmail_available"))

        cal_label = f"Calendar ({cal_count})" if (cal_ok and cal_count > 0) else "Calendar"
        parts = [
            f"{'●' if cal_ok else '○'} {cal_label}",
            f"{'●' if drive_ok else '○'} Drive",
            f"{'●' if tasks_ok else '○'} Tasks",
            f"{'●' if gmail_ok else '○'} {'Gmail' if gmail_ok else 'Gmail (Re-Auth)'}",
        ]
        self.workspace_status_label.setText("Connectors: " + "  •  ".join(parts))
        all_ready = cal_ok and drive_ok and tasks_ok and gmail_ok
        color = "#86EFAC" if all_ready else ("#C4B5FD" if (cal_ok or drive_ok or tasks_ok) else "#A5B0D6")
        self.workspace_status_label.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {color};")

    def show_route_decision(self, decision: RouteDecision) -> None:
        accent, _ = self._theme.mode_colors(decision.target_mode)
        extra = f"  •  Auto-queued as Task #{decision.enqueued_task_id}" if decision.enqueued_task_id else ""
        self.route_result_label.setText(
            f"Routed → {decision.suggested_backend} ({int(decision.confidence * 100)}% confidence) — {decision.rationale}{extra}"
        )
        self.route_result_label.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {accent};")

    def set_tasks(self, tasks: list[QueuedTask]) -> None:
        self.queue_table.setRowCount(len(tasks))
        self.queue_count_pill.setText(f"{len(tasks)} task{'s' if len(tasks) != 1 else ''}")
        for idx, task in enumerate(tasks):
            self.queue_table.setItem(idx, 0, QTableWidgetItem(str(task.id)))
            self.queue_table.setItem(idx, 1, QTableWidgetItem(task.title))
            status_item = QTableWidgetItem(task.status.upper())
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.queue_table.setItem(idx, 2, status_item)
            self.queue_table.setItem(idx, 3, QTableWidgetItem(task.conversation_id or "—"))
            self.queue_table.setItem(idx, 4, QTableWidgetItem(task.result_summary))
        if tasks:
            self.queue_table.selectRow(0)
