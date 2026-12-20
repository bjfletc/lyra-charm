"""Headless PySide6 GUI integration tests via pytest-qt under QT_QPA_PLATFORM=offscreen."""

from __future__ import annotations

import logging
import os
import stat
import sys
from pathlib import Path
from unittest.mock import MagicMock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QLineEdit, QMessageBox, QPushButton

from lyra_desktop.bridge import (
    AntigravityDispatcher,
    AntigravityQueueStore,
    QueryExecutionResult,
)
from lyra_desktop.logging_setup import InMemoryLogHandler, log_event
from lyra_desktop.main_window import LyraMainWindow
from lyra_desktop.secrets_store import LocalConfigStore
from lyra_desktop.transport import MockLyraDeviceTransport


def test_dashboard_mode_power_shutdown_and_no_mock_ui(
    qtbot,
    monkeypatch,
    tmp_path: Path,
    temp_queue_store: AntigravityQueueStore,
    temp_log_handler: tuple[InMemoryLogHandler, Path],
) -> None:
    mem_handler, log_file = temp_log_handler
    sim_transport = MockLyraDeviceTransport()
    win = LyraMainWindow(
        queue_store=temp_queue_store,
        dispatcher=AntigravityDispatcher(ls_address="", csrf_token="", agy_binary=""),
        config_store=LocalConfigStore(path=tmp_path / "config.json"),
        transport=sim_transport,
        log_handler=mem_handler,
        log_file=log_file,
        start_bridge_server=False,
        probe_on_start=False,
    )
    qtbot.addWidget(win)
    win.show()

    assert win.windowTitle() == "Lyra Charm Manager"
    assert win.transport is sim_transport and win.transport.is_connected

    # Verify ZERO Mock UI toggle or Mock labels exist anywhere in the window
    assert not hasattr(win, "mock_toggle")
    for cb in win.findChildren(QCheckBox):
        assert "mock" not in cb.text().lower()
    for lbl in win.findChildren(QLabel):
        assert "mock" not in lbl.text().lower()
    for btn in win.findChildren(QPushButton):
        assert "mock" not in btn.text().lower()

    assert win.dashboard_view.telemetry_card.battery_pct_label.text() == "94%"
    assert win.dashboard_view.avatar_widget.active_mode == "gemini"

    # Switch to Gemma and Antigravity
    qtbot.mouseClick(win.dashboard_view._mode_buttons["gemma"], Qt.MouseButton.LeftButton)
    assert win.dashboard_view.avatar_widget.active_mode == "gemma"

    qtbot.mouseClick(win.dashboard_view._mode_buttons["antigravity"], Qt.MouseButton.LeftButton)
    assert win.dashboard_view.avatar_widget.active_mode == "antigravity"

    # Visual PiP Card tester
    qtbot.mouseClick(win.dashboard_view.btn_card_inches, Qt.MouseButton.LeftButton)
    assert "Quick Measure" in win.dashboard_view.card_status_label.text()
    qtbot.mouseClick(win.dashboard_view.btn_card_dismiss, Qt.MouseButton.LeftButton)
    assert win.dashboard_view.card_status_label.text() == "No Active PiP"

    # Sleep -> Wake -> Reboot
    qtbot.mouseClick(win.dashboard_view.sleep_btn, Qt.MouseButton.LeftButton)
    assert win.dashboard_view.avatar_widget.is_sleeping is True
    qtbot.mouseClick(win.dashboard_view.wake_btn, Qt.MouseButton.LeftButton)
    assert win.dashboard_view.avatar_widget.is_sleeping is False
    qtbot.mouseClick(win.dashboard_view.reboot_btn, Qt.MouseButton.LeftButton)
    assert sim_transport.reboot_count == 1

    # Hardware Shutdown button: Cancel leaves connected; Yes powers off & disconnects cleanly
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Cancel)
    qtbot.mouseClick(win.dashboard_view.shutdown_btn, Qt.MouseButton.LeftButton)
    assert sim_transport.shutdown_count == 0
    assert win.transport is sim_transport and win.transport.is_connected

    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    qtbot.mouseClick(win.dashboard_view.shutdown_btn, Qt.MouseButton.LeftButton)
    assert sim_transport.shutdown_count == 1
    assert sim_transport.last_shutdown_reason == "user_requested"
    assert win.transport is None
    assert win.connection_pill.text() == "Disconnected"
    win.close()


