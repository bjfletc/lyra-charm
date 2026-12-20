"""Unit tests for 24/7 standalone Google OAuth2 workspace_connectors.py (Calendar, Drive, Tasks, Gmail)."""

from __future__ import annotations

import json
import stat
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from lyra_desktop.workspace_connectors import (
    GoogleWorkspaceClient,
    OAuth2TokenManager,
    extract_calendar_filter,
    resolve_date_range,
)


def _chicago_dt(year: int, month: int, day: int, hour: int = 10) -> datetime:
    return datetime(year, month, day, hour, 0, 0, tzinfo=ZoneInfo("America/Chicago"))


def test_resolve_date_range_natural_language_phrases() -> None:
    # Reference: Sunday, Dec 20, 2026 (America/Chicago)
    ref = _chicago_dt(2026, 12, 20, 9)

    r_today = resolve_date_range("What is on my calendar today?", now=ref)
    assert r_today.start.date().isoformat() == "2026-12-20"
    assert r_today.end.date().isoformat() == "2026-12-20"
    assert r_today.label == "today"
    assert r_today.is_multi_day is False

    r_tmrw = resolve_date_range("What's on my schedule tomorrow?", now=ref)
    assert r_tmrw.start.date().isoformat() == "2026-12-21"
    assert r_tmrw.label == "tomorrow"

    r_yest = resolve_date_range("What was on my calendar yesterday?", now=ref)
    assert r_yest.start.date().isoformat() == "2026-12-19"
    assert r_yest.label == "yesterday"

    # "next Thursday" from Sun Dec 20 -> upcoming Thu Dec 24
    r_next_thu = resolve_date_range("What's on my calendar next Thursday?", now=ref)
    assert r_next_thu.start.date().isoformat() == "2026-12-24"
    assert r_next_thu.end.date().isoformat() == "2026-12-24"
    assert r_next_thu.label == "Thursday, Dec 24"

    # Bare weekday "on Thursday" -> Thu Dec 24
    r_thu = resolve_date_range("Any events on Thursday?", now=ref)
    assert r_thu.start.date().isoformat() == "2026-12-24"

    # "next Sunday" when today IS Sunday -> +7 days (Dec 27)
    r_next_sun = resolve_date_range("Calendar next Sunday", now=ref)
    assert r_next_sun.start.date().isoformat() == "2026-12-27"

    # "next week" from Sun Dec 20 -> Mon Dec 21 .. Sun Dec 27
    r_next_wk = resolve_date_range("What's on my schedule next week?", now=ref)
    assert r_next_wk.start.date().isoformat() == "2026-12-21"
    assert r_next_wk.end.date().isoformat() == "2026-12-27"
    assert r_next_wk.is_multi_day is True
    assert r_next_wk.label == "next week"

    # "this weekend" from Wed Dec 23 -> Sat Dec 26 .. Sun Dec 27
    ref_wed = _chicago_dt(2026, 12, 23, 12)
    r_wknd = resolve_date_range("What's on my calendar this weekend?", now=ref_wed)
    assert r_wknd.start.date().isoformat() == "2026-12-26"
    assert r_wknd.end.date().isoformat() == "2026-12-27"
    assert r_wknd.is_multi_day is True

    # Explicit dates: "Dec 25", "December 24th", "12/25", and year rollover for "Jan 5"
    assert resolve_date_range("Calendar for Dec 25", now=ref).start.date().isoformat() == "2026-12-25"
    assert resolve_date_range("What's on December 24th?", now=ref).start.date().isoformat() == "2026-12-24"
    assert resolve_date_range("Events on 12/25", now=ref).start.date().isoformat() == "2026-12-25"
    assert resolve_date_range("Calendar for Jan 5", now=ref).start.date().isoformat() == "2027-01-05"


def test_extract_calendar_filter() -> None:
    assert extract_calendar_filter("What's on my calendar next Thursday?") is None
    assert extract_calendar_filter("Check my Google calendar today") is None
    assert extract_calendar_filter("What is on my Personal calendar tomorrow?") == "personal"
    assert extract_calendar_filter("What is on Work tomorrow?") == "work"
    assert extract_calendar_filter("What's on Alice's calendar this week?") == "alice"
    assert extract_calendar_filter("Check the Family calendar") == "family"
    # Dynamic calendar summary matching (without hardcoded personal names)
    live_cals = [
        {"id": "primary", "summary": "Personal", "primary": True},
        {"id": "alice@group.calendar.google.com", "summary": "Alice's Personal", "primary": False},
        {"id": "bob@group.calendar.google.com", "summary": "Bob's Appointments", "primary": False},
    ]
    assert extract_calendar_filter("What's on Alice's schedule next Thursday?", available_calendars=live_cals) == "alice"
    assert extract_calendar_filter("Check on Bob tomorrow", available_calendars=live_cals) == "bob"


