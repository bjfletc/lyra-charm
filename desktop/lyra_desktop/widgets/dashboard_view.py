"""Dashboard view: live Lyra avatar, 3-mode switcher, availability, voice timers, battery/power, and PiP card tester."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..protocol import DeviceStatus, VisualCardPayload
from ..theme import CosmicTheme
from .availability import (
    AVAILABILITY_TIERS,
    format_timer_remaining,
    format_unavailable_label,
)
from .avatar_ring import LyraAvatarRingWidget
from .battery_card import BatteryTelemetryCard

_MODE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("gemma", "Local Gemma", "Arch LAN • Private && Fast"),
    ("gemini", "Gemini 4 Helium", "Ursa Live • Cloud Multimodal"),
    ("antigravity", "Antigravity Harness", "Agentic Task Queue"),
)


class DashboardView(QWidget):
    """Primary dashboard overview for the connected Lyra Charm."""

    mode_requested = Signal(str)
    wake_requested = Signal()
    sleep_requested = Signal()
    reboot_requested = Signal()
    shutdown_requested = Signal()
    card_requested = Signal(object)  # VisualCardPayload
    dismiss_card_requested = Signal()

    def __init__(self, theme: CosmicTheme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._mode_buttons: dict[str, QPushButton] = {}
        self._mode_btn_opacity: dict[str, QGraphicsOpacityEffect] = {}
        self.availability_pills: dict[str, QLabel] = {}
        self._availability: dict[str, dict[str, Any]] = {}
        self._last_status = DeviceStatus()
        self._last_connected = False
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        container = QWidget()
        container.setObjectName("ScrollContent")
        root = QVBoxLayout(container)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(12)

        header_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Lyra Charm Dashboard")
        title.setProperty("role", "title")
        subtitle = QLabel("Live companion state, brain mode control, availability, voice timers & AMOLED PiP cards")
        subtitle.setProperty("role", "subtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header_row.addLayout(title_col)
        header_row.addStretch()
        root.addLayout(header_row)

        columns = QHBoxLayout()
        columns.setSpacing(14)

        # Left Hero Card: Live Avatar + Mode Switcher
        hero_card = QFrame()
        hero_card.setProperty("card", True)
        hero_card.setMinimumWidth(336)
        hero_card.setMaximumWidth(386)
        hero_layout = QVBoxLayout(hero_card)
        hero_layout.setContentsMargins(18, 16, 18, 16)
        hero_layout.setSpacing(12)

        hero_top = QHBoxLayout()
        self.device_name_label = QLabel("Lyra-Charm")
        self.device_name_label.setProperty("role", "sectionTitle")
        self.mode_pill = QLabel("Gemini AI Pro")
        self.mode_pill.setProperty("pill", True)
        hero_top.addWidget(self.device_name_label)
        hero_top.addStretch()
        hero_top.addWidget(self.mode_pill)
        hero_layout.addLayout(hero_top)

        self.avatar_widget = LyraAvatarRingWidget(self._theme)
        hero_layout.addWidget(self.avatar_widget, alignment=Qt.AlignmentFlag.AlignCenter)

        mode_heading = QLabel("ACTIVE BRAIN MODE")
        mode_heading.setProperty("role", "muted")
        mode_heading.setStyleSheet("letter-spacing: 1px; font-weight: 700;")
        hero_layout.addWidget(mode_heading)

        for mode_key, label_txt, sub_txt in _MODE_SPECS:
            btn = QPushButton(f"{label_txt}\n{sub_txt}")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(46)
            btn.setProperty("unavailable", False)
            eff = QGraphicsOpacityEffect(btn)
            eff.setOpacity(1.0)
            btn.setGraphicsEffect(eff)
            btn.clicked.connect(lambda _checked=False, m=mode_key: self.mode_requested.emit(m))
            self._mode_buttons[mode_key] = btn
            self._mode_btn_opacity[mode_key] = eff
            hero_layout.addWidget(btn)

        hero_layout.addStretch()
        columns.addWidget(hero_card)

        # Right Column: Telemetry + Availability & Voice Timers + Power Controls + Visual Card Tester
        right_col = QVBoxLayout()
        right_col.setSpacing(12)

        self.telemetry_card = BatteryTelemetryCard(self._theme)
        right_col.addWidget(self.telemetry_card)

        # Compact Live Model & Voice Availability Card (full width 3x2 grid — zero horizontal overflow)
        avail_card = QFrame()
        avail_card.setProperty("card", True)
        avail_layout = QVBoxLayout(avail_card)
        avail_layout.setContentsMargins(14, 10, 14, 10)
        avail_layout.setSpacing(6)

        avail_title = QLabel("Live Model & Voice Availability")
        avail_title.setProperty("role", "sectionTitle")
        avail_layout.addWidget(avail_title)

        pills_grid = QGridLayout()
        pills_grid.setHorizontalSpacing(6)
        pills_grid.setVerticalSpacing(6)
        for idx, (tier_key, label_txt, _accent, _secondary) in enumerate(AVAILABILITY_TIERS):
            pill = QLabel(f"● {label_txt}")
            pill.setProperty("unavailable", False)
            pill.setWordWrap(True)
            pill.setStyleSheet(
                "background-color: #111526; border: 1px solid #2A3256; border-radius: 9px; "
                "padding: 4px 8px; font-size: 10px; font-weight: 600; color: #A5B0D6;"
            )
            self.availability_pills[tier_key] = pill
            pills_grid.addWidget(pill, idx // 3, idx % 3)
        avail_layout.addLayout(pills_grid)
        right_col.addWidget(avail_card)

        # Active Voice Timers Card
        self.timers_card = QFrame()
        self.timers_card.setProperty("card", True)
        timers_layout = QVBoxLayout(self.timers_card)
        timers_layout.setContentsMargins(14, 10, 14, 10)
        timers_layout.setSpacing(6)

        timers_header = QHBoxLayout()
        timers_title = QLabel("Active Voice Timers")
        timers_title.setProperty("role", "sectionTitle")
        self.timers_count_pill = QLabel("0 active")
        self.timers_count_pill.setProperty("pill", True)
        timers_header.addWidget(timers_title)
        timers_header.addStretch()
        timers_header.addWidget(self.timers_count_pill)
        timers_layout.addLayout(timers_header)

        self.timers_list_label = QLabel("No active timers — hold BOOT and say 'Set a 5 minute timer'.")
        self.timers_list_label.setProperty("role", "subtitle")
        self.timers_list_label.setWordWrap(True)
        timers_layout.addWidget(self.timers_list_label)
        right_col.addWidget(self.timers_card)

        # Power & Sleep Controls Card
        power_card = QFrame()
        power_card.setProperty("card", True)
        power_layout = QVBoxLayout(power_card)
        power_layout.setContentsMargins(16, 12, 16, 12)
        power_layout.setSpacing(10)

        power_title = QLabel("Power & Dormant Control")
        power_title.setProperty("role", "sectionTitle")
        power_desc = QLabel(
            "Wake AMOLED display, trigger dormant sleep, reboot, or power off overnight to save battery."
        )
        power_desc.setProperty("role", "subtitle")
        power_desc.setWordWrap(True)
        power_layout.addWidget(power_title)
        power_layout.addWidget(power_desc)

        power_btns = QHBoxLayout()
        power_btns.setSpacing(10)
        self.wake_btn = QPushButton("☀ Wake Charm")
        self.wake_btn.setProperty("variant", "success")
        self.wake_btn.clicked.connect(self.wake_requested.emit)

        self.sleep_btn = QPushButton("🌙 Enter Sleep")
        self.sleep_btn.setProperty("variant", "warning")
        self.sleep_btn.clicked.connect(self.sleep_requested.emit)

        self.reboot_btn = QPushButton("↻ Reboot Device")
        self.reboot_btn.setProperty("variant", "danger")
        self.reboot_btn.clicked.connect(self.reboot_requested.emit)

        self.shutdown_btn = QPushButton("⏻ Shutdown")
        self.shutdown_btn.setProperty("variant", "danger")
        self.shutdown_btn.clicked.connect(self.shutdown_requested.emit)

        power_btns.addWidget(self.wake_btn)
        power_btns.addWidget(self.sleep_btn)
        power_btns.addWidget(self.reboot_btn)
        power_btns.addWidget(self.shutdown_btn)
        power_layout.addLayout(power_btns)
        right_col.addWidget(power_card)

        # Visual PiP Card Tester
        card_tester = QFrame()
        card_tester.setProperty("card", True)
        tester_layout = QVBoxLayout(card_tester)
        tester_layout.setContentsMargins(16, 12, 16, 12)
        tester_layout.setSpacing(10)

        tester_header = QHBoxLayout()
        tester_title = QLabel("AMOLED Visual Card Tester (PiP)")
        tester_title.setProperty("role", "sectionTitle")
        self.card_status_label = QLabel("Ready")
        self.card_status_label.setProperty("role", "accent")
        tester_header.addWidget(tester_title)
        tester_header.addStretch()
        tester_header.addWidget(self.card_status_label)
        tester_layout.addLayout(tester_header)

        tester_desc = QLabel("Send live picture-in-picture overlay cards directly to Lyra's 1.75\" round AMOLED display.")
        tester_desc.setProperty("role", "subtitle")
        tester_desc.setWordWrap(True)
        tester_layout.addWidget(tester_desc)

        card_grid = QGridLayout()
        card_grid.setSpacing(8)

        self.btn_card_inches = QPushButton("📏  12 in")
        self.btn_card_inches.setProperty("variant", "lavender")
        self.btn_card_inches.clicked.connect(
            lambda: self.card_requested.emit(
                VisualCardPayload("inches", "Quick Measure", "12 in", "30.48 cm • Visual Scale")
            )
        )

        self.btn_card_weather = QPushButton("🌙  Weather + Moon")
        self.btn_card_weather.setProperty("variant", "lavender")
        self.btn_card_weather.clicked.connect(
            lambda: self.card_requested.emit(
                VisualCardPayload("weather_moon", "Sky & Moon", "64°F • Clear", "Waxing Gibbous 78%")
            )
        )

        self.btn_card_starmap = QPushButton("✦  Star Map")
        self.btn_card_starmap.setProperty("variant", "lavender")
        self.btn_card_starmap.clicked.connect(
            lambda: self.card_requested.emit(
                VisualCardPayload("constellation", "Lyra Star Map", "Vega • α Lyr", "NE 68° • 25 ly")
            )
        )

        self.btn_card_dismiss = QPushButton("✕  Dismiss")
        self.btn_card_dismiss.clicked.connect(self.dismiss_card_requested.emit)

        card_grid.addWidget(self.btn_card_inches, 0, 0)
        card_grid.addWidget(self.btn_card_weather, 0, 1)
        card_grid.addWidget(self.btn_card_starmap, 1, 0)
        card_grid.addWidget(self.btn_card_dismiss, 1, 1)
        tester_layout.addLayout(card_grid)

        right_col.addWidget(card_tester)
        right_col.addStretch()

        columns.addLayout(right_col, stretch=1)
        root.addLayout(columns, stretch=1)

        scroll.setWidget(container)
        outer.addWidget(scroll)

    def _apply_mode_button_styles(self, status: DeviceStatus, connected: bool) -> None:
        spec_lookup = {key: (label, sub) for key, label, sub in _MODE_SPECS}
        for mode_key, btn in self._mode_buttons.items():
            btn.setEnabled(connected)
            label_txt, default_sub = spec_lookup[mode_key]
            avail_entry = self._availability.get(mode_key)
            is_unavailable = isinstance(avail_entry, dict) and not bool(avail_entry.get("available", True))

            if is_unavailable:
                reason = format_unavailable_label(
                    str(avail_entry.get("status", "offline")),
                    int(avail_entry.get("cooldown_sec", 0)),
                )
                btn.setText(f"{label_txt}\n{reason}")
                btn.setProperty("unavailable", True)
                self._mode_btn_opacity[mode_key].setOpacity(0.58)
                btn.setStyleSheet(
                    "QPushButton { text-align: left; padding: 8px 14px; border-radius: 12px; "
                    "background-color: #0F1322; border: 1px dashed #3A4258; color: #64748B; font-weight: 600; }"
                )
                continue

            btn.setText(f"{label_txt}\n{default_sub}")
            btn.setProperty("unavailable", False)
            self._mode_btn_opacity[mode_key].setOpacity(1.0)
            m_primary, _ = self._theme.mode_colors(mode_key)
            m_accent = status.colors.get(mode_key, m_primary)
            if connected and status.active_mode == mode_key:
                btn.setStyleSheet(
                    f"QPushButton {{ text-align: left; padding: 8px 14px; border-radius: 12px; "
                    f"background-color: #1F2644; border: 2px solid {m_accent}; color: #F4F6FF; font-weight: 700; }}"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { text-align: left; padding: 8px 14px; border-radius: 12px; "
                    "background-color: #111526; border: 1px solid #2A3256; color: #A5B0D6; font-weight: 600; }"
                    "QPushButton:hover { border-color: #C4B5FD; color: #F4F6FF; }"
                )

    def update_availability(self, availability: dict[str, Any]) -> None:
        """Update dashboard availability pills and gray out any unavailable mode button."""
        self._availability = dict(availability)
        for tier_key, default_label, accent, secondary in AVAILABILITY_TIERS:
            pill = self.availability_pills.get(tier_key)
            entry = availability.get(tier_key)
            if pill is None or not isinstance(entry, dict):
                continue
            available = bool(entry.get("available", False))
            status = str(entry.get("status") or ("ready" if available else "offline"))
            cooldown_sec = int(entry.get("cooldown_sec") or 0)
            label_txt = str(entry.get("label") or default_label)
            detail = str(entry.get("detail") or "")
            if detail:
                pill.setToolTip(detail)

            if available:
                pill.setProperty("unavailable", False)
                pill.setText(f"● {label_txt}")
                pill.setStyleSheet(
                    f"background-color: #111526; border: 1px solid {accent}; border-radius: 9px; "
                    f"padding: 4px 8px; font-size: 10px; font-weight: 700; color: {secondary};"
                )
            else:
                reason = format_unavailable_label(status, cooldown_sec=cooldown_sec)
                pill.setProperty("unavailable", True)
                pill.setText(f"○ {label_txt}\n{reason}")
                pill.setStyleSheet(
                    "background-color: #0E1220; border: 1px dashed #3A4258; border-radius: 9px; "
                    "padding: 4px 8px; font-size: 10px; font-weight: 600; color: #64748B;"
                )

        self._apply_mode_button_styles(self._last_status, self._last_connected)

    def update_timers(self, timers: list[dict[str, Any]]) -> None:
        """Display active voice timers from `GET /backends` -> `timers`."""
        active = [t for t in (timers or []) if isinstance(t, dict)]
        count = len(active)
        self.timers_count_pill.setText(f"{count} active")
        if count == 0:
            self.timers_count_pill.setStyleSheet(
                "background-color: #171C33; border: 1px solid #2A3256; border-radius: 11px; "
                "padding: 3px 10px; font-size: 11px; font-weight: 600; color: #A5B0D6;"
            )
            self.timers_list_label.setText("No active timers — hold BOOT and say 'Set a 5 minute timer'.")
            self.timers_list_label.setStyleSheet("font-size: 12px; color: #A5B0D6;")
            return

        self.timers_count_pill.setStyleSheet(
            "background-color: rgba(245, 158, 11, 0.2); border: 1px solid #F59E0B; border-radius: 11px; "
            "padding: 3px 10px; font-size: 11px; font-weight: 700; color: #FDE047;"
        )
        lines: list[str] = []
        for t in active[:4]:
            label = str(t.get("label") or t.get("name") or "Voice Timer").strip()
            rem = t.get("remaining_sec")
            if rem is None:
                rem = t.get("remaining_seconds", t.get("duration_sec", 0))
            rem_str = format_timer_remaining(float(rem or 0))
            lines.append(f"⏱  {label} — {rem_str} left")
        if count > 4:
            lines.append(f"+ {count - 4} more timer(s)")
        self.timers_list_label.setText("\n".join(lines))
        self.timers_list_label.setStyleSheet("font-size: 12px; font-weight: 600; color: #F4F6FF;")

    def update_status(
        self,
        status: DeviceStatus,
        connected: bool,
        active_card: dict[str, str] | None = None,
    ) -> None:
        self._last_status = status
        self._last_connected = connected
        self.device_name_label.setText(status.device_name if connected else "No Device")
        self.avatar_widget.set_state(
            mode=status.active_mode,
            sleeping=status.sleeping if connected else True,
            custom_colors=status.colors,
            active_card=active_card if connected else None,
        )
        self.telemetry_card.update_status(status, connected=connected)

        primary, _ = self._theme.mode_colors(status.active_mode)
        accent = status.colors.get(status.active_mode, primary)
        self.mode_pill.setText(self._theme.mode_label(status.active_mode) if connected else "Offline")
        self.mode_pill.setStyleSheet(
            f"background-color: #1F2644; border: 1px solid {accent}; border-radius: 11px; "
            f"padding: 3px 10px; font-size: 11px; font-weight: 700; color: {accent};"
        )

        self._apply_mode_button_styles(status, connected)

        for w in (
            self.wake_btn,
            self.sleep_btn,
            self.reboot_btn,
            self.shutdown_btn,
            self.btn_card_inches,
            self.btn_card_weather,
            self.btn_card_starmap,
            self.btn_card_dismiss,
        ):
            w.setEnabled(connected)

        if active_card:
            self.card_status_label.setText(f"Active: {active_card.get('title', 'Card')}")
        else:
            self.card_status_label.setText("No Active PiP")
