"""Mode A autonomous meeting session orchestrator (live whisper-server -> close browser -> LLM)."""

from __future__ import annotations

from datetime import datetime, timezone
import threading
from typing import Any, Callable
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings, load_desktop_settings
from app.database import _SESSIONMAKERS, init_db
from app.logging_config import log_app_event
from app.models import AgentSession, ScheduledMeeting
from app.schemas import MeetingCreateRequest
from app.security import RequestContext
from app.services import (
    ai_provider,
    calendar_sync_service,
    live_stream_service,
    meeting_service,
)
from app.services.agent.base import AdapterState, MeetingPlatformAdapter
from app.services.agent.google_meet_adapter import GoogleMeetAdapter
from app.services.local_runtime import local_runtime
from app.services.model_manager import model_manager
from app.services.scheduler_service import scheduler_service, set_system_sleep_guard


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


class AgentOrchestrator:
    """Runs one Mode A silent notetaker session at a time with clean VRAM & browser lifecycle."""

    def __init__(
        self,
        adapter_factory: Callable[[str], MeetingPlatformAdapter] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._adapter_factory = adapter_factory or (lambda _platform: GoogleMeetAdapter())
        self._active_session_id: str | None = None
        self._active_adapter: MeetingPlatformAdapter | None = None
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None

    def _open_db(self) -> Session:
        url = get_settings().database_url
        if url not in _SESSIONMAKERS:
            init_db(url)
        return _SESSIONMAKERS[url]()

    def has_active_session(self) -> bool:
        with self._lock:
            return self._active_session_id is not None

    def get_active_session_id(self) -> str | None:
        with self._lock:
            return self._active_session_id

    def request_leave(self, session_id: str, reason: str = "user_requested") -> bool:
        with self._lock:
            if self._active_session_id != session_id:
                return False
            self._stop_event.set()
            if self._active_adapter is not None:
                self._active_adapter.leave()
            scheduler_service.event_bus.publish(
                session_id,
                {"type": "state", "state": "leaving", "leave_reason": reason},
            )
            return True

    def shutdown_all(self) -> None:
        with self._lock:
            self._stop_event.set()
            adapter = self._active_adapter
            worker = self._worker
        if adapter is not None:
            try:
                adapter.leave()
                adapter.cleanup()
            except Exception:
                pass
        if worker is not None and worker.is_alive():
            worker.join(timeout=5.0)
        set_system_sleep_guard(False)

    def start_scheduled_session(
        self, scheduled_meeting_id: str, *, headless: bool = False
    ) -> AgentSession:
        db = self._open_db()
        try:
            sch = db.get(ScheduledMeeting, scheduled_meeting_id)
            if sch is None:
                raise ValueError(f"ScheduledMeeting '{scheduled_meeting_id}' not found.")
            settings = load_desktop_settings()
            return self._launch_session(
                db=db,
                meeting_url=sch.meeting_url,
                title=sch.title,
                workspace_id=sch.workspace_id,
                actor_id="minimote-agent",
                scheduled_meeting_id=sch.id,
                display_name=sch.display_name or settings.get("agent_display_name") or "MiniMote AI Assistant",
                disclosure_message=sch.disclosure_message,
                lobby_timeout_sec=int(sch.lobby_timeout_sec or 600),
                empty_leave_sec=int(sch.auto_leave_empty_sec or 180),
                max_duration_min=int(sch.max_duration_min or 120),
                headless=headless,
            )
        finally:
            db.close()

    def start_adhoc_session(
        self,
        *,
        meeting_url: str,
        title: str,
        workspace_id: str = "default-workspace",
        actor_id: str = "local-user",
        display_name: str | None = None,
        disclosure_enabled: bool | None = None,
        disclosure_message: str | None = None,
        headless: bool = False,
    ) -> AgentSession:
        settings = load_desktop_settings()
        eff_disc_enabled = (
            settings.get("agent_disclosure_enabled", True)
            if disclosure_enabled is None
            else disclosure_enabled
        )
        eff_disc_msg = (
            (disclosure_message if disclosure_message is not None else settings.get("agent_disclosure_message"))
            if eff_disc_enabled
            else None
        )
        db = self._open_db()
        try:
            return self._launch_session(
                db=db,
                meeting_url=meeting_url,
                title=title,
                workspace_id=workspace_id,
                actor_id=actor_id,
                scheduled_meeting_id=None,
                display_name=(display_name or settings.get("agent_display_name") or "MiniMote AI Assistant").strip(),
                disclosure_message=eff_disc_msg,
                lobby_timeout_sec=int(settings.get("agent_lobby_timeout_sec") or 600),
                empty_leave_sec=int(settings.get("agent_empty_leave_sec") or 180),
                max_duration_min=int(settings.get("agent_max_duration_min") or 120),
                headless=headless,
            )
        finally:
            db.close()

    def _launch_session(
        self,
        *,
        db: Session,
        meeting_url: str,
        title: str,
        workspace_id: str,
        actor_id: str,
        scheduled_meeting_id: str | None,
        display_name: str,
        disclosure_message: str | None,
        lobby_timeout_sec: int,
        empty_leave_sec: int,
        max_duration_min: int,
        headless: bool,
    ) -> AgentSession:
        platform = calendar_sync_service.classify_meeting_platform(meeting_url)
        if platform != "google_meet":
            raise ValueError(
                f"Mode A MVP currently supports Google Meet URLs (got platform '{platform}'). "
                "Zoom/Teams autonomous adapters are planned for Stage 8."
            )

        with self._lock:
            if self._active_session_id is not None:
                raise RuntimeError(
                    f"Another agent session ({self._active_session_id}) is already active."
                )
            ctx = RequestContext(workspace_id=workspace_id, actor_id=actor_id)
            meeting_detail = meeting_service.create_meeting(
                db,
                MeetingCreateRequest(
                    title=title,
                    consent_confirmed=True,
                    delete_audio_after_processing=True,
                ),
                ctx,
            )
            session_id = _new_id("ags")
            agent_sess = AgentSession(
                id=session_id,
                workspace_id=workspace_id,
                scheduled_meeting_id=scheduled_meeting_id,
                meeting_id=meeting_detail.id,
                platform=platform,
                meeting_url=meeting_url,
                state="launching",
                audio_source="browser_webrtc",
            )
            db.add(agent_sess)
            if scheduled_meeting_id:
                sch = db.get(ScheduledMeeting, scheduled_meeting_id)
                if sch is not None:
                    sch.status = "joining"
                    sch.meeting_id = meeting_detail.id
            db.commit()
            db.refresh(agent_sess)

            self._active_session_id = session_id
            self._stop_event.clear()
            adapter = self._adapter_factory(platform)
            self._active_adapter = adapter
            set_system_sleep_guard(True)

            worker = threading.Thread(
                target=self._run_session_lifecycle,
                kwargs={
                    "session_id": session_id,
                    "meeting_id": meeting_detail.id,
                    "scheduled_meeting_id": scheduled_meeting_id,
                    "workspace_id": workspace_id,
                    "actor_id": actor_id,
                    "meeting_url": meeting_url,
                    "display_name": display_name,
                    "disclosure_message": disclosure_message,
                    "lobby_timeout_sec": lobby_timeout_sec,
                    "empty_leave_sec": empty_leave_sec,
                    "max_duration_min": max_duration_min,
                    "headless": headless,
                    "adapter": adapter,
                },
                daemon=True,
                name=f"minimote-agent-{session_id}",
            )
            self._worker = worker
            worker.start()
            return agent_sess

    def _run_session_lifecycle(
        self,
        *,
        session_id: str,
        meeting_id: str,
        scheduled_meeting_id: str | None,
        workspace_id: str,
        actor_id: str,
        meeting_url: str,
        display_name: str,
        disclosure_message: str | None,
        lobby_timeout_sec: int,
        empty_leave_sec: int,
        max_duration_min: int,
        headless: bool,
        adapter: MeetingPlatformAdapter,
    ) -> None:
        ctx = RequestContext(workspace_id=workspace_id, actor_id=actor_id)
        chunks_captured = 0
        segments_transcribed = 0

        def _update_db(
            state: str | None = None,
            *,
            audio_source: str | None = None,
            participant_count: int | None = None,
            leave_reason: str | None = None,
            error_detail: str | None = None,
            joined_now: bool = False,
            left_now: bool = False,
            schedule_status: str | None = None,
        ) -> None:
            s_db = self._open_db()
            try:
                sess = s_db.get(AgentSession, session_id)
                if sess is not None:
                    if state is not None:
                        sess.state = state
                    if audio_source is not None:
                        sess.audio_source = audio_source
                    if participant_count is not None:
                        sess.participant_count = participant_count
                    if leave_reason is not None:
                        sess.leave_reason = leave_reason
                    if error_detail is not None:
                        sess.error_detail = error_detail
                    sess.chunks_captured = chunks_captured
                    sess.segments_transcribed = segments_transcribed
                    if joined_now and sess.joined_at is None:
                        sess.joined_at = _utcnow()
                    if left_now:
                        sess.left_at = _utcnow()
                if scheduled_meeting_id and schedule_status:
                    sch = s_db.get(ScheduledMeeting, scheduled_meeting_id)
                    if sch is not None:
                        sch.status = schedule_status
                        if error_detail:
                            sch.last_error = error_detail
                s_db.commit()
            finally:
                s_db.close()

        def _on_state(st: AdapterState) -> None:
            sch_map = {
                "joining": "joining",
                "in_lobby": "in_lobby",
                "recording": "in_meeting",
            }
            _update_db(
                st.state,
                audio_source=st.audio_source,
                participant_count=st.participant_count,
                joined_now=(st.state == "recording"),
                schedule_status=sch_map.get(st.state),
            )
            scheduler_service.event_bus.publish(
                session_id,
                {
                    "type": "state",
                    "state": st.state,
                    "audio_source": st.audio_source,
                    "participant_count": st.participant_count,
                    "chunks_captured": chunks_captured,
                    "segments_transcribed": segments_transcribed,
                },
            )

        def _on_chunk(chunk_bytes: bytes, ext: str, chunk_index: int, offset_sec: float) -> None:
            nonlocal chunks_captured, segments_transcribed
            chunks_captured += 1
            c_db = self._open_db()
            try:
                res = live_stream_service.process_live_audio_chunk(
                    c_db,
                    meeting_id,
                    chunk_bytes,
                    ext,
                    chunk_index,
                    offset_sec,
                    ctx,
                )
                new_segs = res.get("new_segments") or []
                segments_transcribed = int(res.get("total_segments") or segments_transcribed)
                _update_db()
                scheduler_service.event_bus.publish(
                    session_id,
                    {
                        "type": "transcript",
                        "chunks_captured": chunks_captured,
                        "segments_transcribed": segments_transcribed,
                        "new_segments": new_segs,
                    },
                )
            except Exception as exc:
                log_app_event(
                    "agent_chunk_transcribe_error",
                    level=30,
                    meeting_id=meeting_id,
                    metadata={"session_id": session_id, "error": f"{type(exc).__name__}: {exc}"},
                )
            finally:
                c_db.close()

        try:
            # Pre-warm persistent whisper-server.exe with 7B LLM unloaded on <=10 GB VRAM GPUs
            asr_provider, _llm_provider = ai_provider.resolve_task_providers(ctx)
            if asr_provider in ("local_embedded", "ollama"):
                active_w = model_manager.resolve_active_model_path("whisper")
                bins = local_runtime.get_binaries()
                if active_w and bins.get("whisper_server") is not None:
                    try:
                        local_runtime.ensure_whisper_server(active_w[1], unload_llm=True)
                    except Exception:
                        pass

            final_state = adapter.join(
                meeting_url,
                display_name=display_name,
                disclosure_message=disclosure_message,
                on_audio_chunk=_on_chunk,
                on_state=_on_state,
                stop_check=self._stop_event.is_set,
                lobby_timeout_sec=lobby_timeout_sec,
                empty_leave_sec=empty_leave_sec,
                max_duration_min=max_duration_min,
                headless=headless,
            )

            # Guarantee browser & whisper-server are closed BEFORE post-call LLM runs
            adapter.cleanup()
            try:
                local_runtime.unload_whisper_server()
            except Exception:
                pass

            if final_state.state == "failed":
                _update_db(
                    "failed",
                    leave_reason=final_state.leave_reason or "error",
                    error_detail=final_state.error_detail,
                    left_now=True,
                    schedule_status="failed",
                )
                scheduler_service.event_bus.publish(
                    session_id,
                    {"type": "state", "state": "failed", "error_detail": final_state.error_detail},
                )
                return

            _update_db(
                "processing",
                leave_reason=final_state.leave_reason or "meeting_ended",
                left_now=True,
                schedule_status="processing",
            )
            scheduler_service.event_bus.publish(
                session_id,
                {"type": "state", "state": "processing", "meeting_id": meeting_id},
            )

            # Run post-call summarization only if we actually captured transcript segments
            p_db = self._open_db()
            try:
                if segments_transcribed > 0:
                    meeting_service.summarize_meeting(p_db, meeting_id, ctx)
            except Exception as exc:
                log_app_event(
                    "agent_post_call_summary_error",
                    level=30,
                    meeting_id=meeting_id,
                    metadata={"session_id": session_id, "error": f"{type(exc).__name__}: {exc}"},
                )
                _update_db(
                    "completed",
                    error_detail=f"Transcript saved; summary skipped: {exc}"[:300],
                    schedule_status="completed",
                )
                scheduler_service.event_bus.publish(
                    session_id,
                    {"type": "state", "state": "completed", "meeting_id": meeting_id},
                )
                return
            finally:
                p_db.close()

            _update_db("completed", schedule_status="completed")
            scheduler_service.event_bus.publish(
                session_id,
                {
                    "type": "state",
                    "state": "completed",
                    "meeting_id": meeting_id,
                    "chunks_captured": chunks_captured,
                    "segments_transcribed": segments_transcribed,
                },
            )
        except Exception as exc:
            _update_db(
                "failed",
                error_detail=f"{type(exc).__name__}: {exc}"[:400],
                left_now=True,
                schedule_status="failed",
            )
            scheduler_service.event_bus.publish(
                session_id,
                {"type": "state", "state": "failed", "error_detail": str(exc)},
            )
        finally:
            try:
                adapter.cleanup()
            except Exception:
                pass
            with self._lock:
                self._active_session_id = None
                self._active_adapter = None
                self._worker = None
            set_system_sleep_guard(False)


agent_orchestrator = AgentOrchestrator()
