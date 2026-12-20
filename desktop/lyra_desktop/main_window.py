"""Main window for Lyra Charm Manager with left navigation rail, USB-C connection bar, and stacked views."""

from __future__ import annotations

import inspect
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import __app_name__, __version__
from .bridge import (
    AntigravityDispatcher,
    AntigravityQueueStore,
    BackendExecutor,
    EmbeddedBridgeServer,
    QueryExecutionResult,
    RouteDecision,
    SmartIntentRouter,
    create_bridge_app,
    probe_backends,
)
from .flasher import FirmwareFlasher
from .logging_setup import InMemoryLogHandler, get_memory_log_handler, log_event
from .paths import APP_ICON_PATH, DEFAULT_LOG_FILE
from .protocol import DeviceStatus, SettingsPayload, VisualCardPayload
from .secrets_store import LocalConfigStore
from .theme import CosmicTheme, build_stylesheet, load_theme
from .transport import (
    LyraTransport,
    UsbSerialTransport,
    auto_detect_default_port,
    scan_usb_ports,
)
from .widgets.appearance_view import AppearanceView
from .widgets.availability import (
    DEFAULT_HOME_CITY,
    DEFAULT_MONTHLY_SPEND_CAP_USD,
    derive_availability_from_backends,
)
from .widgets.dashboard_view import DashboardView
from .widgets.diagnostics_view import DiagnosticsView
from .widgets.router_view import RouterQueueView
from .widgets.wifi_view import WifiNetworksView


