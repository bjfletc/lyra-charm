"""Battery telemetry and hardware health card widget."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from ..protocol import DeviceStatus
from ..theme import CosmicTheme


class BatteryTelemetryCard(QFrame):
    """Displays Battery %, Charging state, Voltage (mV / V), Firmware version, and Sleep status."""

    def __init__(self, theme: CosmicTheme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setProperty("card", True)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        header_row = QHBoxLayout()
        title = QLabel("Charm Telemetry & Power")
        title.setProperty("role", "sectionTitle")
        header_row.addWidget(title)
        header_row.addStretch()

        self.charging_pill = QLabel("On Battery")
        self.charging_pill.setProperty("pill", True)
        header_row.addWidget(self.charging_pill)
        layout.addLayout(header_row)

        # Battery row
        batt_row = QHBoxLayout()
        self.battery_pct_label = QLabel("94%")
        self.battery_pct_label.setStyleSheet("font-size: 28px; font-weight: 800; color: #F4F6FF;")
        batt_row.addWidget(self.battery_pct_label)

        volt_col = QVBoxLayout()
        volt_col.setSpacing(2)
        self.voltage_label = QLabel("4.12 V (4120 mV)")
        self.voltage_label.setProperty("role", "mono")
        self.power_ic_label = QLabel("AXP2101 PMU • LiPo Healthy")
        self.power_ic_label.setProperty("role", "muted")
        volt_col.addWidget(self.voltage_label)
        volt_col.addWidget(self.power_ic_label)
        batt_row.addLayout(volt_col)
        batt_row.addStretch()
        layout.addLayout(batt_row)

        self.battery_bar = QProgressBar()
        self.battery_bar.setRange(0, 100)
        self.battery_bar.setValue(94)
        self.battery_bar.setTextVisible(False)
        self.battery_bar.setFixedHeight(10)
        layout.addWidget(self.battery_bar)

        # Structured telemetry grid
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)

        self.firmware_value = self._metric_tile(grid, 0, 0, "Firmware", "0.1.0-lyra")
        self.sleep_value = self._metric_tile(grid, 0, 1, "Sleep / Dormant", "Awake (12s / 150s)")
        self.wifi_value = self._metric_tile(grid, 1, 0, "Wi-Fi Link", "Home-5G (-54 dBm)")
        self.audio_value = self._metric_tile(grid, 1, 1, "Audio Pipeline", "Mic & Speaker Ready")
        layout.addLayout(grid)

    def _metric_tile(self, grid: QGridLayout, row: int, col: int, label_text: str, initial: str) -> QLabel:
        tile = QFrame()
        tile.setProperty("cardElevated", True)
        vbox = QVBoxLayout(tile)
        vbox.setContentsMargins(12, 9, 12, 9)
        vbox.setSpacing(3)
        lbl = QLabel(label_text)
        lbl.setProperty("role", "muted")
        val = QLabel(initial)
        val.setStyleSheet("font-size: 13px; font-weight: 700; color: #F4F6FF;")
        vbox.addWidget(lbl)
        vbox.addWidget(val)
        grid.addWidget(tile, row, col)
        return val

    def update_status(self, status: DeviceStatus, connected: bool = True) -> None:
        if not connected:
            self.battery_pct_label.setText("--%")
            self.battery_bar.setValue(0)
            self.voltage_label.setText("0.00 V (0 mV)")
            self.charging_pill.setText("Offline")
            self.charging_pill.setStyleSheet(
                "background-color: #1F2644; border: 1px solid #2A3256; border-radius: 11px; "
                "padding: 3px 10px; font-size: 11px; font-weight: 700; color: #6E79A3;"
            )
            self.firmware_value.setText("Not Connected")
            self.sleep_value.setText("Unknown")
            self.wifi_value.setText("Disconnected")
            self.audio_value.setText("Unavailable")
            return

        pct = max(0, min(100, status.battery_pct))
        self.battery_pct_label.setText(f"{pct}%")
        self.battery_bar.setValue(pct)
        volts = status.voltage_mv / 1000.0
        self.voltage_label.setText(f"{volts:.2f} V ({status.voltage_mv} mV)")

        if status.charging:
            self.charging_pill.setText("Charging ⚡")
            self.charging_pill.setStyleSheet(
                "background-color: rgba(34, 197, 94, 0.18); border: 1px solid #22C55E; "
                "border-radius: 11px; padding: 3px 10px; font-size: 11px; font-weight: 700; color: #86EFAC;"
            )
        else:
            self.charging_pill.setText("On Battery")
            self.charging_pill.setStyleSheet(
                "background-color: rgba(196, 181, 253, 0.14); border: 1px solid #C4B5FD; "
                "border-radius: 11px; padding: 3px 10px; font-size: 11px; font-weight: 700; color: #C4B5FD;"
            )

        self.firmware_value.setText(status.firmware_version)

        if status.sleeping:
            self.sleep_value.setText(f"Dormant / Sleeping ({status.sleep_timeout_sec}s)")
            self.sleep_value.setStyleSheet("font-size: 13px; font-weight: 700; color: #FDE047;")
        else:
            self.sleep_value.setText(f"Awake ({status.idle_sec}s / {status.sleep_timeout_sec}s)")
            self.sleep_value.setStyleSheet("font-size: 13px; font-weight: 700; color: #2DD4BF;")

        if status.wifi_connected and status.active_ssid:
            self.wifi_value.setText(f"{status.active_ssid} ({status.rssi} dBm)")
        else:
            self.wifi_value.setText(f"Offline ({status.saved_wifi_count} saved)")

        audio_parts = []
        if status.mic_ready:
            audio_parts.append("Mic OK")
        if status.speaker_ready:
            audio_parts.append("Spk OK")
        self.audio_value.setText(" • ".join(audio_parts) if audio_parts else "Audio Standby")
