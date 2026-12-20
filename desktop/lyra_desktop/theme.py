"""Dynamic Cosmic Lyra theme loader and PySide6 QSS generator."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .paths import THEME_PATH


@dataclass(frozen=True)
class CosmicTheme:
    name: str
    version: str
    palette: dict[str, str]
    radii: dict[str, int]
    spacing: dict[str, int]
    typography: dict[str, str]

    def color(self, key: str, fallback: str = "#F4F6FF") -> str:
        return self.palette.get(key, fallback)

    def mode_colors(self, mode: str) -> tuple[str, str]:
        normalized = mode.lower().strip()
        if normalized == "gemma":
            return (
                self.color("mode_gemma_primary", "#10B981"),
                self.color("mode_gemma_secondary", "#2DD4BF"),
            )
        if normalized == "antigravity":
            return (
                self.color("mode_antigravity_primary", "#F59E0B"),
                self.color("mode_antigravity_secondary", "#EC4899"),
            )
        return (
            self.color("mode_gemini_primary", "#4285F4"),
            self.color("mode_gemini_secondary", "#A855F7"),
        )

    def mode_label(self, mode: str) -> str:
        return {
            "gemma": "Local Gemma",
            "gemini": "Gemini AI Pro",
            "antigravity": "Antigravity Harness",
        }.get(mode.lower().strip(), "Gemini AI Pro")


def load_theme(path: Path | None = None) -> CosmicTheme:
    theme_file = path or THEME_PATH
    with theme_file.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    return CosmicTheme(
        name=raw["name"],
        version=raw["version"],
        palette=dict(raw["palette"]),
        radii={k: int(v) for k, v in raw["radii"].items()},
        spacing={k: int(v) for k, v in raw["spacing"].items()},
        typography=dict(raw["typography"]),
    )


def build_stylesheet(theme: CosmicTheme) -> str:
    p = theme.palette
    r = theme.radii
    font_display = theme.typography.get("display", "Inter, Segoe UI, Roboto, sans-serif")
    font_mono = theme.typography.get("mono", "JetBrains Mono, Fira Code, monospace")

    return f"""
    QMainWindow, QWidget#RootWindow {{
        background-color: {p['bg_deep']};
        color: {p['text_primary']};
        font-family: {font_display};
        font-size: 13px;
    }}

    QWidget {{
        color: {p['text_primary']};
        font-family: {font_display};
    }}

    QFrame#NavRail {{
        background-color: {p['bg_surface']};
        border-right: 1px solid {p['border_subtle']};
    }}

    QFrame#TopBar {{
        background-color: {p['bg_surface']};
        border-bottom: 1px solid {p['border_subtle']};
    }}

    QFrame[card="true"] {{
        background-color: {p['bg_card']};
        border: 1px solid {p['border_subtle']};
        border-radius: {r['card']}px;
    }}

    QFrame[cardElevated="true"] {{
        background-color: {p['bg_card_elevated']};
        border: 1px solid {p['border_subtle']};
        border-radius: {r['card']}px;
    }}

    QLabel[role="title"] {{
        font-size: 20px;
        font-weight: 700;
        color: {p['text_primary']};
        background: transparent;
    }}

    QLabel[role="sectionTitle"] {{
        font-size: 15px;
        font-weight: 700;
        color: {p['text_primary']};
        background: transparent;
    }}

    QLabel[role="subtitle"] {{
        font-size: 12px;
        color: {p['text_secondary']};
        background: transparent;
    }}

    QLabel[role="muted"] {{
        font-size: 11px;
        color: {p['text_muted']};
        background: transparent;
    }}

    QLabel[role="accent"] {{
        color: {p['lyra_lavender']};
        font-weight: 600;
        background: transparent;
    }}

    QLabel[role="mono"] {{
        font-family: {font_mono};
        font-size: 12px;
        color: {p['text_secondary']};
        background: transparent;
    }}

    QLabel[pill="true"] {{
        background-color: {p['bg_card_elevated']};
        border: 1px solid {p['border_subtle']};
        border-radius: 11px;
        padding: 3px 10px;
        font-size: 11px;
        font-weight: 600;
        color: {p['text_primary']};
    }}

    QPushButton {{
        background-color: {p['bg_card_elevated']};
        color: {p['text_primary']};
        border: 1px solid {p['border_subtle']};
        border-radius: {r['button']}px;
        padding: 8px 14px;
        font-weight: 600;
    }}

    QPushButton:hover {{
        background-color: #273056;
        border-color: {p['lyra_lavender']};
    }}

    QPushButton:pressed {{
        background-color: {p['bg_surface']};
    }}

    QPushButton:disabled {{
        color: {p['text_muted']};
        background-color: {p['bg_surface']};
        border-color: {p['border_subtle']};
    }}

    QPushButton[variant="primary"] {{
        background-color: {p['mode_gemini_primary']};
        border: 1px solid {p['lyra_lavender']};
        color: #FFFFFF;
    }}

    QPushButton[variant="primary"]:hover {{
        background-color: #5593F8;
    }}

    QPushButton[variant="lavender"] {{
        background-color: rgba(196, 181, 253, 0.16);
        border: 1px solid {p['lyra_lavender']};
        color: {p['lyra_lavender']};
    }}

    QPushButton[variant="lavender"]:hover {{
        background-color: rgba(196, 181, 253, 0.28);
    }}

    QPushButton[variant="success"] {{
        background-color: rgba(16, 185, 129, 0.16);
        border: 1px solid {p['mode_gemma_primary']};
        color: {p['mode_gemma_secondary']};
    }}

    QPushButton[variant="success"]:hover {{
        background-color: rgba(16, 185, 129, 0.28);
    }}

    QPushButton[variant="warning"] {{
        background-color: rgba(245, 158, 11, 0.16);
        border: 1px solid {p['status_warning']};
        color: {p['lyra_gold']};
    }}

    QPushButton[variant="warning"]:hover {{
        background-color: rgba(245, 158, 11, 0.28);
    }}

    QPushButton[variant="danger"] {{
        background-color: rgba(239, 68, 68, 0.16);
        border: 1px solid {p['status_danger']};
        color: #FCA5A5;
    }}

    QPushButton[variant="danger"]:hover {{
        background-color: rgba(239, 68, 68, 0.28);
    }}

    QPushButton[navButton="true"] {{
        text-align: left;
        padding: 11px 14px;
        border-radius: 12px;
        border: 1px solid transparent;
        background-color: transparent;
        color: {p['text_secondary']};
        font-size: 13px;
        font-weight: 600;
    }}

    QPushButton[navButton="true"]:hover {{
        background-color: {p['bg_card']};
        color: {p['text_primary']};
    }}

    QPushButton[navButton="true"][active="true"] {{
        background-color: {p['bg_card_elevated']};
        border: 1px solid {p['lyra_lavender']};
        color: {p['text_primary']};
    }}

    QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{
        background-color: {p['bg_surface']};
        color: {p['text_primary']};
        border: 1px solid {p['border_subtle']};
        border-radius: {r['input']}px;
        padding: 7px 10px;
        selection-background-color: {p['border_focus']};
    }}

    QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{
        border: 1px solid {p['lyra_lavender']};
    }}

    QComboBox::drop-down {{
        border: none;
        width: 24px;
    }}

    QComboBox QAbstractItemView {{
        background-color: {p['bg_card']};
        color: {p['text_primary']};
        border: 1px solid {p['border_subtle']};
        selection-background-color: {p['bg_card_elevated']};
    }}

    QSlider::groove:horizontal {{
        height: 6px;
        background: {p['bg_surface']};
        border-radius: 3px;
        border: 1px solid {p['border_subtle']};
    }}

    QSlider::sub-page:horizontal {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
            stop:0 {p['mode_gemini_primary']}, stop:1 {p['lyra_lavender']});
        border-radius: 3px;
    }}

    QSlider::handle:horizontal {{
        background: {p['lyra_lavender']};
        border: 2px solid {p['bg_deep']};
        width: 16px;
        height: 16px;
        margin: -6px 0;
        border-radius: 8px;
    }}

    QProgressBar {{
        background-color: {p['bg_surface']};
        border: 1px solid {p['border_subtle']};
        border-radius: 7px;
        text-align: center;
        color: {p['text_primary']};
        font-weight: 700;
        font-size: 11px;
        min-height: 14px;
    }}

    QProgressBar::chunk {{
        border-radius: 6px;
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
            stop:0 {p['mode_gemma_primary']}, stop:1 {p['mode_gemma_secondary']});
    }}

    QListWidget, QTableWidget {{
        background-color: {p['bg_surface']};
        border: 1px solid {p['border_subtle']};
        border-radius: 12px;
        padding: 4px;
        outline: none;
    }}

    QListWidget::item {{
        padding: 8px 10px;
        border-radius: 8px;
    }}

    QListWidget::item:selected {{
        background-color: {p['bg_card_elevated']};
        border: 1px solid {p['lyra_lavender']};
    }}

    QHeaderView::section {{
        background-color: {p['bg_card']};
        color: {p['text_secondary']};
        padding: 6px 8px;
        border: none;
        border-bottom: 1px solid {p['border_subtle']};
        font-weight: 600;
    }}

    QScrollArea, QWidget#ScrollContent {{
        border: none;
        background-color: {p['bg_deep']};
    }}

    QTableWidget::item {{
        padding: 6px 8px;
        border-bottom: 1px solid {p['border_subtle']};
    }}

    QTableWidget::item:selected {{
        background-color: {p['bg_card_elevated']};
        color: {p['lyra_lavender']};
    }}

    QScrollBar:vertical {{
        background: {p['bg_deep']};
        width: 8px;
        margin: 2px;
        border-radius: 4px;
    }}

    QScrollBar::handle:vertical {{
        background: {p['border_subtle']};
        min-height: 24px;
        border-radius: 4px;
    }}

    QScrollBar::handle:vertical:hover {{
        background: {p['lyra_lavender']};
    }}

    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}

    QCheckBox {{
        spacing: 8px;
        color: {p['text_primary']};
        font-weight: 600;
    }}

    QCheckBox::indicator {{
        width: 18px;
        height: 18px;
        border-radius: 5px;
        border: 1px solid {p['border_subtle']};
        background-color: {p['bg_surface']};
    }}

    QCheckBox::indicator:checked {{
        background-color: {p['mode_gemini_primary']};
        border-color: {p['lyra_lavender']};
    }}
    """
