"""Unit tests for lyra-bridge: routing, search grounding, memory, cascade/budget/availability, timers, workspace, Hermes & voice."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from lyra_desktop.bridge import (
    AntigravityDispatcher,
    AntigravityQueueStore,
    AvailabilityTracker,
    BackendExecutor,
    ConversationMemory,
    EmbeddedBridgeServer,
    SmartIntentRouter,
    SpendLedger,
    TimerManager,
    build_lyra_system_prompt,
    build_pip_card,
    create_bridge_app,
    is_hermes_sidecar_active,
    is_timer_cancel_command,
    parse_timer_command,
    probe_backends,
    resolve_voice_mode,
)
from lyra_desktop.secrets_store import LocalConfigStore
from lyra_desktop.voice_pipeline import VoicePipelineError, encode_pcm16_to_ima_adpcm


def test_smart_intent_router_classifications() -> None:
    router = SmartIntentRouter()

    ag = router.classify("Refactor the firmware BLE handler and run pytest unit tests")
    assert ag.target_mode == "antigravity"
    assert ag.confidence >= 0.72

    # Spoken STT variants ("anti-gravity", "anti gravity", "handoff") route to antigravity
    assert router.classify("anti-gravity test. Confirm LyraVoice handoff arrived.").target_mode == "antigravity"
    assert router.classify("Send this to anti gravity right now").target_mode == "antigravity"
    assert router.classify("Please create a handoff for the desktop app").target_mode == "antigravity"

    gemma = router.classify("How many inches is 30 cm offline")
    assert gemma.target_mode == "gemma"

    gemini = router.classify("What is the weather and moon phase tonight in Seattle?")
    assert gemini.target_mode == "gemini"

    pinned = router.classify("Refactor repo", preferred_mode="gemma")
    assert pinned.target_mode == "gemma"
    assert pinned.confidence == 1.0


def test_sqlite_queue_persistence_across_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "queue.db"
    store1 = AntigravityQueueStore(db_path=db_path)
    t1 = store1.enqueue("Implement OTA signature verification", title="OTA verify")
    assert t1.status == "queued"

    store2 = AntigravityQueueStore(db_path=db_path)
    tasks = store2.list_tasks()
    assert len(tasks) == 1
    assert tasks[0].title == "OTA verify"

    updated = store2.update_status(t1.id, "dispatched", "Sent to harness", conversation_id="conv-123")
    assert updated is not None
    assert updated.conversation_id == "conv-123"
    assert store2.delete_task(t1.id) is True
    assert store2.list_tasks() == []


def test_dynamic_system_prompt_and_conversation_memory() -> None:
    sys_prompt = build_lyra_system_prompt(home_city="Austin, TX")
    assert "Current local date/time:" in sys_prompt
    assert "Austin, TX" in sys_prompt

    mem = ConversationMemory(max_turns=6, ttl_sec=300.0)
    t = 1000.0
    for i in range(8):
        mem.add_turn(f"Q{i}", f"A{i}", now=t + i)

    # Max 6 turns retained (oldest Q0, Q1 trimmed)
    msgs = mem.get_messages(now=t + 10.0)
    assert len(msgs) == 12
    assert msgs[0] == {"role": "user", "content": "Q2"}
    assert msgs[-1] == {"role": "assistant", "content": "A7"}

    gem_contents = mem.get_gemini_contents(now=t + 10.0)
    assert len(gem_contents) == 12
    assert gem_contents[0]["role"] == "user"
    assert gem_contents[1]["role"] == "model"
    assert mem.summary(now=t + 10.0) == {"turns": 6, "ttl_sec": 300}

    # All turns expire cleanly after 300s TTL
    assert mem.get_messages(now=t + 400.0) == []
    assert mem.summary(now=t + 400.0) == {"turns": 0, "ttl_sec": 300}


def test_hermes_sidecar_heartbeat_and_priority_0_dispatch(
    temp_queue_store: AntigravityQueueStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hb_path = tmp_path / "bridge_heartbeat.json"
    assert is_hermes_sidecar_active(hb_path) is False

    hb_path.write_text(json.dumps({"ls_reachable": True, "updated_epoch": time.time() - 90.0}), encoding="utf-8")
    assert is_hermes_sidecar_active(hb_path) is False

    hb_path.write_text(json.dumps({"ls_reachable": False, "updated_epoch": time.time()}), encoding="utf-8")
    assert is_hermes_sidecar_active(hb_path) is False

    hb_path.write_text(json.dumps({"ls_reachable": True, "updated_epoch": time.time()}), encoding="utf-8")
    assert is_hermes_sidecar_active(hb_path) is True

    task = temp_queue_store.enqueue("Audit firmware BLE reconnect edge cases", title="BLE audit")
    captured: dict[str, object] = {}

    def _fake_run(cmd: list[str], **kwargs: object) -> SimpleNamespace:
        captured["cmd"] = cmd
        captured["input"] = kwargs.get("input")
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "ok": True,
                    "job_id": "job-hermes-1",
                    "conversation_id": "conv-sidebar-88",
                    "status": "running",
                }
            ),
            stderr="",
        )

    monkeypatch.setattr("lyra_desktop.bridge.subprocess.run", _fake_run)
    dispatcher = AntigravityDispatcher(
        ls_address="127.0.0.1:44444",
        agy_binary="/usr/local/bin/agy",
        hermes_heartbeat_path=hb_path,
        hermes_python="/fake/gemma_agents/.venv/bin/python",
    )
    assert dispatcher.live_configured is True
    assert dispatcher.transport_kind == "hermes_sidecar"

    status, conv_id, summary = dispatcher.dispatch(task)
    assert status == "dispatched"
    assert conv_id == "conv-sidebar-88"
    assert summary == "Sent to Antigravity Desktop sidebar (conv-sidebar-88)"
    assert captured["cmd"][0] == "/fake/gemma_agents/.venv/bin/python"
    stdin_payload = json.loads(str(captured["input"]))
    assert stdin_payload == {"prompt": task.prompt, "title": task.title}

    m_status, m_conv, _ = dispatcher.dispatch(task, force_local_mock=True)
    assert m_status == "dispatched"
    assert m_conv.startswith("local-lyra-")


def test_dispatcher_local_mock_live_ls_and_agy_cli(
    temp_queue_store: AntigravityQueueStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = temp_queue_store.enqueue("Build firmware release checklist")

    local_dispatcher = AntigravityDispatcher(ls_address="", csrf_token="", agy_binary="", hermes_heartbeat_path="")
    assert local_dispatcher.live_configured is False
    status, conv_id, summary = local_dispatcher.dispatch(task)
    assert status == "dispatched"
    assert conv_id.startswith("local-lyra-")
    assert "local/mock" in summary

    captured: dict[str, object] = {}

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"conversation": {"id": "conv-live-999"}})

    mock_client = httpx.Client(transport=httpx.MockTransport(_mock_handler))
    live_dispatcher = AntigravityDispatcher(
        ls_address="127.0.0.1:44444",
        csrf_token="csrf-secret",
        project_id="proj-lyra",
        http_client=mock_client,
        agy_binary="/fake/bin/agy",
        hermes_heartbeat_path="",
    )
    status2, conv_id2, _ = live_dispatcher.dispatch(task)
    assert status2 == "dispatched"
    assert conv_id2 == "conv-live-999"
    assert captured["url"] == "http://127.0.0.1:44444/product.v1.ConversationService/CreateConversation"
    assert captured["headers"]["connect-protocol-version"] == "1"
    assert captured["headers"]["x-antigravity-csrf-token"] == "csrf-secret"
    assert captured["body"]["projectId"] == "proj-lyra"

    cli_calls: list[list[str]] = []

    def _fake_run(cmd: list[str], **kwargs: object) -> SimpleNamespace:
        cli_calls.append(cmd)
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"conversation_id": "agy-conv-42", "result": "Checklist verified cleanly."}),
            stderr="",
        )

    monkeypatch.setattr("lyra_desktop.bridge.subprocess.run", _fake_run)
    cli_dispatcher = AntigravityDispatcher(
        ls_address="",
        csrf_token="",
        agy_binary="/usr/local/bin/agy",
        hermes_heartbeat_path="",
    )
    assert cli_dispatcher.live_configured is True
    assert cli_dispatcher.transport_kind == "agy_cli"

    status3, conv_id3, summary3 = cli_dispatcher.dispatch(task)
    assert status3 == "completed"
    assert conv_id3 == "agy-conv-42"
    assert summary3 == "Checklist verified cleanly."
    assert cli_calls[0] == ["/usr/local/bin/agy", "--print", "--output-format", "json", task.prompt]

    def _fake_timeout(cmd: list[str], **kwargs: object) -> SimpleNamespace:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=5.0)

    monkeypatch.setattr("lyra_desktop.bridge.subprocess.run", _fake_timeout)
    t_status, _, t_summary = cli_dispatcher.dispatch(task)
    assert t_status == "failed"
    assert "timed out" in t_summary.lower()

    m_status, m_conv_id, _ = cli_dispatcher.dispatch(task, force_local_mock=True)
    assert m_status == "dispatched"
    assert m_conv_id.startswith("local-lyra-")


def test_backend_executor_gemma_ollama_mock_with_memory_and_city(
    temp_queue_store: AntigravityQueueStore,
    tmp_path: Path,
) -> None:
    captured_bodies: list[dict[str, object]] = []

    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_bodies.append(body)
        return httpx.Response(
            200,
            json={
                "model": "gemma4:12b",
                "message": {"role": "assistant", "content": "There are 12 inches in a foot!"},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(_ollama_handler))
    cfg_store = LocalConfigStore(path=tmp_path / "config.json")
    cfg_store.save(home_city="Austin, TX")
    executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=AntigravityDispatcher(ls_address="", agy_binary="", hermes_heartbeat_path=""),
        config_store=cfg_store,
        ollama_url="http://127.0.0.1:11434",
        http_client=client,
    )

    result = executor.execute("How many inches are in a foot?", preferred_mode="gemma")
    assert result.ok is True
    assert result.target_mode == "gemma"
    assert result.model_used == "gemma4:12b"
    assert "12 inches" in result.response_text
    assert result.card_kind == "fact"
    assert result.card_title == "Local Gemma"
    assert result.card_headline == "12 inches"
    assert result.card_subtitle == "1 foot = 12 inches"
    assert len(result.card_headline) <= 22
    assert len(result.card_subtitle) <= 48
    assert "Austin, TX" in captured_bodies[0]["messages"][0]["content"]
    assert "Current local date/time:" in captured_bodies[0]["messages"][0]["content"]

    # Follow-up turn receives prior Q&A in Ollama messages
    executor.execute("What about two feet?", preferred_mode="gemma")
    assert len(captured_bodies[1]["messages"]) == 4
    assert captured_bodies[1]["messages"][1] == {"role": "user", "content": "How many inches are in a foot?"}
    assert captured_bodies[1]["messages"][2] == {"role": "assistant", "content": "There are 12 inches in a foot!"}


def test_backend_executor_gemini_grounding_400_retry_429_and_spend_cap_cascade(
    temp_queue_store: AntigravityQueueStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    cfg_store = LocalConfigStore(path=tmp_path / "config.json")
    dispatcher = AntigravityDispatcher(ls_address="", agy_binary="", hermes_heartbeat_path="")

    # 1. Missing API key returns clean ok=False
    no_key_executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=dispatcher,
        config_store=cfg_store,
    )
    missing = no_key_executor.execute("What is the weather tonight?", preferred_mode="gemini")
    assert missing.ok is False
    assert missing.target_mode == "gemini"
    assert missing.card_kind == "error"
    assert missing.card_title == "Gemini 4 Helium"
    assert "API key" in missing.error

    # 2. Grounding tools sent on first call; HTTP 400 automatically retries once without tools
    cfg_store.save(gemini_api_key="test-gemini-secret-key", home_city="Austin, TX")
    gemini_bodies: list[dict[str, object]] = []
    captured_headers: list[dict[str, str]] = []

    def _retry_400_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        gemini_bodies.append(body)
        captured_headers.append(dict(request.headers))
        if "tools" in body:
            return httpx.Response(400, json={"error": {"message": "Search tool not supported"}})
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "Tonight is clear with a waxing gibbous moon."}]}}],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 20},
            },
        )

    retry_executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=dispatcher,
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_retry_400_handler)),
    )
    res_ok = retry_executor.execute("Moon phase tonight?", preferred_mode="gemini")
    assert res_ok.ok is True
    assert res_ok.target_mode == "gemini"
    assert res_ok.card_title == "Gemini 4 Helium"
    assert "waxing gibbous" in res_ok.response_text
    assert len(gemini_bodies) == 2
    assert gemini_bodies[0]["tools"] == [{"google_search": {}}]
    assert "tools" not in gemini_bodies[1]
    assert captured_headers[0]["x-goog-api-key"] == "test-gemini-secret-key"
    assert "Austin, TX" in gemini_bodies[0]["systemInstruction"]["parts"][0]["text"]

    # 3. Grounding-specific HTTP 429 retries SAME model without `tools` and stays on GEMINI 4 HELIUM
    g429_calls: list[tuple[str, bool]] = []

    def _grounding_429_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content.decode("utf-8"))
        has_tools = "tools" in body
        g429_calls.append((url, has_tools))
        if has_tools:
            return httpx.Response(429, json={"error": {"message": "You exceeded your current quota"}})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "The Buffalo Bills play in the AFC East!"}]}}]},
        )

    g429_tracker = AvailabilityTracker()
    g429_executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=dispatcher,
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_grounding_429_handler)),
        availability_tracker=g429_tracker,
    )
    res_g429 = g429_executor.execute("Tell me about the Buffalo Bills", preferred_mode="gemini")
    assert res_g429.ok is True
    assert res_g429.target_mode == "gemini"
    assert res_g429.model_used == "gemini-4-helium"
    assert res_g429.card_title == "Gemini 4 Helium"
    assert g429_calls[0][1] is True and g429_calls[1][1] is False
    assert g429_tracker.is_in_cooldown("gemini_grounding") is True
    assert g429_tracker.is_in_cooldown("gemini") is False

    # 4. Multi-model Gemini Cloud cascade (gemini-4-helium 429 -> gemini-3.5-flash-lite 200)
    cloud_cascade_urls: list[str] = []

    def _cloud_cascade_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        cloud_cascade_urls.append(url)
        if "gemini-4-helium" in url:
            return httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Backup Gemini Cloud answered!"}]}}]},
        )

    cloud_exec = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=dispatcher,
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_cloud_cascade_handler)),
    )
    res_cloud = cloud_exec.execute("Explain auroras", preferred_mode="gemini")
    assert res_cloud.ok is True
    assert res_cloud.target_mode == "gemini"
    assert res_cloud.model_used == "gemini-3.5-flash-lite"
    assert res_cloud.card_title == "Gemini Cloud"
    assert "Backup Gemini Cloud answered!" in res_cloud.response_text
    assert any("gemini-4-helium" in u for u in cloud_cascade_urls)
    assert any("gemini-3.5-flash-lite" in u for u in cloud_cascade_urls)

    # 5. All Gemini models hit transient RPM 429 -> 60s cooldown + Local Gemma 4 (12b) cascade
    called_urls: list[str] = []

    def _cascade_429_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        called_urls.append(url)
        if "generativelanguage.googleapis.com" in url:
            return httpx.Response(429, json={"error": {"message": "Rate limit exceeded per minute"}})
        return httpx.Response(
            200,
            json={"model": "gemma4:12b", "message": {"role": "assistant", "content": "Local Gemma took over!"}},
        )

    tracker = AvailabilityTracker(default_cooldown_sec=900)
    cascade_executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=dispatcher,
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_cascade_429_handler)),
        availability_tracker=tracker,
    )
    res_429 = cascade_executor.execute("What is the Thunder score?", preferred_mode="gemini")
    assert res_429.ok is True
    assert res_429.target_mode == "gemma"
    assert res_429.model_used == "gemma4:12b"
    assert res_429.card_title == "Local Gemma"
    assert "Local Gemma took over!" in res_429.response_text
    rem_sec, _ = tracker.get_cooldown_remaining("gemini")
    assert 0 < rem_sec <= 60
    assert any("generativelanguage.googleapis.com" in u for u in called_urls)
    assert any("/api/chat" in u for u in called_urls)

    # Daily/RPD 429 sets 900s cooldown
    def _daily_429_handler(request: httpx.Request) -> httpx.Response:
        if "generativelanguage.googleapis.com" in str(request.url):
            return httpx.Response(
                429,
                json={"error": {"message": "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel"}},
            )
        return httpx.Response(
            200,
            json={"model": "gemma4:12b", "message": {"role": "assistant", "content": "Local Gemma daily fallback"}},
        )

    daily_tracker = AvailabilityTracker(default_cooldown_sec=900)
    daily_exec = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=dispatcher,
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_daily_429_handler)),
        availability_tracker=daily_tracker,
    )
    daily_exec.execute("Explain gravity", preferred_mode="gemini")
    daily_rem, _ = daily_tracker.get_cooldown_remaining("gemini")
    assert daily_rem > 600

    # Next Gemini call while in cooldown cascades directly to Gemma without calling Gemini HTTP
    called_urls.clear()
    res_cd = cascade_executor.execute("When's their next game?", preferred_mode="gemini")
    assert res_cd.ok is True
    assert res_cd.target_mode == "gemma"
    assert not any("generativelanguage.googleapis.com" in u for u in called_urls)

    # 4. Monthly spend cap reached cascades directly to Local Gemma without calling Gemini HTTP
    ledger = SpendLedger(db_path=tmp_path / "cap.db")
    ledger.record_spend("llm", "gemini-4-helium", 25.0)
    cfg_store.save(monthly_spend_cap_usd=20.0)
    cap_urls: list[str] = []

    def _cap_handler(request: httpx.Request) -> httpx.Response:
        cap_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={"model": "gemma4:12b", "message": {"role": "assistant", "content": "Under budget via Local Gemma!"}},
        )

    cap_executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=dispatcher,
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_cap_handler)),
        spend_ledger=ledger,
    )
    res_cap = cap_executor.execute("Explain black holes", preferred_mode="gemini")
    assert res_cap.ok is True
    assert res_cap.target_mode == "gemma"
    assert res_cap.card_title == "Local Gemma"
    assert not any("generativelanguage.googleapis.com" in u for u in cap_urls)


def test_voice_timers_parsing_execution_and_workspace_lookup(
    temp_queue_store: AntigravityQueueStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert parse_timer_command("set a 5 minute timer") == (300, "")
    assert parse_timer_command("timer for 30 seconds") == (30, "")
    assert parse_timer_command("set a two minute timer for pasta") == (120, "pasta")
    assert parse_timer_command("how tall is mount everest") is None

    tm = TimerManager()
    cfg_store = LocalConfigStore(path=tmp_path / "config.json")
    executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=AntigravityDispatcher(ls_address="", agy_binary="", hermes_heartbeat_path=""),
        config_store=cfg_store,
        timer_manager=tm,
    )

    # Timer executes locally with zero cloud calls even if charm is in Gemini mode
    res = executor.execute("Set a 5 minute timer", preferred_mode="gemini")
    assert res.ok is True
    assert res.model_used == "local-timer"
    assert res.card_kind == "timer"
    assert res.card_title == "Timer Set"
    assert res.card_headline == "5:00"
    assert res.card_subtitle == "Running on Bridge"
    assert "5 min" in res.response_text
    assert len(tm.list_active()) == 1

    # Mocked Google Calendar, Gmail & Google Drive quick lookup
    monkeypatch.setattr("lyra_desktop.bridge.lookup_google_calendar", lambda *a, **kw: "1 event today: 10:00 AM: Team Standup.")
    cal_res = executor.execute("What's on my calendar today?", preferred_mode="gemma")
    assert cal_res.ok is True
    assert cal_res.model_used == "gcalendar-cli"
    assert cal_res.card_kind == "calendar"
    assert cal_res.card_title == "Calendar"
    assert "Team Standup" in cal_res.response_text

    monkeypatch.setattr("lyra_desktop.bridge.lookup_gmail_unread", lambda: "You have 2 unread emails: Airline - Flight receipt; Team - Design review.")
    mail_res = executor.execute("Check my unread emails", preferred_mode="gemini")
    assert mail_res.ok is True
    assert mail_res.model_used == "gmail-cli"
    assert mail_res.card_kind == "gmail"
    assert mail_res.card_title == "Gmail"
    assert "Flight receipt" in mail_res.response_text

    monkeypatch.setattr("lyra_desktop.bridge.lookup_google_drive", lambda *a, **kw: "Your recent Google Drive files are: budget.xlsx, roadmap.pdf.")
    drive_res = executor.execute("What are my recent Google Drive files?", preferred_mode="gemini")
    assert drive_res.ok is True
    assert drive_res.model_used == "gdrive-cli"
    assert drive_res.card_kind == "drive"
    assert drive_res.card_title == "Google Drive"
    assert "budget.xlsx" in drive_res.response_text

    monkeypatch.setattr("lyra_desktop.bridge.lookup_google_tasks", lambda *a, **kw: "You have 2 open tasks: Buy milk; Pay bill.")
    tasks_res = executor.execute("What's on my tasks list?", preferred_mode="gemma")
    assert tasks_res.ok is True
    assert tasks_res.model_used == "google-tasks-oauth"
    assert tasks_res.card_kind == "tasks"
    assert tasks_res.card_title == "Google Tasks"
    assert "Buy milk" in tasks_res.response_text

    # Natural phrasing cues trigger calendar, tasks, drive, and email upgrades from gemma mode
    assert resolve_voice_mode("What's on my calendar next Thursday?", current_mode="gemma") == "gemini"
    assert resolve_voice_mode("What's on my schedule next week?", current_mode="gemma") == "gemini"
    assert resolve_voice_mode("Show my to-do list", current_mode="gemma") == "gemini"
    assert resolve_voice_mode("Check my email", current_mode="gemma") == "gemini"


def test_workspace_cli_parsers_and_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lyra_desktop.bridge import (
        _format_calendar_events_json,
        _parse_gmail_search_table,
        lookup_gmail_unread,
        lookup_google_calendar,
        lookup_google_drive,
    )
    from lyra_desktop.workspace_connectors import GoogleWorkspaceClient

    empty_ws = GoogleWorkspaceClient(
        calendar_drive_tokens=(tmp_path / "missing_cal.json",),
        tasks_tokens=(tmp_path / "missing_tasks.json",),
        gmail_token_path=tmp_path / "missing_gmail.json",
    )
    monkeypatch.setattr("lyra_desktop.bridge.get_default_workspace_client", lambda: empty_ws)
    monkeypatch.setattr("lyra_desktop.workspace_connectors.shutil.which", lambda name: None)

    cal_json = json.dumps(
        [
            {"summary": "All Day Banner", "start": {"date": "2026-12-19"}},
            {"summary": "Dentist", "start": {"dateTime": "2026-12-19T15:00:00-06:00"}},
        ]
    )
    formatted_cal = _format_calendar_events_json(cal_json, day_label="today")
    assert "Dentist" in formatted_cal
    assert formatted_cal.index("Dentist") < formatted_cal.index("All Day Banner")

    gmail_table = (
        "ID                From                            Subject                                   Date\n"
        "----------------  ------------------------------  ----------------------------------------  ----\n"
        "1a2916feeddc3570  Google Payments <payments@g..   Auto-reload confirmed                     Sat\n"
        "1a291004203d8530  Alice Smith <alice@ex.com>      Project kickoff                           Sun\n"
    )
    formatted_mail = _parse_gmail_search_table(gmail_table)
    assert "2 unread emails" in formatted_mail
    assert "Google Payments - Auto-reload confirmed" in formatted_mail
    assert "Alice Smith - Project kickoff" in formatted_mail

    captured_cmds: list[list[str]] = []

    class _FakeProc:
        def __init__(self, stdout: str) -> None:
            self.returncode = 0
            self.stdout = stdout
            self.stderr = ""

    def _fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        captured_cmds.append(cmd)
        if cmd[0].endswith("gcalendar"):
            return _FakeProc(cal_json)
        if cmd[0].endswith("gmail"):
            return _FakeProc(gmail_table)
        return _FakeProc(json.dumps([{"name": "Q4_Budget.xlsx", "id": "123"}]))

    monkeypatch.setattr("lyra_desktop.bridge.shutil.which", lambda name: f"/fake/bin/{name}")
    monkeypatch.setattr("lyra_desktop.bridge.subprocess.run", _fake_run)

    assert "Dentist" in (lookup_google_calendar(prompt="What is on my calendar today?") or "")
    assert captured_cmds[-1] == ["/fake/bin/gcalendar", "readonly", "today", "--json"]

    assert "Dentist" in (lookup_google_calendar(prompt="What is on my calendar tomorrow?") or "")
    assert captured_cmds[-1][:4] == ["/fake/bin/gcalendar", "readonly", "events", "--date"]

    assert "Google Payments" in (lookup_gmail_unread() or "")
    assert captured_cmds[-1] == ["/fake/bin/gmail", "readonly", "search", "is:unread", "--max", "5"]

    assert "Q4_Budget.xlsx" in (lookup_google_drive(prompt="Show my recent Google Drive files") or "")
    assert captured_cmds[-1] == ["/fake/bin/gdrive", "readonly", "recent", "--max", "5", "--json"]

    assert "Q4_Budget.xlsx" in (lookup_google_drive(prompt="Search Google Drive for Q4 Budget") or "")
    assert captured_cmds[-1] == ["/fake/bin/gdrive", "readonly", "search", "--name-contains", "Q4 Budget", "--max", "5", "--json"]


def test_probe_backends_unified_availability_budget_and_workspace_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)

    cfg_store = LocalConfigStore(path=tmp_path / "config.json")
    cfg_store.save(
        gemini_api_key="stored-key-xyz",
        ollama_model="gemma4:12b",
        gemini_model="gemini-4-helium",
        monthly_spend_cap_usd=20.0,
    )
    ledger = SpendLedger(db_path=tmp_path / "ledger.db")
    ledger.record_spend("llm", "gemini-4-helium", 0.05)

    tracker = AvailabilityTracker()
    tracker.mark_cooldown("tts_ursa", cooldown_sec=600, detail="Quota exceeded (429)")

    tm = TimerManager()
    tm.create(120, label="Tea")
    mem = ConversationMemory()
    mem.add_turn("Hi", "Hello!")

    monkeypatch.setattr("lyra_desktop.bridge.find_agy_binary", lambda: "/home/user/.local/bin/agy")
    monkeypatch.setattr("lyra_desktop.bridge.find_local_tts_command", lambda: ["/usr/bin/uvx", "--from", "edge-tts", "edge-tts"])

    def _tags_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"models": [{"name": "gemma4:26b"}, {"name": "gemma4:12b"}, {"name": "qwen3:8b"}]},
        )

    real_client_cls = httpx.Client
    monkeypatch.setattr(
        "lyra_desktop.bridge.httpx.Client",
        lambda timeout=0.8: real_client_cls(transport=httpx.MockTransport(_tags_handler)),
    )

    hb_path = tmp_path / "bridge_heartbeat.json"
    hb_path.write_text(json.dumps({"ls_reachable": True, "updated_epoch": time.time()}), encoding="utf-8")

    info = probe_backends(
        ollama_url="http://127.0.0.1:11434",
        config_store=cfg_store,
        hermes_heartbeat_path=hb_path,
        availability_tracker=tracker,
        spend_ledger=ledger,
        timer_manager=tm,
        memory=mem,
    )
    assert info["ollama"]["online"] is True
    assert info["antigravity"]["detail"] == "Hermes Desktop Bridge (Sidebar Live)"

    avail = info["availability"]
    assert set(avail.keys()) == {"gemini", "tts_ursa", "tts_aoede", "tts_local", "gemma", "antigravity"}
    assert avail["gemini"]["available"] is True and avail["gemini"]["status"] == "ready"
    assert avail["tts_ursa"]["available"] is False and avail["tts_ursa"]["status"] == "cooldown"
    assert avail["tts_ursa"]["cooldown_sec"] > 0
    assert avail["tts_aoede"]["available"] is True and avail["tts_aoede"]["status"] == "ready"
    assert avail["tts_local"]["available"] is True and avail["tts_local"]["status"] == "ready"
    assert avail["gemma"]["available"] is True
    assert avail["antigravity"]["available"] is True

    assert info["budget"]["monthly_cap_usd"] == 20.0
    assert info["budget"]["estimated_month_usd"] == pytest.approx(0.05)
    assert info["budget"]["month_calls"] == 1
    assert info["budget"]["cap_reached"] is False
    assert len(info["timers"]) == 1
    assert info["memory"] == {"turns": 1, "ttl_sec": 300}
    for key in (
        "calendar_oauth",
        "calendar_count",
        "drive_oauth",
        "tasks_oauth",
        "gmail_oauth",
        "gcalendar_available",
        "gmail_available",
        "gdrive_available",
        "tasks_available",
    ):
        assert key in info["workspace"]


def test_fastapi_bridge_endpoints_query_voice_tts_timers_and_budget(
    temp_queue_store: AntigravityQueueStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"model": "gemma4:12b", "message": {"role": "assistant", "content": "Confirmed—12 inches make a foot! ✨"}},
        )

    cfg_store = LocalConfigStore(path=tmp_path / "config.json")
    cfg_store.save(gemini_api_key="test-voice-key")
    dispatcher = AntigravityDispatcher(ls_address="", csrf_token="", agy_binary="", hermes_heartbeat_path="")
    router = SmartIntentRouter()
    executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=router,
        dispatcher=dispatcher,
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_ollama_handler)),
    )
    app = create_bridge_app(
        queue_store=temp_queue_store,
        router=router,
        dispatcher=dispatcher,
        config_store=cfg_store,
        executor=executor,
    )

    server = EmbeddedBridgeServer(app)
    assert server.host == "0.0.0.0"
    assert server.port == 8765

    client = TestClient(app)

    assert client.get("/health").status_code == 200

    # POST /config/budget updates monthly spend cap & home city cleanly without leaking API key
    bud = client.post("/config/budget", json={"monthly_spend_cap_usd": 35.0, "home_city": "Austin, TX"})
    assert bud.status_code == 200
    assert bud.json()["budget"]["monthly_cap_usd"] == 35.0
    assert bud.json()["config"]["home_city"] == "Austin, TX"
    assert "gemini_api_key" not in bud.json()["config"]

    # Timer CRUD + fired polling
    created_t = client.post("/timers", json={"duration_sec": 1, "label": "Quick Brew"})
    assert created_t.status_code == 200
    tid = created_t.json()["timer"]["id"]
    assert len(client.get("/timers").json()["timers"]) == 1

    # Force timer expiration and verify GET /timers/fired delivers it once
    executor.timer_manager._timers[tid].fires_at_epoch = time.time() - 5.0
    fired = client.get("/timers/fired").json()["fired"]
    assert len(fired) == 1 and fired[0]["id"] == tid
    assert client.get("/timers/fired").json()["fired"] == []

    t2 = client.post("/timers", json={"duration_sec": 60, "label": "Delete Me"}).json()["timer"]["id"]
    assert client.delete(f"/timers/{t2}").status_code == 200
    assert client.delete(f"/timers/{t2}").status_code == 404

    # POST /query
    queried = client.post(
        "/query",
        json={"prompt": "How many inches are in a foot?", "preferred_mode": "gemma", "ollama_model": "gemma4:12b"},
    )
    assert queried.status_code == 200
    q_body = queried.json()
    assert q_body["ok"] is True
    assert q_body["card_kind"] == "fact"
    assert q_body["card_title"] == "Local Gemma"
    assert q_body["card"] == {
        "kind": "fact",
        "title": "Local Gemma",
        "value": "12 inches",
        "subtitle": "1 foot = 12 inches",
    }

    # Mock STT and TTS for POST /voice and POST /tts
    tts_calls: list[str] = []
    monkeypatch.setattr(
        "lyra_desktop.bridge.transcribe_audio",
        lambda audio_bytes, api_key, is_wav=False: "How many inches are in a foot?",
    )

    def _fake_tts(text: str, api_key: str, **kwargs: object) -> bytes:
        tts_calls.append(text)
        return b"\x01\x00\x02\x00" * 64

    monkeypatch.setattr("lyra_desktop.bridge.synthesize_ursa_pcm16", _fake_tts)

    tts_resp = client.post("/tts", json={"text": "Hello from Ursa"})
    assert tts_resp.status_code == 200
    assert tts_resp.content == b"\x01\x00\x02\x00" * 64
    assert tts_calls[-1] == "Hello from Ursa"

    voice_resp = client.post(
        "/voice",
        content=b"\x00\x00\x10\x00" * 32,
        headers={"Content-Type": "audio/L16"},
    )
    assert voice_resp.status_code == 200
    assert voice_resp.headers["x-lyra-mode"] == "gemma"
    assert "Confirmed - 12 inches make a foot!" in voice_resp.headers["x-lyra-reply"]
    assert voice_resp.headers["x-lyra-card-kind"] == "fact"
    assert voice_resp.headers["x-lyra-card-title"] == "Local Gemma"
    assert voice_resp.headers["x-lyra-card-value"] == "12 inches"
    assert voice_resp.headers["x-lyra-card-sub"] == "1 foot = 12 inches"
    assert voice_resp.headers["x-lyra-card-headline"] == "12 inches"
    assert voice_resp.headers["x-lyra-card-subtitle"] == "1 foot = 12 inches"
    voice_resp.headers["x-lyra-reply"].encode("ascii")

    # current_mode="gemma" keeps general 7-word questions on Local Gemma (never leaking to Gemini Cloud!)
    assert resolve_voice_mode("Could you tell me what a potato is?", current_mode="gemma") == "gemma"
    assert resolve_voice_mode("What is the Buffalo Bills record this season?", current_mode="gemma") == "gemini"
    assert resolve_voice_mode("Refactor the firmware repo", current_mode="gemma") == "antigravity"

    # POST /voice accepts 4-bit IMA-ADPCM (audio/x-ima-adpcm) and keeps gemma prompts local
    adpcm_payload = encode_pcm16_to_ima_adpcm(b"\x00\x00\x10\x00\x20\x00\x10\x00" * 16)
    monkeypatch.setattr(
        "lyra_desktop.bridge.transcribe_audio",
        lambda audio_bytes, api_key, is_wav=False: "Could you tell me what a potato is?",
    )
    adpcm_resp = client.post(
        "/voice",
        content=adpcm_payload,
        headers={"Content-Type": "audio/x-ima-adpcm", "X-Lyra-Current-Mode": "gemma"},
    )
    assert adpcm_resp.status_code == 200
    assert adpcm_resp.headers["x-lyra-mode"] == "gemma"
    assert adpcm_resp.headers["x-lyra-card-title"] == "Local Gemma"

    # Malformed short ADPCM returns clean HTTP 400
    bad_adpcm = client.post("/voice", content=b"\x01\x02", headers={"Content-Type": "audio/x-ima-adpcm"})
    assert bad_adpcm.status_code == 400

    # Restore STT mock for degraded TTS test below
    monkeypatch.setattr(
        "lyra_desktop.bridge.transcribe_audio",
        lambda audio_bytes, api_key, is_wav=False: "How many inches are in a foot?",
    )

    # Degraded empty-PCM HTTP 200 fallback when all TTS tiers fail
    def _failing_tts(text: str, api_key: str, **kwargs: object) -> bytes:
        raise VoicePipelineError("All TTS tiers failed")

    monkeypatch.setattr("lyra_desktop.bridge.synthesize_ursa_pcm16", _failing_tts)
    degraded_resp = client.post("/voice", content=b"\x00\x00\x10\x00" * 32, headers={"Content-Type": "audio/L16"})
    assert degraded_resp.status_code == 200
    assert degraded_resp.content == b""
    assert degraded_resp.headers["x-lyra-card-kind"] == "fact"
    assert degraded_resp.headers["x-lyra-card-title"] == "Local Gemma"
    assert degraded_resp.headers["x-lyra-card-value"] == "12 inches"

    # Queue endpoints
    routed = client.post("/route", json={"prompt": "Fix bug in firmware repo and run pytest", "auto_enqueue": True})
    assert routed.status_code == 200
    task_id = routed.json()["enqueued_task_id"]
    assert isinstance(task_id, int)
    assert client.post(f"/queue/{task_id}/dispatch").json()["task"]["status"] == "dispatched"
    assert client.delete(f"/queue/{task_id}").status_code == 200
    assert client.get("/queue").json()["tasks"] == []


def test_tailscale_funnel_token_auth_middleware(
    temp_queue_store: AntigravityQueueStore,
    tmp_path: Path,
) -> None:
    cfg_store = LocalConfigStore(path=tmp_path / "config.json")
    token = cfg_store.ensure_bridge_auth_token()
    assert len(token) == 64
    cfg_store.save(tailscale_bridge_url="https://my-host.tail00000.ts.net")

    dispatcher = AntigravityDispatcher(ls_address="", csrf_token="", agy_binary="", hermes_heartbeat_path="")
    app = create_bridge_app(queue_store=temp_queue_store, dispatcher=dispatcher, config_store=cfg_store)
    client = TestClient(app)

    # Direct unproxied local access succeeds without token
    local_resp = client.get("/timers")
    assert local_resp.status_code == 200

    # Tailscale Funnel proxied request WITHOUT token is hard-rejected (HTTP 401)
    unauth = client.get("/timers", headers={"Tailscale-Funnel-Request": "?1"})
    assert unauth.status_code == 401

    # Proxied request with wrong token is rejected (HTTP 401)
    wrong = client.get(
        "/timers",
        headers={"X-Forwarded-For": "203.0.113.10", "X-Lyra-Token": "wrong-token"},
    )
    assert wrong.status_code == 401

    # Proxied request with valid X-Lyra-Token succeeds (HTTP 200)
    ok_hdr = client.get(
        "/timers",
        headers={"Tailscale-Funnel-Request": "?1", "X-Lyra-Token": token},
    )
    assert ok_hdr.status_code == 200

    # Proxied request with valid Authorization: Bearer succeeds (HTTP 200)
    ok_bearer = client.get(
        "/timers",
        headers={"X-Forwarded-Host": "my-host.tail00000.ts.net", "Authorization": f"Bearer {token}"},
    )
    assert ok_bearer.status_code == 200

    # /health stays accessible for liveness checks
    assert client.get("/health", headers={"Tailscale-Funnel-Request": "?1"}).status_code == 200

    # /config/budget never leaks bridge_auth_token
    bud = client.post(
        "/config/budget",
        json={"home_city": "Austin, TX"},
        headers={"Tailscale-Funnel-Request": "?1", "X-Lyra-Token": token},
    )
    assert bud.status_code == 200
    assert "bridge_auth_token" not in bud.json()["config"]
    assert "gemini_api_key" not in bud.json()["config"]


def test_build_pip_card_timer_weather_fact_and_markdown_stripping() -> None:
    # 1. Timers (labeled, unlabeled, short seconds, >= 1h)
    tea_card = build_pip_card(
        "Set a 2 minute timer for tea",
        "Set a 2 min timer for tea.",
        "timer",
        connector_meta={"kind": "timer", "duration_sec": 120, "label": "tea"},
    )
    assert tea_card == {
        "kind": "timer",
        "title": "Timer Set",
        "value": "2:00",
        "subtitle": "tea",
    }

    short_card = build_pip_card(
        "Start a 15 second timer",
        "Timer set for 15 sec.",
        "timer",
        connector_meta={"kind": "timer", "duration_sec": 15, "label": ""},
    )
    assert short_card == {
        "kind": "timer",
        "title": "Timer Set",
        "value": "0:15",
        "subtitle": "Running on Bridge",
    }

    hour_card = build_pip_card(
        "Set a 1 hour 5 minute timer for roast",
        "Set a 1 hr 5 min timer for roast.",
        "timer",
        connector_meta={"kind": "timer", "duration_sec": 3900, "label": "roast"},
    )
    assert hour_card["value"] == "1:05:00"
    assert hour_card["subtitle"] == "roast"

    # 2. Gemini AI Pro Weather (degree symbol stripped to ASCII, city from home_city & explicit prompt)
    wx_home = build_pip_card(
        "What is the weather tonight?",
        "Tonight in Austin, it's currently 58°F and clear, dipping to a low of 43°F with a light south wind.",
        "gemini",
        connector_meta={"model": "gemini-4-helium", "home_city": "Austin, TX"},
    )
    assert wx_home == {
        "kind": "weather",
        "title": "Austin Weather",
        "value": "58F - Clear",
        "subtitle": "Low 43F - Light south wind",
    }
    for field in wx_home.values():
        field.encode("ascii")
        assert "\u00b0" not in field

    wx_seattle = build_pip_card(
        "What's the weather in Seattle tomorrow?",
        "Tomorrow in Seattle will be 52°F and rainy with a high of 56°F, a low of 45°F, and an 80% chance of rain.",
        "gemini",
        connector_meta={"model": "gemini-4-helium", "home_city": "Austin, TX"},
    )
    assert wx_seattle["kind"] == "weather"
    assert wx_seattle["title"] == "Seattle Weather"
    assert wx_seattle["value"] == "52F - Rain"
    assert "High 56F / Low 45F" in wx_seattle["subtitle"]
    assert "80% rain" in wx_seattle["subtitle"]

    wx_decade = build_pip_card(
        "What is the weather tonight?",
        "Expect mostly clear skies with temperatures dipping into the low 40s and calm winds.",
        "gemini",
        connector_meta={"model": "gemini-4-helium", "home_city": "Denver, CO"},
    )
    assert wx_decade["kind"] == "weather"
    assert wx_decade["title"] == "Denver Weather"
    assert "40s F" in wx_decade["value"]
    assert "Mostly Clear" in wx_decade["value"]
    assert len(wx_decade["value"]) <= 22

    # 3. Local Gemma factual & conversion answers + markdown/filler stripping
    inch_card = build_pip_card(
        "How many inches are in a foot?",
        "**Sure!** There are **12 inches** in a foot! ✨",
        "gemma",
        connector_meta={"model": "gemma4:12b"},
    )
    assert inch_card == {
        "kind": "fact",
        "title": "Local Gemma",
        "value": "12 inches",
        "subtitle": "1 foot = 12 inches",
    }

    conv_card = build_pip_card(
        "Convert 30 cm to inches",
        "30 centimeters is approximately 11.81 inches.",
        "gemma",
        connector_meta={"model": "gemma4:12b"},
    )
    assert conv_card["kind"] == "fact"
    assert conv_card["title"] == "Local Gemma"
    assert conv_card["value"] == "11.81 inches"
    assert len(conv_card["subtitle"]) <= 48

    general_gemma = build_pip_card(
        "Tell me about potatoes",
        "Sure! **Potatoes** are starchy root vegetables native to the Americas.",
        "gemma",
        connector_meta={"model": "gemma4:12b"},
    )
    assert general_gemma["kind"] == "gemma"
    assert general_gemma["title"] == "Local Gemma"
    assert "**" not in general_gemma["value"]
    assert not general_gemma["value"].lower().startswith("sure")
    assert len(general_gemma["value"]) <= 22
    assert len(general_gemma["subtitle"]) <= 48


def test_sqlite_timer_manager_persistence_across_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "timers.db"
    tm1 = TimerManager(db_path=db_path)
    t1 = tm1.create(120, label="tea", now_epoch=1000.0)
    t2 = tm1.create(15, label="stretch", now_epoch=1000.0)

    # Reopen from SQLite -> both active timers restored with exact IDs and fire times
    tm2 = TimerManager(db_path=db_path)
    active = tm2.list_active(now_epoch=1005.0)
    assert [item["id"] for item in active] == [t2.id, t1.id]
    assert active[0]["label"] == "stretch"
    assert active[0]["remaining_sec"] == 10

    # Firing t2 acknowledges it in SQLite so a third reopen does not refire it
    fired = tm2.pop_fired(now_epoch=1020.0)
    assert len(fired) == 1 and fired[0]["id"] == t2.id

    tm3 = TimerManager(db_path=db_path)
    assert [item["id"] for item in tm3.list_active(now_epoch=1025.0)] == [t1.id]
    assert tm3.pop_fired(now_epoch=1025.0) == []

    # Deleting t1 persists removal across reopen
    assert tm3.delete(t1.id) is True
    tm4 = TimerManager(db_path=db_path)
    assert tm4.list_active(now_epoch=1030.0) == []


def test_voice_test_prompt_header_and_structured_pip_cards(
    temp_queue_store: AntigravityQueueStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "generativelanguage.googleapis.com" in url:
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": "Tonight in Austin, it's currently 58°F and clear, dipping to a low of 43°F with a light south wind."
                                    }
                                ]
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"model": "gemma4:12b", "message": {"role": "assistant", "content": "There are 12 inches in a foot!"}},
        )

    cfg_store = LocalConfigStore(path=tmp_path / "config.json")
    token = cfg_store.ensure_bridge_auth_token()
    cfg_store.save(gemini_api_key="test-key-pip", home_city="Austin, TX")
    dispatcher = AntigravityDispatcher(ls_address="", csrf_token="", agy_binary="", hermes_heartbeat_path="")
    executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=dispatcher,
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_handler)),
    )
    app = create_bridge_app(
        queue_store=temp_queue_store,
        dispatcher=dispatcher,
        config_store=cfg_store,
        executor=executor,
    )
    monkeypatch.setattr("lyra_desktop.bridge.synthesize_ursa_pcm16", lambda *a, **kw: b"\x01\x00" * 32)
    client = TestClient(app)

    # 1. Timer via X-Lyra-Test-Prompt (no audio body required)
    timer_resp = client.post("/voice", headers={"X-Lyra-Test-Prompt": "Set a 2 minute timer for tea"})
    assert timer_resp.status_code == 200
    assert timer_resp.headers["x-lyra-card-kind"] == "timer"
    assert timer_resp.headers["x-lyra-card-title"] == "Timer Set"
    assert timer_resp.headers["x-lyra-card-value"] == "2:00"
    assert timer_resp.headers["x-lyra-card-sub"] == "tea"
    assert timer_resp.headers["x-lyra-card-headline"] == "2:00"
    assert timer_resp.headers["x-lyra-card-subtitle"] == "tea"

    # 2. Local Gemma fact via X-Lyra-Test-Prompt
    gemma_resp = client.post(
        "/voice",
        headers={"X-Lyra-Test-Prompt": "How many inches are in a foot?", "X-Lyra-Preferred-Mode": "gemma"},
    )
    assert gemma_resp.status_code == 200
    assert gemma_resp.headers["x-lyra-card-kind"] == "fact"
    assert gemma_resp.headers["x-lyra-card-title"] == "Local Gemma"
    assert gemma_resp.headers["x-lyra-card-value"] == "12 inches"
    assert gemma_resp.headers["x-lyra-card-sub"] == "1 foot = 12 inches"

    # 3. Gemini AI Pro Weather via X-Lyra-Test-Prompt & POST /query
    wx_voice = client.post(
        "/voice",
        headers={"X-Lyra-Test-Prompt": "What is the weather tonight?"},
    )
    assert wx_voice.status_code == 200
    assert wx_voice.headers["x-lyra-card-kind"] == "weather"
    assert wx_voice.headers["x-lyra-card-title"] == "Austin Weather"
    assert wx_voice.headers["x-lyra-card-value"] == "58F - Clear"
    assert wx_voice.headers["x-lyra-card-sub"] == "Low 43F - Light south wind"

    wx_query = client.post("/query", json={"prompt": "What is the weather tonight?"})
    assert wx_query.status_code == 200
    assert wx_query.json()["card"] == {
        "kind": "weather",
        "title": "Austin Weather",
        "value": "58F - Clear",
        "subtitle": "Low 43F - Light south wind",
    }

    # 4. Proxied Funnel traffic using X-Lyra-Test-Prompt is still blocked without valid X-Lyra-Token
    unauth = client.post(
        "/voice",
        headers={"Tailscale-Funnel-Request": "?1", "X-Lyra-Test-Prompt": "How many inches are in a foot?"},
    )
    assert unauth.status_code == 401

    authed = client.post(
        "/voice",
        headers={
            "Tailscale-Funnel-Request": "?1",
            "X-Lyra-Token": token,
            "X-Lyra-Test-Prompt": "How many inches are in a foot?",
        },
    )
    assert authed.status_code == 200
    assert authed.headers["x-lyra-card-value"] == "12 inches"


def test_native_hardware_timer_headers_and_voice_cancel(
    temp_queue_store: AntigravityQueueStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert is_timer_cancel_command("Cancel my timer") is True
    assert is_timer_cancel_command("stop the timer") is True
    assert is_timer_cancel_command("clear timers") is True
    assert is_timer_cancel_command("turn off timer") is True
    assert is_timer_cancel_command("cancel my 30 second timer") is True
    assert is_timer_cancel_command("Set a 30 second timer") is False
    assert is_timer_cancel_command("How many inches are in a foot?") is False

    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"model": "gemma4:12b", "message": {"role": "assistant", "content": "There are 12 inches in a foot!"}},
        )

    cfg_store = LocalConfigStore(path=tmp_path / "config.json")
    cfg_store.save(gemini_api_key="test-timer-key")
    dispatcher = AntigravityDispatcher(ls_address="", csrf_token="", agy_binary="", hermes_heartbeat_path="")
    executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=dispatcher,
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_ollama_handler)),
    )
    app = create_bridge_app(
        queue_store=temp_queue_store,
        dispatcher=dispatcher,
        config_store=cfg_store,
        executor=executor,
    )
    monkeypatch.setattr("lyra_desktop.bridge.synthesize_ursa_pcm16", lambda *a, **kw: b"\x01\x00" * 16)
    client = TestClient(app)

    # 1. Unlabeled 30s timer via /voice emits X-Lyra-Timer-Sec=30 & X-Lyra-Timer-Label=Timer
    v_set = client.post(
        "/voice",
        headers={"X-Lyra-Test-Prompt": "Set a 30 second timer", "X-Lyra-Current-Mode": "gemma"},
    )
    assert v_set.status_code == 200
    assert v_set.headers["x-lyra-timer-sec"] == "30"
    assert v_set.headers["x-lyra-timer-label"] == "Timer"
    assert v_set.headers["x-lyra-card-kind"] == "timer"
    assert v_set.headers["x-lyra-card-title"] == "Timer Set"
    assert v_set.headers["x-lyra-card-value"] == "0:30"
    assert len(client.get("/timers").json()["timers"]) == 1

    # 2. Labeled 2m timer via /query includes timer_sec & timer_label in JSON
    q_tea = client.post("/query", json={"prompt": "Set a 2 minute timer for tea"}).json()
    assert q_tea["ok"] is True
    assert q_tea["timer_sec"] == 120
    assert q_tea["timer_label"] == "tea"
    assert q_tea["card"] == {"kind": "timer", "title": "Timer Set", "value": "2:00", "subtitle": "tea"}
    assert len(client.get("/timers").json()["timers"]) == 2

    # 3. Non-timer query has timer_sec=0 in /query and omits X-Lyra-Timer-* headers on /voice
    q_fact = client.post("/query", json={"prompt": "How many inches are in a foot?", "preferred_mode": "gemma"}).json()
    assert q_fact["timer_sec"] == 0
    assert q_fact["timer_label"] == ""
    v_fact = client.post(
        "/voice",
        headers={"X-Lyra-Test-Prompt": "How many inches are in a foot?", "X-Lyra-Current-Mode": "gemma"},
    )
    assert v_fact.status_code == 200
    assert "x-lyra-timer-sec" not in v_fact.headers
    assert "x-lyra-timer-label" not in v_fact.headers

    # 4. Voice cancel ("Cancel my timer") clears bridge timers + emits X-Lyra-Timer-Sec=-1
    v_cancel = client.post(
        "/voice",
        headers={"X-Lyra-Test-Prompt": "Cancel my timer", "X-Lyra-Current-Mode": "gemma"},
    )
    assert v_cancel.status_code == 200
    assert v_cancel.headers["x-lyra-reply"] == "Timer canceled."
    assert v_cancel.headers["x-lyra-timer-sec"] == "-1"
    assert v_cancel.headers["x-lyra-timer-label"] == "Timer"
    assert v_cancel.headers["x-lyra-card-kind"] == "timer"
    assert v_cancel.headers["x-lyra-card-title"] == "Timer Canceled"
    assert v_cancel.headers["x-lyra-card-value"] == "Cleared"
    assert v_cancel.headers["x-lyra-card-sub"] == "No active timers"
    assert client.get("/timers").json()["timers"] == []

    # SQLite persistence confirms cleared timers do not reappear on reopen
    reopened = TimerManager(db_path=temp_queue_store.db_path)
    assert reopened.list_active() == []

    # Also test /query cancel response
    q_cancel = client.post("/query", json={"prompt": "Stop the timer"}).json()
    assert q_cancel["ok"] is True
    assert q_cancel["response_text"] == "Timer canceled."
    assert q_cancel["timer_sec"] == -1
    assert q_cancel["timer_label"] == "Timer"
    assert q_cancel["card"] == {
        "kind": "timer",
        "title": "Timer Canceled",
        "value": "Cleared",
        "subtitle": "No active timers",
    }


def test_conversation_memory_per_mode_isolation_and_error_guard(
    temp_queue_store: AntigravityQueueStore,
    tmp_path: Path,
) -> None:
    # 1. Direct ConversationMemory isolation + error/cut-off turn guard
    mem = ConversationMemory(max_turns=6, ttl_sec=300.0)
    t = 2000.0
    mem.add_turn("What is the weather tonight?", "58F and clear.", mode="gemini", now=t)
    mem.add_turn("How many inches in a foot?", "12 inches.", mode="gemma", now=t + 1)
    mem.add_turn("Refactor the firmware repo", "Sent to sidebar.", mode="antigravity", now=t + 2)

    # Error / empty / cut-off turns must NEVER be stored
    mem.add_turn("Could you", "I didn't catch that. Hold the button and try again.", mode="gemini", now=t + 3)
    mem.add_turn("Broken query", "Ollama error", mode="gemma", ok=False, now=t + 4)
    mem.add_turn("", "Non-empty", mode="gemma", now=t + 5)
    mem.add_turn("Non-empty", "   ", mode="gemini", now=t + 6)

    assert len(mem.get_gemini_contents(mode="gemini", now=t + 10)) == 2
    assert len(mem.get_messages(mode="gemma", now=t + 10)) == 2
    assert len(mem.get_messages(mode="antigravity", now=t + 10)) == 2
    assert mem.summary(mode="gemini", now=t + 10) == {"turns": 1, "ttl_sec": 300}
    assert mem.summary(mode="gemma", now=t + 10) == {"turns": 1, "ttl_sec": 300}
    assert mem.summary(now=t + 10) == {"turns": 3, "ttl_sec": 300}

    # Clearing one mode leaves other modes intact
    mem.clear(mode="gemini")
    assert mem.get_gemini_contents(mode="gemini", now=t + 10) == []
    assert len(mem.get_messages(mode="gemma", now=t + 10)) == 2

    # 2. End-to-end BackendExecutor: Gemini weather never bleeds into Local Gemma (and vice versa)
    ollama_requests: list[dict[str, object]] = []
    gemini_requests: list[dict[str, object]] = []
    fail_next_ollama = {"flag": False}

    def _dual_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content.decode("utf-8"))
        if "generativelanguage.googleapis.com" in url:
            gemini_requests.append(body)
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "Tonight in Austin is 58F and clear."}]}}]},
            )
        ollama_requests.append(body)
        if fail_next_ollama["flag"]:
            fail_next_ollama["flag"] = False
            return httpx.Response(500, json={"error": "simulated crash"})
        return httpx.Response(
            200,
            json={"model": "gemma4:12b", "message": {"role": "assistant", "content": "A potato is a root vegetable."}},
        )

    cfg_store = LocalConfigStore(path=tmp_path / "config.json")
    cfg_store.save(gemini_api_key="test-isolation-key", home_city="Austin, TX")
    executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=AntigravityDispatcher(ls_address="", csrf_token="", agy_binary="", hermes_heartbeat_path=""),
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_dual_handler)),
    )

    # Turn 1 on Gemini (weather)
    r_gem1 = executor.execute("What is the weather tonight?", preferred_mode="gemini")
    assert r_gem1.ok is True

    # Turn 2 on Local Gemma: MUST NOT see Gemini's weather turn!
    r_loc1 = executor.execute("What is a potato?", preferred_mode="gemma")
    assert r_loc1.ok is True
    assert len(ollama_requests[0]["messages"]) == 2  # [system, user] only
    assert not any("weather" in str(m.get("content", "")).lower() for m in ollama_requests[0]["messages"])

    # Turn 3 on Local Gemma (same-mode follow-up): MUST see Turn 2's potato Q&A, still zero Gemini bleed
    r_loc2 = executor.execute("Can you bake it?", preferred_mode="gemma")
    assert r_loc2.ok is True
    assert len(ollama_requests[1]["messages"]) == 4  # [system, user1, assistant1, user2]
    assert ollama_requests[1]["messages"][1] == {"role": "user", "content": "What is a potato?"}
    assert not any("weather" in str(m.get("content", "")).lower() for m in ollama_requests[1]["messages"])

    # Turn 4 on Gemini (same-mode follow-up): MUST see Turn 1's weather Q&A, zero Local Gemma potato bleed!
    r_gem2 = executor.execute("What about tomorrow?", preferred_mode="gemini")
    assert r_gem2.ok is True
    assert len(gemini_requests[1]["contents"]) == 3  # [user1, model1, user2]
    assert gemini_requests[1]["contents"][0]["parts"][0]["text"] == "What is the weather tonight?"
    assert not any("potato" in json.dumps(c).lower() for c in gemini_requests[1]["contents"])

    # Turn 5 failed Gemma turn (HTTP 500) + empty prompt MUST NOT enter memory
    fail_next_ollama["flag"] = True
    r_fail = executor.execute("Trigger failure", preferred_mode="gemma")
    assert r_fail.ok is False
    r_empty = executor.execute("   ", preferred_mode="gemma")
    assert r_empty.ok is False
    gemma_msgs = executor.memory.get_messages(mode="gemma")
    assert not any("Trigger failure" in m["content"] for m in gemma_msgs)
    assert len(gemma_msgs) == 4  # Only Turn 2 & Turn 3 remain


def test_active_timer_aware_cancel_homophones_and_stt_prompt(
    temp_queue_store: AntigravityQueueStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lyra_desktop.voice_pipeline import STT_PROMPT

    # 1. STT_PROMPT carries concise timer & anti-digit-doubling guidance while keeping verbatim plain-text rule
    assert "for 45 seconds" in STT_PROMPT
    assert "445" in STT_PROMPT
    assert "ONLY the plain transcript text" in STT_PROMPT

    # 2. Without an active timer, homophones & short follow-ups must NOT hijack normal queries
    for phrase in (
        "Let's cancel the diner.",
        "Stop the time",
        "Turn off the clock",
        "Cancel it",
        "Cancel that",
        "Stop it",
        "Stop that",
        "Turn it off",
        "Clear it",
        "Never mind, cancel",
    ):
        assert is_timer_cancel_command(phrase, has_active_timer=False) is False
        assert is_timer_cancel_command(phrase, has_active_timer=True) is True

    # Non-cancel phrases must stay False even when a timer is active
    assert is_timer_cancel_command("What time is it?", has_active_timer=True) is False
    assert is_timer_cancel_command("What is a potato?", has_active_timer=True) is False
    assert is_timer_cancel_command("Set a 45 second timer", has_active_timer=True) is False

    # 3. End-to-end BackendExecutor & /voice behavior:
    #    - No active timer -> "Let's cancel the diner." routes normally to Local Gemma (NOT hijacked)
    #    - Active timer running -> "Let's cancel the diner." & "cancel it" clear timers and emit timer_sec=-1
    ollama_prompts: list[str] = []

    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        ollama_prompts.append(body["messages"][-1]["content"])
        return httpx.Response(
            200,
            json={"model": "gemma4:12b", "message": {"role": "assistant", "content": "No reservation found for the diner."}},
        )

    cfg_store = LocalConfigStore(path=tmp_path / "config.json")
    cfg_store.save(gemini_api_key="test-key")
    dispatcher = AntigravityDispatcher(ls_address="", csrf_token="", agy_binary="", hermes_heartbeat_path="")
    executor = BackendExecutor(
        queue_store=temp_queue_store,
        router=SmartIntentRouter(),
        dispatcher=dispatcher,
        config_store=cfg_store,
        http_client=httpx.Client(transport=httpx.MockTransport(_ollama_handler)),
    )
    app = create_bridge_app(
        queue_store=temp_queue_store,
        dispatcher=dispatcher,
        config_store=cfg_store,
        executor=executor,
    )
    monkeypatch.setattr("lyra_desktop.bridge.synthesize_ursa_pcm16", lambda *a, **kw: b"\x01\x00" * 16)
    client = TestClient(app)

    # No active timer -> NOT hijacked
    r_no_timer = client.post(
        "/voice",
        headers={"X-Lyra-Test-Prompt": "Let's cancel the diner.", "X-Lyra-Current-Mode": "gemma"},
    )
    assert r_no_timer.status_code == 200
    assert "x-lyra-timer-sec" not in r_no_timer.headers
    assert ollama_prompts == ["Let's cancel the diner."]

    # Start 45s timer -> "Let's cancel the diner." cancels it cleanly with X-Lyra-Timer-Sec=-1
    r_start = client.post(
        "/voice",
        headers={"X-Lyra-Test-Prompt": "Would you set a timer for 45 seconds, please?", "X-Lyra-Current-Mode": "gemma"},
    )
    assert r_start.status_code == 200
    assert r_start.headers["x-lyra-timer-sec"] == "45"
    assert len(client.get("/timers").json()["timers"]) == 1

    r_homophone_cancel = client.post(
        "/voice",
        headers={"X-Lyra-Test-Prompt": "Let's cancel the diner.", "X-Lyra-Current-Mode": "gemma"},
    )
    assert r_homophone_cancel.status_code == 200
    assert r_homophone_cancel.headers["x-lyra-timer-sec"] == "-1"
    assert r_homophone_cancel.headers["x-lyra-card-title"] == "Timer Canceled"
    assert client.get("/timers").json()["timers"] == []
    assert len(ollama_prompts) == 1  # Did NOT hit Ollama!

    # Start another timer -> short "cancel it" cancels it cleanly with X-Lyra-Timer-Sec=-1
    client.post(
        "/voice",
        headers={"X-Lyra-Test-Prompt": "Set a 30 second timer", "X-Lyra-Current-Mode": "gemma"},
    )
    assert len(client.get("/timers").json()["timers"]) == 1

    r_short_cancel = client.post(
        "/voice",
        headers={"X-Lyra-Test-Prompt": "cancel it", "X-Lyra-Current-Mode": "gemma"},
    )
    assert r_short_cancel.status_code == 200
    assert r_short_cancel.headers["x-lyra-timer-sec"] == "-1"
    assert r_short_cancel.headers["x-lyra-card-title"] == "Timer Canceled"
    assert client.get("/timers").json()["timers"] == []