class _QueryWorkerThread(QThread):
    """Runs live AI backend queries off the PySide6 UI thread."""

    result_ready = Signal(object)  # QueryExecutionResult

    def __init__(
        self,
        executor: BackendExecutor,
        prompt: str,
        preferred_mode: str | None,
        ollama_model: str | None,
        gemini_model: str | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._executor = executor
        self._prompt = prompt
        self._preferred_mode = preferred_mode
        self._ollama_model = ollama_model
        self._gemini_model = gemini_model

    def run(self) -> None:
        try:
            result = self._executor.execute(
                self._prompt,
                preferred_mode=self._preferred_mode,
                ollama_model=self._ollama_model,
                gemini_model=self._gemini_model,
            )
        except Exception as exc:
            result = QueryExecutionResult(
                prompt=self._prompt,
                target_mode=self._preferred_mode or "gemini",
                model_used=self._gemini_model or self._ollama_model or "unknown",
                response_text="",
                card_title="LYRA ERROR",
                card_headline="Backend Error",
                card_subtitle=str(exc)[:24],
                latency_ms=0,
                ok=False,
                error=str(exc),
            )
        self.result_ready.emit(result)


class LyraMainWindow(QMainWindow):
    """Cosmic Lyra unified native Arch Linux desktop application window."""

    def __init__(
        self,
        theme: CosmicTheme | None = None,
        queue_store: AntigravityQueueStore | None = None,
        dispatcher: AntigravityDispatcher | None = None,
        config_store: LocalConfigStore | None = None,
        executor: BackendExecutor | None = None,
        transport: LyraTransport | None = None,
        log_handler: InMemoryLogHandler | None = None,
        log_file: Path | None = None,
        start_bridge_server: bool = False,
        auto_connect_mock: bool = True,
        probe_on_start: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.theme = theme or load_theme()
        self.log_handler = log_handler or get_memory_log_handler()
        self.log_file = log_file or DEFAULT_LOG_FILE
        self.queue_store = queue_store or AntigravityQueueStore()
        self.router = SmartIntentRouter()
        self.dispatcher = dispatcher or AntigravityDispatcher()
        self.config_store = config_store or LocalConfigStore()
        self.executor = executor or BackendExecutor(
            self.queue_store,
            self.router,
            self.dispatcher,
            config_store=self.config_store,
        )
        self.flasher = FirmwareFlasher()
        self._probe_on_start = probe_on_start
        self._query_thread: _QueryWorkerThread | None = None

        self.bridge_app = create_bridge_app(
            queue_store=self.queue_store,
            router=self.router,
            dispatcher=self.dispatcher,
            config_store=self.config_store,
            executor=self.executor,
        )
        self.bridge_server = EmbeddedBridgeServer(self.bridge_app)
        if start_bridge_server:
            self.bridge_server.start()

        self._injected_transport: LyraTransport | None = transport
        self.transport: LyraTransport | None = None
        self.current_status = DeviceStatus()
        self._active_card: dict[str, str] | None = None
        self._nav_buttons: list[QPushButton] = []

        self.setWindowTitle(__app_name__)
        self.setObjectName("RootWindow")
        if APP_ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(APP_ICON_PATH)))
        self.resize(1220, 780)
        self.setMinimumSize(1020, 660)
        self.setStyleSheet(build_stylesheet(self.theme))

        self._build_ui()
        self._connect_signals()
        self.router_view.load_config(self.config_store.load())

        self.scan_ports()
        self.refresh_queue_view()
        if probe_on_start:
            self.refresh_backends()
        else:
            key_configured = bool(self.config_store.get_gemini_api_key())
            self.apply_backend_info(
                {
                    "ollama": {"online": False, "detail": "Not probed (offline test mode)"},
                    "gemini": {
                        "configured": key_configured,
                        "detail": "API Key Active" if key_configured else "Set Gemini API key in Settings",
                    },
                    "antigravity": {"live_configured": False, "detail": "Local SQLite Harness Mode"},
                    "timers": [],
                }
            )

        if self._injected_transport is not None:
            self.connect_active_transport()
        elif auto_connect_mock and probe_on_start:
            detected_port = auto_detect_default_port()
            if detected_port:
                idx = self.port_combo.findData(detected_port)
                if idx < 0:
                    self.port_combo.addItem(detected_port, detected_port)
                    idx = self.port_combo.findData(detected_port)
                if idx >= 0:
                    self.port_combo.setCurrentIndex(idx)
                self.connect_active_transport()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(3000)
        self._poll_timer.timeout.connect(self._on_poll_tick)
        self._poll_timer.start()

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("RootWindow")
        self.setCentralWidget(central)

        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # Left Navigation Rail
        nav_rail = QFrame()
        nav_rail.setObjectName("NavRail")
        nav_rail.setFixedWidth(232)
        nav_layout = QVBoxLayout(nav_rail)
        nav_layout.setContentsMargins(14, 18, 14, 16)
        nav_layout.setSpacing(8)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo_lbl = QLabel()
        logo_lbl.setFixedSize(40, 40)
        if APP_ICON_PATH.exists():
            pix = QPixmap(str(APP_ICON_PATH)).scaled(
                40, 40, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            logo_lbl.setPixmap(pix)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(1)
        app_title = QLabel("Lyra Charm")
        app_title.setStyleSheet("font-size: 16px; font-weight: 800; color: #F4F6FF;")
        app_sub = QLabel(f"Manager • v{__version__}")
        app_sub.setStyleSheet("font-size: 11px; font-weight: 600; color: #C4B5FD;")
        brand_text.addWidget(app_title)
        brand_text.addWidget(app_sub)
        brand_row.addWidget(logo_lbl)
        brand_row.addLayout(brand_text)
        brand_row.addStretch()
        nav_layout.addLayout(brand_row)
        nav_layout.addSpacing(14)

        nav_items = [
            ("✦   Dashboard", 0),
            ("🎨  Appearance && Flash", 1),
            ("📶  Wi-Fi Networks", 2),
            ("⚡  Router && Queue", 3),
            ("📋  Diagnostics && Logs", 4),
        ]
        for label_txt, index in nav_items:
            btn = QPushButton(label_txt)
            btn.setProperty("navButton", True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, idx=index: self.select_page(idx))
            self._nav_buttons.append(btn)
            nav_layout.addWidget(btn)

        nav_layout.addStretch()

        hw_card = QFrame()
        hw_card.setProperty("card", True)
        hw_layout = QVBoxLayout(hw_card)
        hw_layout.setContentsMargins(12, 10, 12, 10)
        hw_layout.setSpacing(4)
        hw_name = QLabel("ESP32-S3 AMOLED 1.75\"")
        hw_name.setStyleSheet("font-size: 11px; font-weight: 700; color: #F4F6FF;")
        self.rail_status_label = QLabel("● Disconnected")
        self.rail_status_label.setStyleSheet("font-size: 11px; font-weight: 600; color: #6E79A3;")
        hw_layout.addWidget(hw_name)
        hw_layout.addWidget(self.rail_status_label)
        nav_layout.addWidget(hw_card)

        shell.addWidget(nav_rail)

        # Right Main Column: Top Connection Bar + Stacked Pages
        main_col = QVBoxLayout()
        main_col.setContentsMargins(0, 0, 0, 0)
        main_col.setSpacing(0)

        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_bar.setFixedHeight(62)
        bar_layout = QHBoxLayout(top_bar)
        bar_layout.setContentsMargins(20, 10, 20, 10)
        bar_layout.setSpacing(10)

        usb_label = QLabel("USB-C Port:")
        usb_label.setProperty("role", "subtitle")
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(190)
        self.scan_btn = QPushButton("↻ Scan")
        self.scan_btn.clicked.connect(self.scan_ports)

        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setProperty("variant", "primary")
        self.connect_btn.clicked.connect(self.toggle_connection)

        self.connection_pill = QLabel("Disconnected")
        self.connection_pill.setProperty("pill", True)

        bar_layout.addWidget(usb_label)
        bar_layout.addWidget(self.port_combo)
        bar_layout.addWidget(self.scan_btn)
        bar_layout.addSpacing(8)
        bar_layout.addWidget(self.connect_btn)
        bar_layout.addStretch()
        bar_layout.addWidget(self.connection_pill)
        main_col.addWidget(top_bar)

        self.stack = QStackedWidget()
        self.dashboard_view = DashboardView(self.theme)
        self.appearance_view = AppearanceView(self.theme, self.flasher)
        self.wifi_view = WifiNetworksView(self.theme)
        self.router_view = RouterQueueView(self.theme, self.bridge_server.base_url)
        self.diagnostics_view = DiagnosticsView(self.theme, self.log_handler, self.log_file)

        self.stack.addWidget(self.dashboard_view)
        self.stack.addWidget(self.appearance_view)
        self.stack.addWidget(self.wifi_view)
        self.stack.addWidget(self.router_view)
        self.stack.addWidget(self.diagnostics_view)
        main_col.addWidget(self.stack, stretch=1)

        shell.addLayout(main_col, stretch=1)
        self.select_page(0)

    def _connect_signals(self) -> None:
        self.dashboard_view.mode_requested.connect(self.set_device_mode)
        self.dashboard_view.wake_requested.connect(self.wake_device)
        self.dashboard_view.sleep_requested.connect(self.sleep_device)
        self.dashboard_view.reboot_requested.connect(self.reboot_device)
        self.dashboard_view.shutdown_requested.connect(self.shutdown_device)
        self.dashboard_view.card_requested.connect(self.show_visual_card)
        self.dashboard_view.dismiss_card_requested.connect(self.dismiss_visual_card)

        self.appearance_view.push_settings_requested.connect(self.push_quick_settings)
        self.appearance_view.flash_requested.connect(self.run_firmware_flash)

        self.wifi_view.refresh_requested.connect(self.refresh_wifi_list)
        self.wifi_view.add_network_requested.connect(self.add_wifi_network)
        self.wifi_view.remove_network_requested.connect(self.remove_wifi_network)

        self.router_view.probe_backends_requested.connect(self.refresh_backends)
        self.router_view.route_prompt_requested.connect(self.route_prompt)
        self.router_view.execute_query_requested.connect(self.execute_live_query)
        self.router_view.save_backend_settings_requested.connect(self.save_backend_settings)
        self.router_view.reauth_gmail_requested.connect(self.launch_gmail_reauth)
        self.router_view.enqueue_task_requested.connect(self.enqueue_antigravity_task)
        self.router_view.dispatch_task_requested.connect(self.dispatch_antigravity_task)
        self.router_view.delete_task_requested.connect(self.delete_antigravity_task)

    def select_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", i == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def scan_ports(self) -> list[str]:
        ports = scan_usb_ports()
        self.port_combo.clear()
        if ports:
            for p in ports:
                self.port_combo.addItem(p, p)
        else:
            self.port_combo.addItem("No /dev/ttyACM* detected", "")
        return ports

    def toggle_connection(self) -> None:
        if self.transport is not None and self.transport.is_connected:
            self.disconnect_transport()
        else:
            self.connect_active_transport()

    def connect_active_transport(self) -> bool:
        self.disconnect_transport()
        if self._injected_transport is not None:
            self.transport = self._injected_transport
        else:
            port = str(self.port_combo.currentData() or "")
            if not port:
                self._update_connection_chrome(False, "No USB-C Port")
                log_event("gui", logging.WARNING, "Connect clicked without an available /dev/ttyACM* port", event="gui.no_port")
                return False
            self.transport = UsbSerialTransport(port=port)

        try:
            self.transport.connect()
            self.refresh_device_state(sync_appearance=True)
            self.refresh_wifi_list()
            return True
        except Exception as exc:
            log_event("gui", logging.ERROR, f"Connection failed: {exc}", event="gui.connect_failed")
            self._update_connection_chrome(False, "Connect Error")
            self.transport = None
            return False

    def disconnect_transport(self) -> None:
        if self.transport is not None:
            try:
                self.transport.disconnect()
            except Exception:
                pass
            self.transport = None
        self._active_card = None
        self._update_connection_chrome(False, "Disconnected")
        self.dashboard_view.update_status(self.current_status, connected=False, active_card=None)

    def _update_connection_chrome(self, connected: bool, label: str) -> None:
        self.connect_btn.setText("Disconnect" if connected else "Connect")
        self.connection_pill.setText(label)
        if connected:
            color = "#86EFAC"
            border = "#22C55E"
            self.connection_pill.setStyleSheet(
                f"background-color: #1F2644; border: 1px solid {border}; border-radius: 11px; "
                f"padding: 3px 12px; font-size: 11px; font-weight: 700; color: {color};"
            )
            self.rail_status_label.setText("● USB-C Live")
            self.rail_status_label.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {color};")
        else:
            self.connection_pill.setStyleSheet(
                "background-color: #171C33; border: 1px solid #2A3256; border-radius: 11px; "
                "padding: 3px 12px; font-size: 11px; font-weight: 600; color: #A5B0D6;"
            )
            self.rail_status_label.setText("● Disconnected")
            self.rail_status_label.setStyleSheet("font-size: 11px; font-weight: 600; color: #6E79A3;")

    def _on_poll_tick(self) -> None:
        if self.transport is not None and self.transport.is_connected:
            simulate_tick = getattr(self.transport, "simulate_tick", None)
            if callable(simulate_tick):
                simulate_tick(elapsed_sec=3)
            self.refresh_device_state(sync_appearance=False)
        self.poll_voice_timers()

    def _get_timer_manager(self) -> Any | None:
        state = getattr(self.bridge_app, "state", None)
        tm = getattr(state, "timer_manager", None) if state is not None else None
        if tm is None:
            tm = getattr(self.executor, "timer_manager", None) or getattr(self.executor, "_timer_manager", None)
        return tm

    def poll_voice_timers(self) -> list[dict[str, Any]]:
        """Sync active voice timers to Dashboard and push TIMER DONE PiP cards for fired timers."""
        fired: list[dict[str, Any]] = []
        active: list[dict[str, Any]] | None = None

        tm = self._get_timer_manager()
        if tm is not None:
            try:
                if hasattr(tm, "list_active"):
                    raw_active = tm.list_active()
                    active = [t.to_dict() if hasattr(t, "to_dict") else dict(t) for t in raw_active]
                elif hasattr(tm, "list_timers"):
                    raw_active = tm.list_timers()
                    active = [t.to_dict() if hasattr(t, "to_dict") else dict(t) for t in raw_active]

                if hasattr(tm, "pop_fired"):
                    raw_fired = tm.pop_fired()
                elif hasattr(tm, "consume_fired"):
                    raw_fired = tm.consume_fired()
                elif hasattr(tm, "get_fired"):
                    raw_fired = tm.get_fired(clear=True)
                else:
                    raw_fired = []
                fired = [t.to_dict() if hasattr(t, "to_dict") else dict(t) for t in raw_fired]
            except Exception:
                pass
        elif self.bridge_server.is_running:
            try:
                with httpx.Client(timeout=0.25) as client:
                    resp = client.get(f"{self.bridge_server.base_url}/timers/fired")
                    if resp.status_code == 200:
                        payload = resp.json()
                        raw_fired = payload.get("fired") or payload.get("timers") or []
                        if isinstance(raw_fired, list):
                            fired = [dict(item) for item in raw_fired if isinstance(item, dict)]
                    resp_active = client.get(f"{self.bridge_server.base_url}/timers")
                    if resp_active.status_code == 200:
                        payload_a = resp_active.json()
                        raw_active = payload_a.get("timers") or []
                        if isinstance(raw_active, list):
                            active = [dict(item) for item in raw_active if isinstance(item, dict)]
            except Exception:
                pass

        if active is not None:
            self.dashboard_view.update_timers(active)
        if fired:
            self.handle_fired_timers(fired)
        return fired

    def handle_fired_timers(self, fired: list[dict[str, Any]]) -> None:
        """Push a 'TIMER DONE' PiP card to the connected Lyra Charm for each fired voice timer."""
        for item in fired:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or item.get("name") or "Time's Up!").strip()
            duration_sec = item.get("duration_sec") or item.get("seconds")
            if duration_sec:
                subtitle = f"{int(duration_sec)}s timer finished"[:24]
            else:
                subtitle = "Voice Timer Complete"
            card = VisualCardPayload(
                card_type="text",
                title="TIMER DONE",
                headline=(label or "Time's Up!")[:18],
                subtitle=subtitle,
            )
            log_event(
                "gui.timer",
                logging.INFO,
                f"Voice timer fired: {label}",
                event="timer.fired_push",
                label=label,
            )
            if self.transport is not None and self.transport.is_connected:
                try:
                    self.show_visual_card(card)
                except Exception as exc:
                    log_event(
                        "gui.timer",
                        logging.WARNING,
                        f"Failed to push TIMER DONE card to charm: {exc}",
                        event="timer.push_error",
                    )

    def refresh_device_state(self, sync_appearance: bool = False) -> None:
        if self.transport is None or not self.transport.is_connected:
            return
        try:
            status = self.transport.get_status()
            self.current_status = status
            if hasattr(self.transport, "active_card"):
                self._active_card = getattr(self.transport, "active_card")
            label = (
                f"{self.transport.port_label} • 115200"
                if isinstance(self.transport, UsbSerialTransport)
                else f"USB-C • {status.active_ssid or 'Connected'}"
            )
            self._update_connection_chrome(True, label)
            self.dashboard_view.update_status(status, connected=True, active_card=self._active_card)
            if sync_appearance:
                self.appearance_view.load_from_status(status)
        except Exception as exc:
            log_event("gui", logging.ERROR, f"Status poll failed: {exc}", event="gui.poll_error")

    def set_device_mode(self, mode: str) -> None:
        if self.transport is None or not self.transport.is_connected:
            return
        self.transport.set_mode(mode)
        self.refresh_device_state()

    def wake_device(self) -> None:
        if self.transport is None or not self.transport.is_connected:
            return
        self.transport.wake()
        self.refresh_device_state()

    def sleep_device(self) -> None:
        if self.transport is None or not self.transport.is_connected:
            return
        self.transport.sleep()
        self._active_card = None
        self.refresh_device_state()

    def reboot_device(self) -> None:
        if self.transport is None or not self.transport.is_connected:
            return
        self.transport.reboot(reason="user_requested")
        self._active_card = None
        self.refresh_device_state()

    def shutdown_device(self, confirm: bool = True) -> bool:
        if self.transport is None or not self.transport.is_connected:
            return False
        if confirm:
            choice = QMessageBox.question(
                self,
                "Shutdown Lyra Charm",
                "Power off Lyra Charm to save battery? Press the PWR button on the charm to turn it back on.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if choice != QMessageBox.StandardButton.Yes:
                return False

        try:
            self.transport.shutdown(reason="user_requested")
            log_event(
                "gui.power",
                logging.WARNING,
                "Sent hardware shutdown command to Lyra Charm",
                event="device.shutdown",
                reason="user_requested",
            )
        except Exception as exc:
            log_event(
                "gui.power",
                logging.WARNING,
                f"Shutdown command completed with transport notice: {exc}",
                event="device.shutdown_error",
            )
        self.disconnect_transport()
        return True

    def launch_gmail_reauth(self) -> subprocess.Popen | None:
        """Launch standalone Gmail OAuth browser re-authorization non-blockingly."""
        cmd = [sys.executable, "-m", "lyra_desktop.workspace_connectors", "--auth-gmail"]
        try:
            proc = subprocess.Popen(cmd)
            log_event(
                "gui.workspace",
                logging.INFO,
                "Launched Gmail OAuth re-authorization flow",
                event="workspace.reauth_gmail",
            )
            self.router_view.set_settings_feedback(
                "Opened browser for Gmail OAuth re-authorization (saved to ~/.config/lyra-charm/token_gmail.json).",
                ok=True,
            )
            return proc
        except Exception as exc:
            log_event(
                "gui.workspace",
                logging.ERROR,
                f"Failed to launch Gmail re-auth: {exc}",
                event="workspace.reauth_gmail_error",
            )
            self.router_view.set_settings_feedback(f"Failed to launch Gmail re-auth: {exc}", ok=False)
            return None

    def show_visual_card(self, card: VisualCardPayload) -> None:
        if self.transport is None or not self.transport.is_connected:
            return
        self.transport.show_card(card)
        self._active_card = {
            "card_type": card.card_type,
            "title": card.title,
            "headline": card.headline,
            "subtitle": card.subtitle,
        }
        self.refresh_device_state()

    def dismiss_visual_card(self) -> None:
        if self.transport is None or not self.transport.is_connected:
            return
        self.transport.dismiss_card()
        self._active_card = None
        self.refresh_device_state()

    def push_quick_settings(self, payload: SettingsPayload) -> None:
        if self.transport is None or not self.transport.is_connected:
            self.appearance_view.set_push_feedback("Connect a Lyra Charm over USB-C first.", ok=False)
            return
        try:
            self.transport.set_settings(payload)
            self.refresh_device_state()
            self.appearance_view.set_push_feedback(
                f"Synced! Font={payload.font_style}, Brightness={payload.brightness_pct}%, Sleep={payload.sleep_timeout_sec}s.",
                ok=True,
            )
        except Exception as exc:
            self.appearance_view.set_push_feedback(f"Push failed: {exc}", ok=False)

    def run_firmware_flash(self, tool: str, dry_run: bool) -> None:
        port = str(self.port_combo.currentData() or "/dev/ttyACM0")
        result = self.flasher.flash(port=port, tool=tool, dry_run=dry_run)
        self.appearance_view.set_flash_output(result.output)

    def refresh_wifi_list(self) -> None:
        if self.transport is None or not self.transport.is_connected:
            self.wifi_view.set_networks([])
            return
        try:
            nets = self.transport.wifi_list()
            self.wifi_view.set_networks(nets)
        except Exception as exc:
            self.wifi_view.set_feedback(f"Failed to list Wi-Fi networks: {exc}", ok=False)

    def add_wifi_network(self, ssid: str, password: str) -> None:
        if self.transport is None or not self.transport.is_connected:
            self.wifi_view.set_feedback("Connect a device before adding Wi-Fi networks.", ok=False)
            return
        try:
            self.transport.wifi_add(ssid, password)
            self.wifi_view.clear_inputs()
            self.wifi_view.set_feedback(f"Saved & synced '{ssid}' to Lyra Charm.", ok=True)
            self.refresh_wifi_list()
            self.refresh_device_state()
        except Exception as exc:
            self.wifi_view.set_feedback(f"Wi-Fi sync failed: {exc}", ok=False)

    def remove_wifi_network(self, ssid: str) -> None:
        if self.transport is None or not self.transport.is_connected:
            return
        try:
            self.transport.wifi_remove(ssid)
            self.wifi_view.set_feedback(f"Removed '{ssid}' from Lyra Charm.", ok=True)
            self.refresh_wifi_list()
            self.refresh_device_state()
        except Exception as exc:
            self.wifi_view.set_feedback(f"Remove failed: {exc}", ok=False)

    def apply_backend_info(self, info: dict[str, Any]) -> None:
        """Apply unified `/backends` payload across Router and Dashboard views."""
        self.router_view.update_backend_status(info)
        availability = derive_availability_from_backends(info)
        self.dashboard_view.update_availability(availability)
        if "timers" in info and isinstance(info.get("timers"), list):
            self.dashboard_view.update_timers(info["timers"])

    def refresh_backends(self) -> None:
        kwargs: dict[str, Any] = {
            "timeout_sec": 0.5,
            "config_store": self.config_store,
        }
        try:
            sig = inspect.signature(probe_backends)
            state = getattr(self.bridge_app, "state", None)
            state_map = {
                "availability_tracker": ("availability", "_availability"),
                "spend_ledger": ("spend_ledger", "_spend_ledger"),
                "timer_manager": ("timer_manager", "_timer_manager"),
                "memory": ("memory", "_memory"),
            }
            for param_name, (state_attr, exec_attr) in state_map.items():
                if param_name not in sig.parameters:
                    continue
                val = getattr(state, state_attr, None) if state is not None else None
                if val is None:
                    val = getattr(self.executor, exec_attr, None)
                if val is not None:
                    kwargs[param_name] = val
        except (TypeError, ValueError):
            pass
        info = probe_backends(**kwargs)
        self.apply_backend_info(info)

    def save_backend_settings(
        self,
        gemini_api_key: str,
        ollama_model: str,
        gemini_model: str,
        home_city: str = DEFAULT_HOME_CITY,
        monthly_spend_cap_usd: float = DEFAULT_MONTHLY_SPEND_CAP_USD,
    ) -> None:
        try:
            save_kwargs: dict[str, Any] = {
                "gemini_api_key": gemini_api_key,
                "ollama_model": ollama_model,
                "gemini_model": gemini_model,
            }
            try:
                sig = inspect.signature(self.config_store.save)
                if "home_city" in sig.parameters:
                    save_kwargs["home_city"] = home_city
                if "monthly_spend_cap_usd" in sig.parameters:
                    save_kwargs["monthly_spend_cap_usd"] = float(monthly_spend_cap_usd)
            except (TypeError, ValueError):
                pass

            saved = self.config_store.save(**save_kwargs)
            has_key = bool(saved.get("gemini_api_key"))
            saved_city = str(saved.get("home_city") or home_city or DEFAULT_HOME_CITY)
            try:
                saved_cap = float(saved.get("monthly_spend_cap_usd") or monthly_spend_cap_usd)
            except (TypeError, ValueError):
                saved_cap = float(monthly_spend_cap_usd)

            log_event(
                "gui.settings",
                logging.INFO,
                (
                    f"Saved live AI backend preferences (ollama={saved['ollama_model']}, "
                    f"gemini={saved['gemini_model']}, city={saved_city}, cap=${saved_cap:.2f}, key_configured={has_key})"
                ),
                event="settings.saved",
                ollama_model=saved["ollama_model"],
                gemini_model=saved["gemini_model"],
                home_city=saved_city,
                monthly_spend_cap_usd=saved_cap,
                gemini_key_configured=has_key,
            )
            self.router_view.set_settings_feedback(
                f"Saved! {saved['ollama_model']} • {saved['gemini_model']} • ${saved_cap:.0f}/mo • {saved_city}"
                + (" • Key 0600" if has_key else ""),
                ok=True,
            )
            if self._probe_on_start:
                self.refresh_backends()
            else:
                key_active = bool(self.config_store.get_gemini_api_key())
                self.router_view.update_budget_status(
                    {
                        "monthly_cap_usd": saved_cap,
                        "estimated_month_usd": 0.0,
                        "month_calls": 0,
                        "cap_reached": False,
                    }
                )
                self.apply_backend_info(
                    {
                        "ollama": {"online": False, "detail": "Not probed (offline test mode)"},
                        "gemini": {
                            "configured": key_active,
                            "detail": "API Key Active" if key_active else "Set Gemini API key in Settings",
                        },
                        "antigravity": {"live_configured": False, "detail": "Local SQLite Harness Mode"},
                    }
                )
        except Exception as exc:
            log_event("gui.settings", logging.ERROR, f"Failed to save backend settings: {exc}", event="settings.save_error")
            self.router_view.set_settings_feedback(f"Save failed: {exc}", ok=False)

    def execute_live_query(
        self,
        prompt: str,
        preferred_mode: str,
        ollama_model: str,
        gemini_model: str,
    ) -> None:
        cleaned = prompt.strip()
        if not cleaned:
            return
        if self._query_thread is not None and self._query_thread.isRunning():
            return

        self.router_view.set_execution_busy(True, prompt=cleaned)
        worker = _QueryWorkerThread(
            executor=self.executor,
            prompt=cleaned,
            preferred_mode=preferred_mode or None,
            ollama_model=ollama_model or None,
            gemini_model=gemini_model or None,
            parent=self,
        )
        worker.result_ready.connect(self._on_query_finished)
        worker.finished.connect(self._on_query_thread_cleanup)
        self._query_thread = worker
        worker.start()

    def _on_query_thread_cleanup(self) -> None:
        worker = self._query_thread
        self._query_thread = None
        if worker is not None:
            worker.deleteLater()

    def _on_query_finished(self, result: QueryExecutionResult) -> None:
        self.router_view.set_execution_busy(False)
        if result.enqueued_task_id is not None or result.target_mode == "antigravity":
            self.refresh_queue_view()

        pushed = False
        if result.ok and self.transport is not None and self.transport.is_connected:
            try:
                self.transport.set_mode(result.target_mode)
                card = VisualCardPayload(
                    card_type="text",
                    title=result.card_title or result.target_mode.upper(),
                    headline=result.card_headline or "Lyra Reply",
                    subtitle=result.card_subtitle or "",
                )
                self.transport.show_card(card)
                self._active_card = {
                    "card_type": card.card_type,
                    "title": card.title,
                    "headline": card.headline,
                    "subtitle": card.subtitle,
                }
                self.refresh_device_state()
                pushed = True
            except Exception as exc:
                log_event(
                    "gui.query",
                    logging.WARNING,
                    f"Live query succeeded but push to Lyra failed: {exc}",
                    event="query.device_push_error",
                )

        self.router_view.show_execution_result(result, pushed_to_device=pushed)
        self.poll_voice_timers()
        if self._probe_on_start:
            self.refresh_backends()

    def route_prompt(self, prompt: str, preferred_mode: str) -> None:
        decision = self.router.classify(prompt, preferred_mode=preferred_mode or None)
        enqueued_id: int | None = None
        if decision.target_mode == "antigravity":
            task = self.queue_store.enqueue(prompt, source_mode="lyra-router")
            enqueued_id = task.id
            self.refresh_queue_view()
        self.router_view.show_route_decision(
            RouteDecision(
                target_mode=decision.target_mode,
                confidence=decision.confidence,
                rationale=decision.rationale,
                suggested_backend=decision.suggested_backend,
                enqueued_task_id=enqueued_id,
            )
        )

    def enqueue_antigravity_task(self, prompt: str) -> None:
        self.queue_store.enqueue(prompt, source_mode="desktop-manual")
        self.refresh_queue_view()

    def dispatch_antigravity_task(self, task_id: int) -> None:
        task = self.queue_store.get_task(task_id)
        if not task:
            return
        status, conv_id, summary = self.dispatcher.dispatch(task)
        self.queue_store.update_status(task_id, status=status, result_summary=summary, conversation_id=conv_id or None)
        self.refresh_queue_view()

    def delete_antigravity_task(self, task_id: int) -> None:
        self.queue_store.delete_task(task_id)
        self.refresh_queue_view()

    def refresh_queue_view(self) -> None:
        self.router_view.set_tasks(self.queue_store.list_tasks())

    def closeEvent(self, event) -> None:  # noqa: N802
        self._poll_timer.stop()
        if self._query_thread is not None and self._query_thread.isRunning():
            self._query_thread.wait(3000)
        self.disconnect_transport()
        self.bridge_server.stop()
        super().closeEvent(event)
