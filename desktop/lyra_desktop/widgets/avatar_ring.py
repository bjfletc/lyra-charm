"""Circular cropped Lyra avatar with glowing mode aura ring and AMOLED PiP preview."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from ..paths import AVATAR_PATHS
from ..theme import CosmicTheme


class LyraAvatarRingWidget(QWidget):
    """Renders the circular Lyra avatar with a glowing radial/conical mode aura ring."""

    def __init__(self, theme: CosmicTheme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._mode = "gemini"
        self._sleeping = False
        self._custom_colors: dict[str, str] = {}
        self._active_card: dict[str, str] | None = None
        self._pixmaps: dict[str, QPixmap] = {}
        self.setMinimumSize(230, 230)
        self.setMaximumSize(260, 260)
        self._load_avatars()

    def _load_avatars(self) -> None:
        for mode, path in AVATAR_PATHS.items():
            if path.exists():
                self._pixmaps[mode] = QPixmap(str(path))

    @property
    def active_mode(self) -> str:
        return self._mode

    @property
    def is_sleeping(self) -> bool:
        return self._sleeping

    def set_state(
        self,
        mode: str,
        sleeping: bool = False,
        custom_colors: dict[str, str] | None = None,
        active_card: dict[str, str] | None = None,
    ) -> None:
        self._mode = mode if mode in ("gemma", "gemini", "antigravity") else "gemini"
        self._sleeping = sleeping
        if custom_colors:
            self._custom_colors = dict(custom_colors)
        self._active_card = dict(active_card) if active_card else None
        self.update()

    def _resolve_aura_colors(self) -> tuple[QColor, QColor]:
        default_primary, default_secondary = self._theme.mode_colors(self._mode)
        primary_hex = self._custom_colors.get(self._mode, default_primary)
        c1 = QColor(primary_hex)
        if not c1.isValid():
            c1 = QColor(default_primary)
        c2 = QColor(default_secondary)
        return c1, c2

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        side = min(self.width(), self.height())
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        center = QPointF(cx, cy)

        c1, c2 = self._resolve_aura_colors()
        if self._sleeping:
            c1 = c1.darker(220)
            c2 = QColor(self._theme.color("text_muted", "#6E79A3")).darker(140)

        # Outer soft cosmic radial glow
        glow_radius = side * 0.49
        glow = QRadialGradient(center, glow_radius)
        glow_core = QColor(c1)
        glow_core.setAlpha(120 if not self._sleeping else 45)
        glow_mid = QColor(c2)
        glow_mid.setAlpha(65 if not self._sleeping else 20)
        glow_edge = QColor(c2)
        glow_edge.setAlpha(0)
        glow.setColorAt(0.58, glow_core)
        glow.setColorAt(0.80, glow_mid)
        glow.setColorAt(1.0, glow_edge)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(glow))
        painter.drawEllipse(center, glow_radius, glow_radius)

        # Conical aura ring border
        ring_radius = side * 0.39
        conical = QConicalGradient(center, 45.0)
        conical.setColorAt(0.0, c1)
        conical.setColorAt(0.45, c2)
        conical.setColorAt(0.75, QColor(self._theme.color("lyra_lavender", "#C4B5FD")))
        conical.setColorAt(1.0, c1)
        ring_pen = QPen(QBrush(conical), 5.0)
        painter.setPen(ring_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, ring_radius, ring_radius)

        # Inner dark AMOLED bezel
        avatar_radius = ring_radius - 5.0
        avatar_rect = QRectF(
            cx - avatar_radius,
            cy - avatar_radius,
            avatar_radius * 2.0,
            avatar_radius * 2.0,
        )
        painter.setPen(QPen(QColor("#090B14"), 3.0))
        painter.setBrush(QColor("#090B14"))
        painter.drawEllipse(avatar_rect)

        # Circular clipped Lyra avatar pixmap
        clip_path = QPainterPath()
        clip_path.addEllipse(avatar_rect)
        painter.save()
        painter.setClipPath(clip_path)

        pixmap = self._pixmaps.get(self._mode)
        if pixmap and not pixmap.isNull():
            scaled = pixmap.scaled(
                int(avatar_rect.width()),
                int(avatar_rect.height()),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            px = avatar_rect.x() + (avatar_rect.width() - scaled.width()) / 2.0
            py = avatar_rect.y() + (avatar_rect.height() - scaled.height()) / 2.0
            painter.drawPixmap(int(px), int(py), scaled)

        if self._sleeping:
            painter.fillRect(avatar_rect, QColor(9, 11, 20, 145))
            pill_rect = QRectF(cx - 56, cy - 14, 112, 28)
            painter.setPen(QPen(QColor("#6E79A3"), 1.2))
            painter.setBrush(QColor(17, 21, 38, 225))
            painter.drawRoundedRect(pill_rect, 14, 14)
            painter.setPen(QColor("#C4B5FD"))
            font = QFont()
            font.setBold(True)
            font.setPointSize(9)
            painter.setFont(font)
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, "DORMANT")
        elif self._active_card:
            # Render crisp PiP visual card overlay at lower third of round AMOLED
            pip_rect = QRectF(cx - avatar_radius * 0.78, cy + avatar_radius * 0.14, avatar_radius * 1.56, avatar_radius * 0.62)
            painter.setPen(QPen(c1, 1.5))
            painter.setBrush(QColor(17, 21, 38, 232))
            painter.drawRoundedRect(pip_rect, 12, 12)

            title_font = QFont()
            title_font.setPointSize(7)
            title_font.setBold(True)
            painter.setFont(title_font)
            painter.setPen(QColor("#C4B5FD"))
            painter.drawText(
                QRectF(pip_rect.x() + 6, pip_rect.y() + 4, pip_rect.width() - 12, 14),
                Qt.AlignmentFlag.AlignCenter,
                self._active_card.get("title", "").upper(),
            )

            head_font = QFont()
            head_font.setPointSize(11)
            head_font.setBold(True)
            painter.setFont(head_font)
            painter.setPen(QColor("#F4F6FF"))
            painter.drawText(
                QRectF(pip_rect.x() + 6, pip_rect.y() + 17, pip_rect.width() - 12, 20),
                Qt.AlignmentFlag.AlignCenter,
                self._active_card.get("headline", ""),
            )

            sub_font = QFont()
            sub_font.setPointSize(7)
            painter.setFont(sub_font)
            painter.setPen(QColor("#A5B0D6"))
            painter.drawText(
                QRectF(pip_rect.x() + 6, pip_rect.y() + 36, pip_rect.width() - 12, 14),
                Qt.AlignmentFlag.AlignCenter,
                self._active_card.get("subtitle", ""),
            )

        painter.restore()
        painter.end()
