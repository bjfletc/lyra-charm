"""Wi-Fi Networks provisioning & management view over USB-C."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..protocol import MAX_WIFI_NETWORKS, WifiNetworkInfo
from ..theme import CosmicTheme


class WifiNetworksView(QWidget):
    """View, add, sync, and remove saved Wi-Fi networks stored in the Lyra Charm NVS."""

    refresh_requested = Signal()
    add_network_requested = Signal(str, str)
    remove_network_requested = Signal(str)

    def __init__(self, theme: CosmicTheme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(16)

        title = QLabel("Wi-Fi Networks")
        title.setProperty("role", "title")
        subtitle = QLabel("Manage saved 2.4 GHz Wi-Fi credentials on your Lyra Charm over USB-C.")
        subtitle.setProperty("role", "subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        columns = QHBoxLayout()
        columns.setSpacing(16)

        # Saved networks card
        list_card = QFrame()
        list_card.setProperty("card", True)
        list_layout = QVBoxLayout(list_card)
        list_layout.setContentsMargins(18, 16, 18, 16)
        list_layout.setSpacing(12)

        list_header = QHBoxLayout()
        list_title = QLabel("Saved Networks on Charm")
        list_title.setProperty("role", "sectionTitle")
        self.capacity_pill = QLabel(f"0 / {MAX_WIFI_NETWORKS} slots")
        self.capacity_pill.setProperty("pill", True)
        list_header.addWidget(list_title)
        list_header.addStretch()
        list_header.addWidget(self.capacity_pill)
        list_layout.addLayout(list_header)

        self.network_list = QListWidget()
        self.network_list.setMinimumHeight(260)
        list_layout.addWidget(self.network_list, stretch=1)

        list_actions = QHBoxLayout()
        self.refresh_btn = QPushButton("↻ Refresh from Charm")
        self.refresh_btn.clicked.connect(self.refresh_requested.emit)
        self.remove_btn = QPushButton("✕ Remove Selected")
        self.remove_btn.setProperty("variant", "danger")
        self.remove_btn.clicked.connect(self._on_remove_clicked)
        list_actions.addWidget(self.refresh_btn)
        list_actions.addStretch()
        list_actions.addWidget(self.remove_btn)
        list_layout.addLayout(list_actions)

        columns.addWidget(list_card, stretch=3)

        # Add network card
        add_card = QFrame()
        add_card.setProperty("card", True)
        add_layout = QVBoxLayout(add_card)
        add_layout.setContentsMargins(18, 16, 18, 16)
        add_layout.setSpacing(12)

        add_title = QLabel("Add & Sync Wi-Fi Network")
        add_title.setProperty("role", "sectionTitle")
        add_desc = QLabel("Credentials are pushed directly over USB-C into ESP32-S3 NVS storage.")
        add_desc.setProperty("role", "subtitle")
        add_desc.setWordWrap(True)
        add_layout.addWidget(add_title)
        add_layout.addWidget(add_desc)

        add_layout.addWidget(QLabel("Network Name (SSID)"))
        self.ssid_input = QLineEdit()
        self.ssid_input.setPlaceholderText("e.g. Home-5G or ArchLab-LAN")
        self.ssid_input.setMaxLength(32)
        add_layout.addWidget(self.ssid_input)

        add_layout.addWidget(QLabel("Password / WPA2-PSK"))
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Enter Wi-Fi passphrase")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setMaxLength(64)
        add_layout.addWidget(self.password_input)

        self.show_pw_check = QCheckBox("Show password")
        self.show_pw_check.toggled.connect(
            lambda checked: self.password_input.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        add_layout.addWidget(self.show_pw_check)

        self.add_btn = QPushButton("+  Save && Sync to Charm")
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.clicked.connect(self._on_add_clicked)
        add_layout.addWidget(self.add_btn)

        self.feedback_label = QLabel("")
        self.feedback_label.setProperty("role", "subtitle")
        self.feedback_label.setWordWrap(True)
        add_layout.addWidget(self.feedback_label)

        add_layout.addStretch()
        columns.addWidget(add_card, stretch=2)

        root.addLayout(columns, stretch=1)

    def _on_add_clicked(self) -> None:
        ssid = self.ssid_input.text().strip()
        password = self.password_input.text()
        if not ssid:
            self.set_feedback("Please enter a valid SSID.", ok=False)
            return
        self.add_network_requested.emit(ssid, password)

    def _on_remove_clicked(self) -> None:
        item = self.network_list.currentItem()
        if item is None:
            self.set_feedback("Select a saved network to remove.", ok=False)
            return
        ssid = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if ssid:
            self.remove_network_requested.emit(ssid)

    def set_networks(self, networks: list[WifiNetworkInfo]) -> None:
        self.network_list.clear()
        for net in networks:
            badge = "● Connected" if net.connected else "○ Saved"
            rssi_txt = f"   ({net.rssi} dBm)" if net.rssi is not None else ""
            item = QListWidgetItem(f"{net.ssid}    —    {badge}{rssi_txt}")
            item.setData(Qt.ItemDataRole.UserRole, net.ssid)
            self.network_list.addItem(item)
        self.capacity_pill.setText(f"{len(networks)} / {MAX_WIFI_NETWORKS} slots")
        if self.network_list.count() > 0:
            self.network_list.setCurrentRow(0)

    def clear_inputs(self) -> None:
        self.ssid_input.clear()
        self.password_input.clear()

    def set_feedback(self, message: str, ok: bool = True) -> None:
        color = "#86EFAC" if ok else "#FCA5A5"
        self.feedback_label.setText(message)
        self.feedback_label.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {color};")