def test_appearance_wifi_router_and_diagnostics_views(
    qtbot,
    tmp_path: Path,
    temp_queue_store: AntigravityQueueStore,
    temp_log_handler: tuple[InMemoryLogHandler, Path],
) -> None:
    mem_handler, log_file = temp_log_handler
    sim_transport = MockLyraDeviceTransport()
    win = LyraMainWindow(
        queue_store=temp_queue_store,
        dispatcher=AntigravityDispatcher(ls_address="", csrf_token="", agy_binary=""),
        config_store=LocalConfigStore(path=tmp_path / "config.json"),
        transport=sim_transport,
        log_handler=mem_handler,
        log_file=log_file,
        start_bridge_server=False,
        probe_on_start=False,
    )
    qtbot.addWidget(win)
    win.show()

    # Appearance Quick Push & Firmware Flasher dry-run
    win.select_page(1)
    win.appearance_view._color_inputs["gemma"].setText("#14B8A6")
    win.appearance_view.brightness_slider.setValue(72)
    win.appearance_view.sleep_spin.setValue(180)
    qtbot.mouseClick(win.appearance_view.push_btn, Qt.MouseButton.LeftButton)
    assert "Synced!" in win.appearance_view.push_status_label.text()
    assert sim_transport.get_status().brightness_pct == 72
    assert sim_transport.get_status().colors["gemma"] == "#14B8A6"

    qtbot.mouseClick(win.appearance_view.flash_btn, Qt.MouseButton.LeftButton)
    assert "[DRY-RUN]" in win.appearance_view.flash_output.toPlainText()

    # Wi-Fi Networks add & remove
    win.select_page(2)
    initial_count = win.wifi_view.network_list.count()
    win.wifi_view.ssid_input.setText("PixelFold-Hotspot")
    win.wifi_view.password_input.setText("lyra-hotspot-pw")
    qtbot.mouseClick(win.wifi_view.add_btn, Qt.MouseButton.LeftButton)
    assert win.wifi_view.network_list.count() == initial_count + 1

    # Select newly added item and remove it
    for idx in range(win.wifi_view.network_list.count()):
        item = win.wifi_view.network_list.item(idx)
        if item.data(Qt.ItemDataRole.UserRole) == "PixelFold-Hotspot":
            win.wifi_view.network_list.setCurrentRow(idx)
            break
    qtbot.mouseClick(win.wifi_view.remove_btn, Qt.MouseButton.LeftButton)
    assert win.wifi_view.network_list.count() == initial_count

    # Router & Antigravity SQLite Queue
    win.select_page(3)
    win.router_view.prompt_input.setText("Debug ESP32 firmware repo and run unit tests")
    qtbot.mouseClick(win.router_view.route_btn, Qt.MouseButton.LeftButton)
    assert win.router_view.queue_table.rowCount() == 1
    assert "Antigravity Harness Queue" in win.router_view.route_result_label.text()

    win.router_view.queue_table.selectRow(0)
    qtbot.mouseClick(win.router_view.dispatch_btn, Qt.MouseButton.LeftButton)
    assert win.router_view.queue_table.item(0, 2).text() == "DISPATCHED"

    # Diagnostics & Logs live filtering
    win.select_page(4)
    log_event("gui.test", logging.WARNING, "Sentinel warning event", event="sentinel.warn")
    qtbot.wait(30)
    win.diagnostics_view.level_filter.setCurrentText("WARNING")
    win.diagnostics_view.search_input.setText("sentinel")
    assert "Sentinel warning event" in win.diagnostics_view.console.toPlainText()
    win.close()


