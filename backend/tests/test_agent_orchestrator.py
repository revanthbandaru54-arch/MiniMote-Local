"""Stage 5 tests: Mode A autonomous agent orchestrator lifecycle using mock platform adapter."""

from __future__ import annotations

import threading
import time

from app.database import _SESSIONMAKERS, dispose_engines, init_db
from app.models import AgentSession, Meeting
from app.services import live_stream_service, meeting_service
from app.services.agent.base import AdapterState, MeetingPlatformAdapter
from app.services.agent.orchestrator import AgentOrchestrator


class _FakeMeetAdapter(MeetingPlatformAdapter):
    platform = "google_meet"

    def __init__(self, events_log: list[str], *, fail_lobby: bool = False):
        self.events_log = events_log
        self.fail_lobby = fail_lobby
        self._leave = threading.Event()
        self.cleaned_up = False

    def join(
        self,
        meeting_url: str,
        *,
        display_name: str,
        disclosure_message: str | None,
        on_audio_chunk,
        on_state,
        stop_check,
        lobby_timeout_sec: int = 600,
        empty_leave_sec: int = 180,
        max_duration_min: int = 120,
        headless: bool = False,
    ) -> AdapterState:
        self.events_log.append("join_start")
        on_state(AdapterState(state="launching"))
        on_state(AdapterState(state="in_lobby"))
        if self.fail_lobby:
            return AdapterState(state="ended", leave_reason="lobby_timeout")
        on_state(AdapterState(state="recording", participant_count=3, audio_source="browser_webrtc"))
        on_audio_chunk(b"fake-webm-chunk", ".webm", 0, 0.0)
        on_state(AdapterState(state="recording", participant_count=1, audio_source="browser_webrtc"))
        return AdapterState(state="ended", participant_count=1, leave_reason="empty_room_auto_leave")

    def leave(self) -> None:
        self._leave.set()

    def cleanup(self) -> None:
        if not self.cleaned_up:
            self.cleaned_up = True
            self.events_log.append("browser_closed")


def _setup_db(tmp_path, monkeypatch):
    monkeypatch.setenv("MINIMOTE_DESKTOP", "1")
    monkeypatch.setenv("MINIMOTE_DATA_DIR", str(tmp_path))
    db_url = f"sqlite:///{(tmp_path / 'agent.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    init_db(db_url)
    return _SESSIONMAKERS[db_url]


def test_orchestrator_closes_browser_before_post_call_summary(tmp_path, monkeypatch):
    SessionLocal = _setup_db(tmp_path, monkeypatch)
    events_log: list[str] = []

    def fake_chunk(db, meeting_id, chunk_bytes, ext, chunk_index, offset_sec, ctx, speaker_label=None):
        events_log.append("chunk_ingested")
        return {"new_segments": [{"segment_id": "seg-1", "speaker_label": "Speaker 1", "text": "Ship Friday"}], "total_segments": 1}

    def fake_summarize(db, meeting_id, ctx, **kwargs):
        events_log.append("summarize_called")
        return None

    monkeypatch.setattr(live_stream_service, "process_live_audio_chunk", fake_chunk)
    monkeypatch.setattr(meeting_service, "summarize_meeting", fake_summarize)

    orch = AgentOrchestrator(adapter_factory=lambda _p: _FakeMeetAdapter(events_log))
    sess = orch.start_adhoc_session(
        meeting_url="https://meet.google.com/abc-defg-hij",
        title="Product Sync",
    )

    # Wait for background lifecycle thread to finish
    deadline = time.monotonic() + 5.0
    while orch.has_active_session() and time.monotonic() < deadline:
        time.sleep(0.05)

    assert not orch.has_active_session()
    assert "browser_closed" in events_log
    assert "summarize_called" in events_log
    assert events_log.index("browser_closed") < events_log.index("summarize_called")

    db = SessionLocal()
    final = db.get(AgentSession, sess.id)
    assert final is not None
    assert final.state == "completed"
    assert final.chunks_captured == 1
    assert final.segments_transcribed == 1
    assert final.leave_reason == "empty_room_auto_leave"
    assert db.get(Meeting, final.meeting_id) is not None
    db.close()
    dispose_engines()


def test_orchestrator_handles_lobby_timeout_without_summary(tmp_path, monkeypatch):
    SessionLocal = _setup_db(tmp_path, monkeypatch)
    events_log: list[str] = []
    monkeypatch.setattr(
        meeting_service,
        "summarize_meeting",
        lambda *a, **k: events_log.append("summarize_called"),
    )

    orch = AgentOrchestrator(adapter_factory=lambda _p: _FakeMeetAdapter(events_log, fail_lobby=True))
    sess = orch.start_adhoc_session(
        meeting_url="https://meet.google.com/xyz-uvwx-rst",
        title="Locked Meeting",
    )

    deadline = time.monotonic() + 5.0
    while orch.has_active_session() and time.monotonic() < deadline:
        time.sleep(0.05)

    assert "summarize_called" not in events_log
    db = SessionLocal()
    final = db.get(AgentSession, sess.id)
    assert final is not None
    assert final.leave_reason == "lobby_timeout"
    assert final.state == "completed"
    db.close()
    dispose_engines()
