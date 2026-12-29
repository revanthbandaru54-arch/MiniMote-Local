"""Stage 3 tests: .ics calendar parser, recurring RRULE, schedule CRUD, and startup crash recovery."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.database import _SESSIONMAKERS, dispose_engines, init_db
from app.main import app
from app.models import AgentSession, CalendarConnection, ScheduledMeeting
from app.services import calendar_sync_service
from app.services.scheduler_service import SchedulerService
from app.services.secret_vault import secret_vault


def _setup_db(tmp_path, monkeypatch):
    monkeypatch.setenv("MINIMOTE_DESKTOP", "1")
    monkeypatch.setenv("MINIMOTE_DATA_DIR", str(tmp_path))
    db_url = f"sqlite:///{(tmp_path / 'sched.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    init_db(db_url)
    return _SESSIONMAKERS[db_url]


def test_ics_parser_handles_single_rrule_cancelled_and_platforms():
    base = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    ics = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:ev-meet-1
SUMMARY:Daily Standup
DTSTART:20261230T100000Z
DTEND:20261230T103000Z
RRULE:FREQ=DAILY;COUNT=3
X-GOOGLE-CONFERENCE:https://meet.google.com/abc-defg-hij
END:VEVENT
BEGIN:VEVENT
UID:ev-cancel-1
SUMMARY:Cancelled Sync
STATUS:CANCELLED
DTSTART:20261230T120000Z
DTEND:20261230T130000Z
LOCATION:https://meet.google.com/zzz-yyyy-xxx
END:VEVENT
BEGIN:VEVENT
UID:ev-zoom-1
SUMMARY:Client Review
DTSTART:20261231T140000Z
DTEND:20261231T150000Z
DESCRIPTION:Join here https://us02web.zoom.us/j/1234567890?pwd=abc
END:VEVENT
BEGIN:VEVENT
UID:ev-teams-1
SUMMARY:Design Sync
DTSTART:20270101T090000Z
DTEND:20270101T100000Z
DESCRIPTION:Link: https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc
END:VEVENT
END:VCALENDAR
"""
    events = calendar_sync_service.parse_ics_events(
        ics,
        window_start=base - timedelta(hours=1),
        window_end=base + timedelta(days=5),
    )
    assert len(events) == 5
    platforms = [e["platform"] for e in events]
    assert platforms.count("google_meet") == 3
    assert platforms.count("zoom") == 1
    assert platforms.count("teams") == 1


def test_schedule_crud_passcode_vault_and_ics_upsert_idempotency(tmp_path, monkeypatch):
    SessionLocal = _setup_db(tmp_path, monkeypatch)
    client = TestClient(app)

    future_start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    r = client.post(
        "/api/agent/schedules",
        json={
            "title": "Architecture Sync",
            "meeting_url": "https://meet.google.com/abc-defg-hij",
            "scheduled_start": future_start,
            "passcode": "987654",
            "auto_join_enabled": True,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["platform"] == "google_meet"
    assert body["has_passcode"] is True
    assert "987654" not in str(body)
    assert secret_vault.get_secret(f"meeting_passcode_{body['id']}") == "987654"

    db = SessionLocal()
    conn = CalendarConnection(
        id="cal-1",
        workspace_id="default-workspace",
        provider="ics_url",
        label="Work ICS",
        sync_enabled=True,
        auto_join_default=False,
    )
    db.add(conn)
    db.commit()

    ev = [
        {
            "external_event_id": "uid-100",
            "title": "Weekly Sync",
            "platform": "google_meet",
            "meeting_url": "https://meet.google.com/aaa-bbbb-ccc",
            "scheduled_start": datetime.now(timezone.utc) + timedelta(hours=3),
            "scheduled_end": datetime.now(timezone.utc) + timedelta(hours=4),
        }
    ]
    c1 = calendar_sync_service.upsert_calendar_events(db, conn, ev)
    assert c1["created"] == 1 and c1["updated"] == 0
    c2 = calendar_sync_service.upsert_calendar_events(db, conn, ev)
    assert c2["created"] == 0 and c2["updated"] == 1

    del_r = client.delete(f"/api/agent/schedules/{body['id']}")
    assert del_r.status_code == 200
    assert secret_vault.get_secret(f"meeting_passcode_{body['id']}") is None

    db.close()
    dispose_engines()


def test_scheduler_startup_crash_recovery(tmp_path, monkeypatch):
    SessionLocal = _setup_db(tmp_path, monkeypatch)
    db = SessionLocal()

    past_start = datetime.now(timezone.utc) - timedelta(hours=3)
    past_end = datetime.now(timezone.utc) - timedelta(hours=2)
    db.add(
        ScheduledMeeting(
            id="sch-missed",
            workspace_id="default-workspace",
            title="Missed Call",
            platform="google_meet",
            meeting_url="https://meet.google.com/aaa-bbbb-ccc",
            scheduled_start=past_start,
            scheduled_end=past_end,
            status="scheduled",
        )
    )
    db.add(
        AgentSession(
            id="sess-orphan",
            workspace_id="default-workspace",
            platform="google_meet",
            meeting_url="https://meet.google.com/aaa-bbbb-ccc",
            state="recording",
            audio_source="browser_webrtc",
        )
    )
    db.commit()

    sched = SchedulerService()
    res = sched.recover_on_startup(db=db)
    assert res["orphaned_sessions"] == 1
    assert res["missed_schedules"] == 1

    orphan = db.get(AgentSession, "sess-orphan")
    missed = db.get(ScheduledMeeting, "sch-missed")
    assert orphan is not None and orphan.state == "failed" and orphan.leave_reason == "app_restarted"
    assert missed is not None and missed.status == "missed"

    db.close()
    dispose_engines()