def test_router_live_settings_masked_key_and_reauth_gmail(
    qtbot,
    monkeypatch,
    tmp_path: Path,
    temp_queue_store: AntigravityQueueStore,
    temp_log_handler: tuple[InMemoryLogHandler, Path],
) -> None:
    mem_handler, log_file = temp_log_handler
    cfg_path = tmp_path / "lyra_config.json"
    cfg_store = LocalConfigStore(path=cfg_path)
    sim_transport = MockLyraDeviceTransport()

    win = LyraMainWindow(
        queue_store=temp_queue_store,
        dispatcher=AntigravityDispatcher(ls_address="", csrf_token="", agy_binary=""),
        config_store=cfg_store,
        transport=sim_transport,
        log_handler=mem_handler,
        log_file=log_file,
        start_bridge_server=False,
        probe_on_start=False,
    )
    qtbot.addWidget(win)
    win.show()
    win.select_page(3)

    rv = win.router_view
    # Defaults: gemma4:12b and Gemini 4 Helium (gemini-4-helium)
    assert rv.selected_ollama_model() == "gemma4:12b"
    assert rv.selected_gemini_model() == "gemini-4-helium"
    assert "Gemini 4 Helium (gemini-4-helium)" in rv.gemini_model_combo.currentText()
    assert rv.gemini_api_key_input.echoMode() == QLineEdit.EchoMode.Password

    # Live backend probe populates all available Gemma models + Workspace connectors
    rv.update_backend_status(
        {
            "ollama": {
                "online": True,
                "gemma_models": ["gemma4:12b", "gemma4:26b", "gemma4-hermes:12b"],
                "detail": "Online (3 Gemma model(s); default gemma4:12b)",
            },
            "gemini": {"configured": False, "detail": "Set GEMINI_API_KEY"},
            "antigravity": {"live_configured": True, "detail": "Standalone agy CLI"},
            "workspace": {
                "calendar_oauth": True,
                "calendar_count": 16,
                "drive_oauth": True,
                "tasks_oauth": True,
                "gmail_oauth": False,
            },
        }
    )
    listed_ollama = [rv.ollama_model_combo.itemData(i) for i in range(rv.ollama_model_combo.count())]
    assert listed_ollama == ["gemma4:12b", "gemma4:26b", "gemma4-hermes:12b"]
    ws_text = rv.workspace_status_label.text()
    assert "Calendar (16)" in ws_text
    assert "Drive" in ws_text
    assert "Tasks" in ws_text
    assert "Gmail (Re-Auth)" in ws_text

    # Clicking Re-Auth Gmail launches workspace_connectors --auth-gmail non-blockingly
    launched_cmds: list[list[str]] = []

    def _fake_popen(cmd, *args, **kwargs):
        launched_cmds.append(list(cmd))
        return MagicMock()

    monkeypatch.setattr("lyra_desktop.main_window.subprocess.Popen", _fake_popen)
    qtbot.mouseClick(rv.reauth_gmail_btn, Qt.MouseButton.LeftButton)
    assert launched_cmds == [[sys.executable, "-m", "lyra_desktop.workspace_connectors", "--auth-gmail"]]
    assert "Gmail OAuth" in rv.settings_feedback_label.text()

    # Switch models, enter masked API key, and click Save Settings
    secret_key = "DUMMY-TEST-LYRA-SECRET-999"
    rv.set_ollama_model("gemma4:26b")
    rv.set_gemini_model("gemini-2.5-pro")
    rv.gemini_api_key_input.setText(secret_key)
    qtbot.mouseClick(rv.save_settings_btn, Qt.MouseButton.LeftButton)

    saved = cfg_store.load()
    assert saved["ollama_model"] == "gemma4:26b"
    assert saved["gemini_model"] == "gemini-2.5-pro"
    assert saved["gemini_api_key"] == secret_key
    assert stat.S_IMODE(os.stat(cfg_path).st_mode) == 0o600
    assert "Saved!" in rv.settings_feedback_label.text()

    # Verify raw secret key is NEVER logged anywhere (memory or file)
    all_logs = "\n".join(entry.format_line() for entry in mem_handler.entries())
    assert secret_key not in all_logs
    if log_file.exists():
        assert secret_key not in log_file.read_text(encoding="utf-8")
    win.close()


