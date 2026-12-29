"""SQLite-backed autonomous meeting scheduler with crash recovery, sleep guard & event bus."""

from __future__ import annotations

import asyncio
import ctypes
from datetime import datetime, timedelta, timezone
import sys
import threading
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import _SESSIONMAKERS, init_db
from app.logging_config import log_app_event
from app.models import AgentSession, CalendarConnection, ScheduledMeeting
from app.services import calendar_sync_service

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def set_system_sleep_guard(active: bool) -> None:
    """Prevent Windows sleep while an autonomous meeting agent session is active."""
    if sys.platform != "win32":
        return
    try:
        flags = (_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED) if active else _ES_CONTINUOUS
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


class SessionEventBus:
    """Thread-safe pub/sub bus broadcasting agent session state & transcript events to WebSockets."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = {}

    def subscribe(self, session_id: str, loop: asyncio.AbstractEventLoop) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        with self._lock:
            self._subscribers.setdefault(session_id, []).append((loop, q))
        return q

    def unsubscribe(self, session_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            subs = self._subscribers.get(session_id)
            if not subs:
                return
            self._subscribers[session_id] = [(lp, qq) for lp, qq in subs if qq is not q]
            if not self._subscribers[session_id]:
                self._subscribers.pop(session_id, None)

    def publish(self, session_id: str, event: dict[str, Any]) -> None:
        payload = {"timestamp": _utcnow().isoformat(), "session_id": session_id, **event}
        with self._lock:
            subs = list(self._subscribers.get(session_id, []))
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(self._put_nowait_safe, q, payload)
            except Exception:
                pass

    @staticmethod
    def _put_nowait_safe(q: asyncio.Queue[dict[str, Any]], payload: dict[str, Any]) -> None:
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
                q.put_nowait(payload)
            except Exception:
                pass


class SchedulerService:
    """Background 15s tick scheduler dispatching due meetings and syncing calendars."""

    def __init__(self, tick_seconds: float = 15.0, calendar_poll_seconds: float = 600.0) -> None:
        self._tick_seconds = tick_seconds
        self._calendar_poll_seconds = calendar_poll_seconds
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_cal_poll = 0.0
        self.event_bus = SessionEventBus()

    def _open_db(self) -> Session:
        url = get_settings().database_url
        if url not in _SESSIONMAKERS:
            init_db(url)
        return _SESSIONMAKERS[url]()

    def recover_on_startup(self, db: Session | None = None) -> dict[str, int]:
        """Mark orphaned in-flight sessions as failed and overdue unjoined schedules as missed."""
        own_db = db is None
        session = db or self._open_db()
        try:
            now = _utcnow()
            orphaned_sessions = (
                session.execute(
                    select(AgentSession).where(
                        AgentSession.state.in_(("launching", "joining", "in_lobby", "recording", "leaving"))
                    )
                )
                .scalars()
                .all()
            )
            for s in orphaned_sessions:
                s.state = "failed"
                s.leave_reason = "app_restarted"
                s.left_at = now
                s.error_detail = "Application restarted while session was active."

            active_schedules = (
                session.execute(
                    select(ScheduledMeeting).where(
                        ScheduledMeeting.status.in_(("scheduled", "joining", "in_lobby", "in_meeting"))
                    )
                )
                .scalars()
                .all()
            )
            missed = 0
            for sch in active_schedules:
                if sch.status in ("joining", "in_lobby", "in_meeting"):
                    sch.status = "failed"
                    sch.last_error = "Application restarted while meeting was active."
                else:
                    end_dt = _as_utc(sch.scheduled_end) or (_as_utc(sch.scheduled_start) + timedelta(hours=1))  # type: ignore[operator]
                    if end_dt < now:
                        sch.status = "missed"
                        missed += 1

            session.commit()
            summary = {"orphaned_sessions": len(orphaned_sessions), "missed_schedules": missed}
            if orphaned_sessions or missed:
                log_app_event("scheduler_startup_recovery", metadata=summary)
            return summary
        finally:
            if own_db:
                session.close()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            try:
                self.recover_on_startup()
            except Exception as exc:
                log_app_event(
                    "scheduler_recovery_error",
                    level=30,
                    metadata={"error": f"{type(exc).__name__}: {exc}"},
                )
            self._thread = threading.Thread(
                target=self._loop,
                daemon=True,
                name="minimote-agent-scheduler",
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        set_system_sleep_guard(False)
        with self._lock:
            t = self._thread
            self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=3.0)

    def _loop(self) -> None:
        while not self._stop_event.wait(self._tick_seconds):
            try:
                self.tick_once()
            except Exception as exc:
                log_app_event(
                    "scheduler_tick_error",
                    level=30,
                    metadata={"error": f"{type(exc).__name__}: {exc}"},
                )

    def tick_once(self) -> dict[str, Any]:
        """Single scheduler pass: update sleep guard, dispatch due meetings, poll calendars."""
        db = self._open_db()
        dispatched: list[str] = []
        try:
            now = _utcnow()
            from app.services.agent.orchestrator import agent_orchestrator

            has_active = agent_orchestrator.has_active_session()
            set_system_sleep_guard(has_active)

            due_rows = (
                db.execute(
                    select(ScheduledMeeting)
                    .where(
                        ScheduledMeeting.status == "scheduled",
                        ScheduledMeeting.auto_join_enabled.is_(True),
                    )
                    .order_by(ScheduledMeeting.scheduled_start.asc())
                )
                .scalars()
                .all()
            )
            for sch in due_rows:
                start_dt = _as_utc(sch.scheduled_start)
                if start_dt is None:
                    continue
                end_dt = _as_utc(sch.scheduled_end) or (start_dt + timedelta(minutes=sch.max_duration_min or 120))
                if now > end_dt:
                    sch.status = "missed"
                    db.commit()
                    continue

                lead = timedelta(seconds=max(0, int(sch.join_lead_seconds or 60)))
                if now >= (start_dt - lead):
                    if agent_orchestrator.has_active_session():
                        break
                    try:
                        agent_orchestrator.start_scheduled_session(sch.id)
                        dispatched.append(sch.id)
                    except Exception as exc:
                        sch.retry_count = int(sch.retry_count or 0) + 1
                        sch.last_error = f"{type(exc).__name__}: {exc}"[:400]
                        if sch.retry_count >= 2:
                            sch.status = "failed"
                        db.commit()
                    break

            mono = time.monotonic()
            if mono - self._last_cal_poll >= self._calendar_poll_seconds:
                self._last_cal_poll = mono
                conns = (
                    db.execute(
                        select(CalendarConnection).where(CalendarConnection.sync_enabled.is_(True))
                    )
                    .scalars()
                    .all()
                )
                for conn in conns:
                    try:
                        calendar_sync_service.sync_connection(db, conn)
                    except Exception:
                        pass
            return {"dispatched": dispatched, "active_session": has_active}
        finally:
            db.close()


scheduler_service = SchedulerService()