def test_oauth2_token_manager_auto_refresh_and_0600_permissions(tmp_path: Path) -> None:
    tok_path = tmp_path / "token_calendar_drive.json"
    tok_path.write_text(
        json.dumps(
            {
                "token": "expired-access-token",
                "refresh_token": "valid-refresh-token",
                "token_uri": "https://oauth2.googleapis.com/token",
                "client_id": "cid-123",
                "client_secret": "csec-456",
                "scopes": ["https://www.googleapis.com/auth/calendar", "https://www.googleapis.com/auth/drive.readonly"],
                "expiry": "2020-01-01T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )

    refresh_calls: list[dict[str, str]] = []

    def _oauth_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://oauth2.googleapis.com/token"
        refresh_calls.append(dict(httpx.QueryParams(request.content.decode("utf-8"))))
        return httpx.Response(200, json={"access_token": "fresh-access-token-999", "expires_in": 3600})

    mgr = OAuth2TokenManager(
        (tok_path,),
        http_client=httpx.Client(transport=httpx.MockTransport(_oauth_handler)),
    )
    assert mgr.is_configured(required_scope_substr="calendar") is True
    assert mgr.is_configured(required_scope_substr="drive") is True
    assert mgr.is_configured(required_scope_substr="gmail") is False

    token = mgr.get_access_token()
    assert token == "fresh-access-token-999"
    assert len(refresh_calls) == 1
    assert refresh_calls[0]["grant_type"] == "refresh_token"

    # Second call uses cached unexpired token without another refresh HTTP call
    assert mgr.get_access_token() == "fresh-access-token-999"
    assert len(refresh_calls) == 1

    # Persisted cleanly with 0o600 permissions
    assert stat.S_IMODE(tok_path.stat().st_mode) == 0o600
    saved = json.loads(tok_path.read_text(encoding="utf-8"))
    assert saved["token"] == "fresh-access-token-999"


def test_workspace_client_multi_calendar_dedup_banner_filter_drive_tasks_and_gmail(tmp_path: Path) -> None:
    future_expiry = "2099-01-01T00:00:00Z"
    cal_tok = tmp_path / "token_calendar_drive.json"
    cal_tok.write_text(
        json.dumps(
            {
                "token": "tok-cal",
                "refresh_token": "ref-cal",
                "scopes": ["https://www.googleapis.com/auth/calendar", "https://www.googleapis.com/auth/drive.readonly"],
                "expiry": future_expiry,
            }
        ),
        encoding="utf-8",
    )
    tasks_tok = tmp_path / "token_tasks.json"
    tasks_tok.write_text(
        json.dumps(
            {
                "token": "tok-tasks",
                "refresh_token": "ref-tasks",
                "scopes": ["https://www.googleapis.com/auth/tasks"],
                "expiry": future_expiry,
            }
        ),
        encoding="utf-8",
    )
    gmail_tok = tmp_path / "token_gmail.json"
    gmail_tok.write_text(
        json.dumps(
            {
                "token": "tok-gmail",
                "refresh_token": "ref-gmail",
                "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
                "expiry": future_expiry,
            }
        ),
        encoding="utf-8",
    )

    queried_cals: list[str] = []

    def _api_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/calendar/v3/users/me/calendarList" in url:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": "primary", "summary": "Personal", "primary": True},
                        {"id": "bob@group.calendar.google.com", "summary": "Bob's Appointments", "primary": False},
                        {"id": "alice@group.calendar.google.com", "summary": "Alice's Personal", "primary": False},
                    ]
                },
            )
        if "/calendar/v3/calendars/primary/events" in url:
            queried_cals.append("primary")
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "summary": "Utility Off-Peak Rate Season: OFF",
                            "start": {"date": "2026-10-01"},
                            "end": {"date": "2027-05-31"},
                        },
                        {
                            "summary": "Family Dinner",
                            "start": {"dateTime": "2026-12-24T18:00:00-06:00"},
                            "end": {"dateTime": "2026-12-24T20:00:00-06:00"},
                        },
                    ]
                },
            )
        if "/calendar/v3/calendars/bob%40group.calendar.google.com/events" in url:
            queried_cals.append("bob")
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "summary": "Dentist",
                            "start": {"dateTime": "2026-12-24T10:00:00-06:00"},
                            "end": {"dateTime": "2026-12-24T11:00:00-06:00"},
                        },
                        # Duplicate shared event -> must be deduplicated
                        {
                            "summary": "Family Dinner",
                            "start": {"dateTime": "2026-12-24T18:00:00-06:00"},
                            "end": {"dateTime": "2026-12-24T20:00:00-06:00"},
                        },
                    ]
                },
            )
        if "/calendar/v3/calendars/alice%40group.calendar.google.com/events" in url:
            queried_cals.append("alice")
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "summary": "Yoga Class",
                            "start": {"dateTime": "2026-12-24T08:30:00-06:00"},
                            "end": {"dateTime": "2026-12-24T09:30:00-06:00"},
                        }
                    ]
                },
            )
        if "/drive/v3/files" in url:
            return httpx.Response(
                200,
                json={"files": [{"id": "1", "name": "Lyra Roadmap.md"}, {"id": "2", "name": "Budget 2026.xlsx"}]},
            )
        if "/tasks/v1/users/@me/lists" in url:
            return httpx.Response(200, json={"items": [{"id": "list1", "title": "My Tasks"}]})
        if "/tasks/v1/lists/list1/tasks" in url:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": "t1", "title": "Buy coffee beans", "status": "needsAction", "due": "2026-12-22T00:00:00.000Z"},
                        {"id": "t2", "title": "Already done", "status": "completed"},
                    ]
                },
            )
        if "/gmail/v1/users/me/messages/m1" in url:
            return httpx.Response(
                200,
                json={
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "Google Cloud <noreply@google.com>"},
                            {"name": "Subject", "value": "Billing summary ready"},
                        ]
                    }
                },
            )
        if "/gmail/v1/users/me/messages" in url:
            return httpx.Response(200, json={"messages": [{"id": "m1"}], "resultSizeEstimate": 1})
        return httpx.Response(404)

    ws = GoogleWorkspaceClient(
        calendar_drive_tokens=(cal_tok,),
        tasks_tokens=(tasks_tok,),
        gmail_token_path=gmail_tok,
        http_client=httpx.Client(transport=httpx.MockTransport(_api_handler)),
    )

    ref = _chicago_dt(2026, 12, 20, 9)
    # 1. All-calendar aggregation for "next Thursday":
    #    - Queries all 3 calendars
    #    - Filters out >14-day utility banner
    #    - Deduplicates Family Dinner
    #    - Sorts 8:30 AM -> 10:00 AM -> 6:00 PM
    #    - Labels non-primary provenance cleanly
    cal_out = ws.lookup_calendar("What is on my calendar next Thursday?", now=ref)
    assert cal_out is not None
    assert "3 events for Thursday, Dec 24:" in cal_out
    assert "Utility Off-Peak" not in cal_out
    assert cal_out.index("8:30 AM: Yoga Class (Alice's Personal)") < cal_out.index("10:00 AM: Dentist (Bob's Appointments)")
    assert cal_out.index("10:00 AM: Dentist (Bob's Appointments)") < cal_out.index("6:00 PM: Family Dinner")
    assert cal_out.count("Family Dinner") == 1
    assert set(queried_cals) == {"primary", "bob", "alice"}

    # 2. Explicit calendar filter ("on Alice's calendar") queries ONLY Alice's calendar
    queried_cals.clear()
    alice_out = ws.lookup_calendar("What's on Alice's calendar next Thursday?", now=ref)
    assert alice_out is not None
    assert queried_cals == ["alice"]
    assert "Yoga Class" in alice_out

    # 3. Google Drive
    drive_out = ws.lookup_drive("What are my recent Google Drive files?")
    assert drive_out == "Your recent Google Drive files are: Lyra Roadmap.md; Budget 2026.xlsx."

    # 4. Google Tasks
    tasks_out = ws.lookup_tasks("What's on my tasks list?")
    assert tasks_out == "You have 1 open task: Buy coffee beans (due Dec 22)."

    # 5. Gmail OAuth2
    gmail_out = ws.lookup_gmail_unread("Check my unread emails")
    assert gmail_out == "You have 1 unread email: Google Cloud - Billing summary ready."

    # 6. Status report
    st = ws.get_workspace_status()
    assert st["calendar_oauth"] is True
    assert st["calendar_count"] == 3
    assert st["drive_oauth"] is True
    assert st["tasks_oauth"] is True
    assert st["gmail_oauth"] is True
    assert st["gcalendar_available"] is True
    assert st["gdrive_available"] is True
    assert st["tasks_available"] is True
    assert st["gmail_available"] is True