def test_router_execute_live_query_and_push_to_lyra(
    qtbot,
    tmp_path: Path,
    temp_queue_store: AntigravityQueueStore,
    temp_log_handler: tuple[InMemoryLogHandler, Path],
) -> None:
    mem_handler, log_file = temp_log_handler
    cfg_store = LocalConfigStore(path=tmp_path / "lyra_config.json")
    sim_transport = MockLyraDeviceTransport()

    mock_executor = MagicMock()
    mock_executor.execute.return_value = QueryExecutionResult(
        prompt="How many inches are in a foot?",
        target_mode="gemma",
        model_used="gemma4:12b",
        response_text="There are 12 inches in a foot!",
        card_title="LOCAL GEMMA",
        card_headline="12 inches",
        card_subtitle="1 foot = 12 in",
        latency_ms=142,
        ok=True,
    )

    win = LyraMainWindow(
        queue_store=temp_queue_store,
        dispatcher=AntigravityDispatcher(ls_address="", csrf_token="", agy_binary=""),
        config_store=cfg_store,
        executor=mock_executor,
        transport=sim_transport,
        log_handler=mem_handler,
        log_file=log_file,
        start_bridge_server=False,
        probe_on_start=False,
    )
    qtbot.addWidget(win)
    win.show()
    win.select_page(3)

    rv = win.router_view
    rv.prompt_input.setText("How many inches are in a foot?")
    qtbot.mouseClick(rv.run_live_btn, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(lambda: "12 inches in a foot" in rv.response_box.toPlainText(), timeout=3000)

    mock_executor.execute.assert_called_once_with(
        "How many inches are in a foot?",
        preferred_mode=None,
        ollama_model="gemma4:12b",
        gemini_model="gemini-4-helium",
    )
    assert rv.response_model_pill.text() == "gemma4:12b"
    assert rv.response_latency_pill.text() == "142 ms"
    assert "Pushed to Lyra AMOLED" in rv.response_push_pill.text()
    assert "LOCAL GEMMA" in rv.response_backend_badge.text()

    # Connected Lyra Charm automatically switched to Gemma and displayed answer card
    assert sim_transport.get_status().active_mode == "gemma"
    assert sim_transport.active_card is not None
    assert sim_transport.active_card["title"] == "LOCAL GEMMA"
    assert sim_transport.active_card["headline"] == "12 inches"

    # Test clean error highlight when Gemini API key is missing
    mock_executor.execute.return_value = QueryExecutionResult(
        prompt="Explain northern lights",
        target_mode="gemini",
        model_used="gemini-4-helium",
        response_text="",
        card_title="GEMINI",
        card_headline="API Key Needed",
        card_subtitle="Add key in Settings",
        latency_ms=3,
        ok=False,
        error="Gemini API key is not configured. Save your key in Lyra Charm Manager settings.",
    )
    rv.mode_override_combo.setCurrentIndex(rv.mode_override_combo.findData("gemini"))
    rv.prompt_input.setText("Explain northern lights")
    qtbot.mouseClick(rv.run_live_btn, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(lambda: "Gemini API key is not configured" in rv.response_box.toPlainText(), timeout=3000)
    assert "ATTENTION" in rv.response_backend_badge.text()
    assert rv.response_push_pill.text() == "Needs Attention"
    # Existing device mode should not be overwritten by a failed call
    assert sim_transport.get_status().active_mode == "gemma"

    # Test Antigravity execution refreshes SQLite queue & pushes Antigravity mode
    task = temp_queue_store.enqueue("Audit firmware BLE queue", source_mode="lyra-executor")
    mock_executor.execute.return_value = QueryExecutionResult(
        prompt="Audit firmware BLE queue",
        target_mode="antigravity",
        model_used="antigravity-agy",
        response_text="Completed via standalone agy CLI.",
        card_title="ANTIGRAVITY",
        card_headline=f"Task #{task.id}",
        card_subtitle="completed",
        latency_ms=890,
        ok=True,
        enqueued_task_id=task.id,
    )
    rv.mode_override_combo.setCurrentIndex(rv.mode_override_combo.findData("antigravity"))
    rv.prompt_input.setText("Audit firmware BLE queue")
    qtbot.mouseClick(rv.run_live_btn, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(lambda: "standalone agy CLI" in rv.response_box.toPlainText(), timeout=3000)
    assert rv.queue_table.rowCount() >= 1
    assert sim_transport.get_status().active_mode == "antigravity"
    assert sim_transport.active_card["title"] == "ANTIGRAVITY"
    win.close()


def test_smart_startup_real_usb_only_stays_disconnected_on_error(
    qtbot,
    monkeypatch,
    tmp_path: Path,
    temp_queue_store: AntigravityQueueStore,
    temp_log_handler: tuple[InMemoryLogHandler, Path],
) -> None:
    mem_handler, log_file = temp_log_handler
    cfg_store = LocalConfigStore(path=tmp_path / "config.json")

    monkeypatch.setattr(
        "lyra_desktop.main_window.probe_backends",
        lambda **kwargs: {
            "ollama": {"online": True, "gemma_models": ["gemma4:12b"], "detail": "Online"},
            "gemini": {"configured": False, "detail": "Set key"},
            "antigravity": {"live_configured": False, "detail": "Local"},
        },
    )
    monkeypatch.setattr("lyra_desktop.main_window.scan_usb_ports", lambda: ["/dev/ttyACM99"])
    monkeypatch.setattr("lyra_desktop.main_window.auto_detect_default_port", lambda: "/dev/ttyACM99")

    # Simulate UsbSerialTransport failing to open /dev/ttyACM99 -> stays cleanly Disconnected (NO Mock fallback!)
    class FailingUsbTransport:
        def __init__(self, port: str) -> None:
            self.port = port
            self.is_connected = False
            self.is_mock = False

        def connect(self) -> None:
            raise OSError("Simulated busy port")

        def disconnect(self) -> None:
            pass

    monkeypatch.setattr("lyra_desktop.main_window.UsbSerialTransport", FailingUsbTransport)

    win = LyraMainWindow(
        queue_store=temp_queue_store,
        dispatcher=AntigravityDispatcher(ls_address="", csrf_token="", agy_binary=""),
        config_store=cfg_store,
        log_handler=mem_handler,
        log_file=log_file,
        start_bridge_server=False,
        auto_connect_mock=True,
        probe_on_start=True,
    )
    qtbot.addWidget(win)
    assert not hasattr(win, "mock_toggle")
    assert win.transport is None
    assert "Connect Error" in win.connection_pill.text() or win.connection_pill.text() == "Disconnected"
    win.close()


def test_availability_grayed_out_spend_guard_home_city_and_voice_timers(
    qtbot,
    tmp_path: Path,
    temp_queue_store: AntigravityQueueStore,
    temp_log_handler: tuple[InMemoryLogHandler, Path],
) -> None:
    mem_handler, log_file = temp_log_handler
    cfg_path = tmp_path / "lyra_config.json"
    cfg_store = LocalConfigStore(path=cfg_path)
    sim_transport = MockLyraDeviceTransport()

    win = LyraMainWindow(
        queue_store=temp_queue_store,
        dispatcher=AntigravityDispatcher(ls_address="", csrf_token="", agy_binary=""),
        config_store=cfg_store,
        transport=sim_transport,
        log_handler=mem_handler,
        log_file=log_file,
        start_bridge_server=False,
        probe_on_start=False,
    )
    qtbot.addWidget(win)
    win.show()

    rv = win.router_view
    dv = win.dashboard_view

    # Default Home City is empty and default Monthly Cap is $20
    assert rv.selected_home_city() == ""
    assert rv.selected_spend_cap() == 20.0

    # Feed unified /backends payload with rate-limited Gemini, spend-capped Ursa, and active timer
    win.apply_backend_info(
        {
            "ollama": {
                "online": True,
                "gemma_models": ["gemma4:12b", "gemma4:26b"],
                "detail": "Online (2 Gemma models)",
            },
            "gemini": {"configured": True, "detail": "Rate limited"},
            "antigravity": {"live_configured": True, "detail": "Live harness"},
            "availability": {
                "gemini": {
                    "available": False,
                    "status": "cooldown",
                    "label": "Gemini 4 Helium",
                    "cooldown_sec": 600,
                    "detail": "HTTP 429 cooldown",
                },
                "gemma": {
                    "available": True,
                    "status": "ready",
                    "label": "Local Gemma 4 (12b)",
                    "cooldown_sec": 0,
                    "detail": "Local Ollama ready",
                },
                "antigravity": {
                    "available": True,
                    "status": "ready",
                    "label": "Antigravity",
                    "cooldown_sec": 0,
                    "detail": "Connected",
                },
                "tts_ursa": {
                    "available": False,
                    "status": "cap_reached",
                    "label": "Ursa Voice (Gem 3)",
                    "cooldown_sec": 0,
                    "detail": "Monthly cap reached",
                },
                "tts_aoede": {
                    "available": True,
                    "status": "ready",
                    "label": "Aoede Voice (Gem 2.5)",
                    "cooldown_sec": 0,
                    "detail": "Ready",
                },
                "tts_local": {
                    "available": True,
                    "status": "ready",
                    "label": "Local Neural Voice",
                    "cooldown_sec": 0,
                    "detail": "Local edge-tts ready",
                },
            },
            "budget": {
                "monthly_cap_usd": 20.0,
                "estimated_month_usd": 14.50,
                "month_calls": 42,
                "cap_reached": False,
                "month_key": "2026-12",
            },
            "timers": [
                {"id": "t1", "label": "Tea Steep", "remaining_sec": 185, "duration_sec": 300},
            ],
        }
    )

    # Router view marks Gemini & Ursa as Unavailable + grayed out (unavailable property + muted opacity)
    assert rv.availability_cards["gemini"].property("unavailable") is True
    assert "Unavailable" in rv.availability_badges["gemini"].text()
    assert "Rate Limited" in rv.availability_badges["gemini"].text()
    assert rv.availability_cards["tts_ursa"].property("unavailable") is True
    assert "Unavailable" in rv.availability_badges["tts_ursa"].text()
    assert "Spend Cap Hit" in rv.availability_badges["tts_ursa"].text()
    assert rv.availability_cards["gemma"].property("unavailable") is False
    assert "Ready" in rv.availability_badges["gemma"].text()

    # Dashboard view grays out Gemini mode button and availability pills
    assert dv._mode_buttons["gemini"].property("unavailable") is True
    assert "Unavailable" in dv._mode_buttons["gemini"].text()
    assert dv.availability_pills["tts_ursa"].property("unavailable") is True
    assert "Unavailable" in dv.availability_pills["tts_ursa"].text()

    # Monthly spend guard progress & label
    assert "$14.50 / $20.00" in rv.spend_guard_label.text()
    assert rv.spend_progress_bar.value() == 72

    # Adjust Monthly Cap (custom) & Home City and save
    rv.spend_cap_combo.setCurrentText("$50")
    rv.home_city_input.setText("Denver, CO")
    assert rv.selected_spend_cap() == 50.0
    assert rv.selected_home_city() == "Denver, CO"
    qtbot.mouseClick(rv.save_settings_btn, Qt.MouseButton.LeftButton)
    assert "Saved!" in rv.settings_feedback_label.text()
    assert "Denver, CO" in rv.settings_feedback_label.text()
    saved_cfg = cfg_store.load()
    assert saved_cfg["home_city"] == "Denver, CO"
    assert saved_cfg["monthly_spend_cap_usd"] == 50.0

    # Active voice timer appears on Dashboard
    assert dv.timers_count_pill.text() == "1 active"
    assert "Tea Steep" in dv.timers_list_label.text()
    assert "03:05" in dv.timers_list_label.text()

    # Fired voice timer pushes TIMER DONE PiP card to connected charm
    win.handle_fired_timers([{"id": "t1", "label": "Tea Steep", "duration_sec": 300}])
    assert sim_transport.active_card is not None
    assert sim_transport.active_card["title"] == "TIMER DONE"
    assert sim_transport.active_card["headline"] == "Tea Steep"

    # External mode change on charm syncs cleanly on poll tick
    sim_transport.set_mode("gemma")
    win._on_poll_tick()
    assert dv.avatar_widget.active_mode == "gemma"
    win.close()
