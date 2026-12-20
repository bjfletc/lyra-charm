"""Appearance customization, Quick Config Push over USB-C, and Firmware Flasher view."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..flasher import FirmwareFlasher
from ..protocol import VALID_FONT_STYLES, DeviceStatus, SettingsPayload, validate_hex_color
from ..theme import CosmicTheme


class AppearanceView(QWidget):
    """Configure mode aura hex colors, font style, brightness, sleep/card timeouts & flash firmware."""

    push_settings_requested = Signal(object)  # SettingsPayload
    flash_requested = Signal(str, bool)  # tool, dry_run

    def __init__(self, theme: CosmicTheme, flasher: FirmwareFlasher, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._flasher = flasher
        self._color_inputs: dict[str, QLineEdit] = {}
        self._color_swatches: dict[str, QLabel] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        container.setObjectName("ScrollContent")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(16)

        title = QLabel("Appearance & Quick Push")
        title.setProperty("role", "title")
        subtitle = QLabel("Customize Lyra's AMOLED mode auras, font style, brightness, sleep timers & flash ESP32-S3 firmware.")
        subtitle.setProperty("role", "subtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        top_grid = QHBoxLayout()
        top_grid.setSpacing(16)

        # Aura Colors Card
        colors_card = QFrame()
        colors_card.setProperty("card", True)
        colors_layout = QVBoxLayout(colors_card)
        colors_layout.setContentsMargins(18, 16, 18, 16)
        colors_layout.setSpacing(12)

        colors_title = QLabel("Mode Aura Ring Colors")
        colors_title.setProperty("role", "sectionTitle")
        colors_layout.addWidget(colors_title)

        color_rows = [
            ("gemma", "Local Gemma Aura", "#10B981"),
            ("gemini", "Gemini AI Pro Aura", "#4285F4"),
            ("antigravity", "Antigravity Harness Aura", "#F59E0B"),
        ]
        for key, label_txt, default_hex in color_rows:
            row = QHBoxLayout()
            row.setSpacing(10)
            swatch = QLabel()
            swatch.setFixedSize(26, 26)
            self._color_swatches[key] = swatch

            lbl = QLabel(label_txt)
            lbl.setMinimumWidth(165)

            edit = QLineEdit(default_hex)
            edit.setMaxLength(7)
            edit.setFixedWidth(96)
            edit.textChanged.connect(lambda txt, k=key: self._update_swatch(k, txt))
            self._color_inputs[key] = edit

            pick_btn = QPushButton("Pick")
            pick_btn.setFixedWidth(64)
            pick_btn.clicked.connect(lambda _checked=False, k=key: self._open_color_picker(k))

            row.addWidget(swatch)
            row.addWidget(lbl)
            row.addWidget(edit)
            row.addWidget(pick_btn)
            row.addStretch()
            colors_layout.addLayout(row)
            self._update_swatch(key, default_hex)

        colors_layout.addStretch()
        top_grid.addWidget(colors_card, stretch=1)

        # Display & Timers Card
        display_card = QFrame()
        display_card.setProperty("card", True)
        disp_layout = QVBoxLayout(display_card)
        disp_layout.setContentsMargins(18, 16, 18, 16)
        disp_layout.setSpacing(12)

        disp_title = QLabel("Display, Font & Sleep Timers")
        disp_title.setProperty("role", "sectionTitle")
        disp_layout.addWidget(disp_title)

        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(12)

        form.addWidget(QLabel("Font Style"), 0, 0)
        self.font_combo = QComboBox()
        for style in VALID_FONT_STYLES:
            self.font_combo.addItem(style.capitalize(), style)
        form.addWidget(self.font_combo, 0, 1)

        form.addWidget(QLabel("AMOLED Brightness"), 1, 0)
        bright_row = QHBoxLayout()
        self.brightness_slider = QSlider(Qt.Orientation.Horizontal)
        self.brightness_slider.setRange(5, 100)
        self.brightness_slider.setValue(85)
        self.brightness_value = QLabel("85%")
        self.brightness_value.setFixedWidth(40)
        self.brightness_slider.valueChanged.connect(lambda v: self.brightness_value.setText(f"{v}%"))
        bright_row.addWidget(self.brightness_slider)
        bright_row.addWidget(self.brightness_value)
        form.addLayout(bright_row, 1, 1)

        form.addWidget(QLabel("Auto-Sleep Timeout (sec)"), 2, 0)
        self.sleep_spin = QSpinBox()
        self.sleep_spin.setRange(30, 900)
        self.sleep_spin.setSingleStep(15)
        self.sleep_spin.setValue(150)
        self.sleep_spin.setSuffix(" s  (2.5 min default)")
        form.addWidget(self.sleep_spin, 2, 1)

        form.addWidget(QLabel("PiP Card Timeout (sec)"), 3, 0)
        self.card_timeout_spin = QSpinBox()
        self.card_timeout_spin.setRange(2, 60)
        self.card_timeout_spin.setValue(8)
        self.card_timeout_spin.setSuffix(" s")
        form.addWidget(self.card_timeout_spin, 3, 1)

        disp_layout.addLayout(form)
        disp_layout.addStretch()
        top_grid.addWidget(display_card, stretch=1)

        layout.addLayout(top_grid)

        # Quick Push Action Bar
        push_bar = QFrame()
        push_bar.setProperty("cardElevated", True)
        push_layout = QHBoxLayout(push_bar)
        push_layout.setContentsMargins(18, 12, 18, 12)
        self.push_status_label = QLabel("Ready to sync appearance & sleep config to Lyra Charm over USB-C.")
        self.push_status_label.setProperty("role", "subtitle")
        self.reset_btn = QPushButton("Reset Cosmic Defaults")
        self.reset_btn.clicked.connect(self.reset_defaults)
        self.push_btn = QPushButton("✦  Push Quick Config to Device")
        self.push_btn.setProperty("variant", "primary")
        self.push_btn.clicked.connect(self._emit_push)

        push_layout.addWidget(self.push_status_label, stretch=1)
        push_layout.addWidget(self.reset_btn)
        push_layout.addWidget(self.push_btn)
        layout.addWidget(push_bar)

        # Firmware Flasher Panel
        flash_card = QFrame()
        flash_card.setProperty("card", True)
        flash_layout = QVBoxLayout(flash_card)
        flash_layout.setContentsMargins(18, 16, 18, 16)
        flash_layout.setSpacing(10)

        flash_top = QHBoxLayout()
        flash_title = QLabel("ESP32-S3 Firmware Flasher (PlatformIO / esptool)")
        flash_title.setProperty("role", "sectionTitle")
        hw_pill = QLabel("Waveshare ESP32-S3-Touch-AMOLED-1.75-B")
        hw_pill.setProperty("pill", True)
        flash_top.addWidget(flash_title)
        flash_top.addStretch()
        flash_top.addWidget(hw_pill)
        flash_layout.addLayout(flash_top)

        tools = self._flasher.detect_tools()
        tools_summary = (
            f"PlatformIO: {'Detected' if tools['pio'] else 'Not in PATH'}   •   "
            f"esptool: {'Detected' if tools['esptool'] else 'Not in PATH'}"
        )
        self.flash_tools_label = QLabel(tools_summary)
        self.flash_tools_label.setProperty("role", "mono")
        flash_layout.addWidget(self.flash_tools_label)

        flash_controls = QHBoxLayout()
        self.flash_tool_combo = QComboBox()
        self.flash_tool_combo.addItem("PlatformIO (pio run -t upload)", "platformio")
        self.flash_tool_combo.addItem("esptool.py (write_flash 0x10000)", "esptool")
        self.dry_run_check = QCheckBox("Dry-Run Only (safe preview)")
        self.dry_run_check.setChecked(True)
        self.flash_btn = QPushButton("⚡ Run Firmware Flash")
        self.flash_btn.setProperty("variant", "lavender")
        self.flash_btn.clicked.connect(self._emit_flash)

        flash_controls.addWidget(self.flash_tool_combo, stretch=1)
        flash_controls.addWidget(self.dry_run_check)
        flash_controls.addWidget(self.flash_btn)
        flash_layout.addLayout(flash_controls)

        self.flash_output = QPlainTextEdit()
        self.flash_output.setReadOnly(True)
        self.flash_output.setMaximumHeight(96)
        self.flash_output.setPlaceholderText("Firmware flash command preview and output will appear here...")
        flash_layout.addWidget(self.flash_output)

        layout.addWidget(flash_card)
        layout.addStretch()

        scroll.setWidget(container)
        outer.addWidget(scroll)

    def _update_swatch(self, key: str, hex_text: str) -> None:
        swatch = self._color_swatches[key]
        color = QColor(hex_text.strip())
        if color.isValid() and len(hex_text.strip()) == 7:
            swatch.setStyleSheet(
                f"background-color: {color.name()}; border: 2px solid #F4F6FF; border-radius: 13px;"
            )
        else:
            swatch.setStyleSheet("background-color: #111526; border: 2px dashed #EF4444; border-radius: 13px;")

    def _open_color_picker(self, key: str) -> None:
        current = QColor(self._color_inputs[key].text().strip())
        chosen = QColorDialog.getColor(current if current.isValid() else QColor("#4285F4"), self, f"Select {key.title()} Aura Color")
        if chosen.isValid():
            self._color_inputs[key].setText(chosen.name().upper())

    def reset_defaults(self) -> None:
        self._color_inputs["gemma"].setText("#10B981")
        self._color_inputs["gemini"].setText("#4285F4")
        self._color_inputs["antigravity"].setText("#F59E0B")
        self.font_combo.setCurrentIndex(0)
        self.brightness_slider.setValue(85)
        self.sleep_spin.setValue(150)
        self.card_timeout_spin.setValue(8)
        self.push_status_label.setText("Restored Cosmic Lyra defaults (click Push to sync).")

    def load_from_status(self, status: DeviceStatus) -> None:
        self._color_inputs["gemma"].setText(status.colors.get("gemma", "#10B981"))
        self._color_inputs["gemini"].setText(status.colors.get("gemini", "#4285F4"))
        self._color_inputs["antigravity"].setText(status.colors.get("antigravity", "#F59E0B"))
        idx = self.font_combo.findData(status.font_style)
        if idx >= 0:
            self.font_combo.setCurrentIndex(idx)
        self.brightness_slider.setValue(status.brightness_pct)
        self.sleep_spin.setValue(status.sleep_timeout_sec)
        self.card_timeout_spin.setValue(status.card_timeout_sec)

    def build_settings_payload(self) -> SettingsPayload:
        return SettingsPayload(
            sleep_timeout_sec=self.sleep_spin.value(),
            card_timeout_sec=self.card_timeout_spin.value(),
            brightness_pct=self.brightness_slider.value(),
            font_style=str(self.font_combo.currentData()),
            color_gemma=validate_hex_color(self._color_inputs["gemma"].text()),
            color_gemini=validate_hex_color(self._color_inputs["gemini"].text()),
            color_antigravity=validate_hex_color(self._color_inputs["antigravity"].text()),
        )

    def _emit_push(self) -> None:
        try:
            payload = self.build_settings_payload()
        except Exception as exc:
            self.set_push_feedback(f"Validation error: {exc}", ok=False)
            return
        self.push_settings_requested.emit(payload)

    def _emit_flash(self) -> None:
        tool = str(self.flash_tool_combo.currentData())
        dry_run = self.dry_run_check.isChecked()
        self.flash_requested.emit(tool, dry_run)

    def set_push_feedback(self, message: str, ok: bool = True) -> None:
        color = "#86EFAC" if ok else "#FCA5A5"
        self.push_status_label.setText(message)
        self.push_status_label.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {color};")

    def set_flash_output(self, text: str) -> None:
        self.flash_output.setPlainText(text)
