"""Autonomous Meeting Agent API: schedules, calendar sync, live sessions, browser sign-in, briefings."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from typing import Any, Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_app_data_dir, load_desktop_settings, save_desktop_settings
from app.database import get_db
from app.models import AgentSession, BriefingDoc, CalendarConnection, ScheduledMeeting
from app.security import RequestContext, get_request_context
from app.services import calendar_sync_service, hardware_service
from app.services.scheduler_service import scheduler_service
from app.services.secret_vault import secret_vault

router = APIRouter(prefix="/api/agent", tags=["agent"])


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


class ScheduleCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=256)
    meeting_url: str = Field(..., min_length=5)
    scheduled_start: datetime
    scheduled_end: datetime | None = None
    passcode: str | None = None
    join_lead_seconds: int = Field(default=60, ge=0, le=600)
    auto_join_enabled: bool = True
    auto_leave_empty_sec: int = Field(default=180, ge=15, le=1800)
    max_duration_min: int = Field(default=120, ge=5, le=480)
    lobby_timeout_sec: int = Field(default=600, ge=30, le=3600)
    display_name: str | None = None
    disclosure_message: str | None = None


class SchedulePatchRequest(BaseModel):
    title: str | None = None
    meeting_url: str | None = None
    scheduled_start: datetime | None = None
    scheduled_end: datetime | None = None
    passcode: str | None = None
    auto_join_enabled: bool | None = None
    status: Literal["scheduled", "cancelled"] | None = None
    display_name: str | None = None
    disclosure_message: str | None = None


class IcsConnectionRequest(BaseModel):
    label: str = Field(default="Calendar ICS Feed", min_length=1, max_length=256)
    ics_url: str = Field(..., min_length=8)
    auto_join_default: bool = False


class GoogleOAuthStartRequest(BaseModel):
    client_id: str | None = None
    redirect_uri: str | None = None
    auto_join_default: bool = False


class GoogleOAuthCompleteRequest(BaseModel):
    code: str = Field(..., min_length=1)
    state: str = Field(..., min_length=1)
    client_secret: str | None = None


class JoinNowRequest(BaseModel):
    meeting_url: str | None = None
    title: str = "Ad-hoc Meeting"
    scheduled_meeting_id: str | None = None
    passcode: str | None = None
    display_name: str | None = None
    disclosure_enabled: bool | None = None
    disclosure_message: str | None = None
    headless: bool = False


class AgentSettingsPatch(BaseModel):
    agent_display_name: str | None = None
    agent_disclosure_enabled: bool | None = None
    agent_disclosure_message: str | None = None
    agent_lobby_timeout_sec: int | None = None
    agent_empty_leave_sec: int | None = None
    agent_max_duration_min: int | None = None
    agent_browser_channel: Literal["auto", "msedge", "chrome"] | None = None


class BriefingCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=256)
    content_text: str = Field(..., min_length=1)
    scheduled_meeting_id: str | None = None
    tags: list[str] = Field(default_factory=list)


def _serialize_schedule(s: ScheduledMeeting) -> dict[str, Any]:
    return {
        "id": s.id,
        "workspace_id": s.workspace_id,
        "calendar_connection_id": s.calendar_connection_id,
        "external_event_id": s.external_event_id,
        "title": s.title,
        "platform": s.platform,
        "meeting_url": s.meeting_url,
        "has_passcode": bool(s.passcode_vault_key),
        "scheduled_start": s.scheduled_start.isoformat() if s.scheduled_start else None,
        "scheduled_end": s.scheduled_end.isoformat() if s.scheduled_end else None,
        "join_lead_seconds": s.join_lead_seconds,
        "agent_mode": s.agent_mode,
        "auto_join_enabled": s.auto_join_enabled,
        "auto_leave_empty_sec": s.auto_leave_empty_sec,
        "max_duration_min": s.max_duration_min,
        "lobby_timeout_sec": s.lobby_timeout_sec,
        "disclosure_message": s.disclosure_message,
        "display_name": s.display_name,
        "status": s.status,
        "retry_count": s.retry_count,
        "last_error": s.last_error,
        "meeting_id": s.meeting_id,
        "created_at": s.created_at.isoformat() if s.created_at else None,
    }


def _serialize_session(s: AgentSession) -> dict[str, Any]:
    try:
        telemetry = json.loads(s.telemetry_json or "{}")
    except Exception:
        telemetry = {}
    return {
        "id": s.id,
        "workspace_id": s.workspace_id,
        "scheduled_meeting_id": s.scheduled_meeting_id,
        "meeting_id": s.meeting_id,
        "platform": s.platform,
        "meeting_url": s.meeting_url,
        "state": s.state,
        "audio_source": s.audio_source,
        "joined_at": s.joined_at.isoformat() if s.joined_at else None,
        "left_at": s.left_at.isoformat() if s.left_at else None,
        "chunks_captured": s.chunks_captured,
        "segments_transcribed": s.segments_transcribed,
        "participant_count": s.participant_count,
        "leave_reason": s.leave_reason,
        "error_detail": s.error_detail,
        "telemetry": telemetry,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


@router.get("/schedules")
def list_schedules(
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    rows = (
        db.execute(
            select(ScheduledMeeting)
            .where(ScheduledMeeting.workspace_id == ctx.workspace_id)
            .order_by(ScheduledMeeting.scheduled_start.asc())
        )
        .scalars()
        .all()
    )
    return {"schedules": [_serialize_schedule(r) for r in rows]}


@router.post("/schedules")
def create_schedule(
    payload: ScheduleCreateRequest,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    settings = load_desktop_settings()
    sch_id = _new_id("sch")
    pass_key: str | None = None
    if payload.passcode and payload.passcode.strip():
        pass_key = f"meeting_passcode_{sch_id}"
        secret_vault.set_secret(pass_key, payload.passcode.strip())

    start_dt = (
        payload.scheduled_start.replace(tzinfo=timezone.utc)
        if payload.scheduled_start.tzinfo is None
        else payload.scheduled_start.astimezone(timezone.utc)
    )
    end_dt = None
    if payload.scheduled_end:
        end_dt = (
            payload.scheduled_end.replace(tzinfo=timezone.utc)
            if payload.scheduled_end.tzinfo is None
            else payload.scheduled_end.astimezone(timezone.utc)
        )

    sch = ScheduledMeeting(
        id=sch_id,
        workspace_id=ctx.workspace_id,
        title=payload.title.strip(),
        platform=calendar_sync_service.classify_meeting_platform(payload.meeting_url),
        meeting_url=payload.meeting_url.strip(),
        passcode_vault_key=pass_key,
        scheduled_start=start_dt,
        scheduled_end=end_dt,
        join_lead_seconds=payload.join_lead_seconds,
        auto_join_enabled=payload.auto_join_enabled,
        auto_leave_empty_sec=payload.auto_leave_empty_sec,
        max_duration_min=payload.max_duration_min,
        lobby_timeout_sec=payload.lobby_timeout_sec,
        display_name=(payload.display_name or settings.get("agent_display_name") or "MiniMote AI Assistant").strip(),
        disclosure_message=(
            payload.disclosure_message
            if payload.disclosure_message is not None
            else (
                settings.get("agent_disclosure_message")
                if settings.get("agent_disclosure_enabled", True)
                else None
            )
        ),
        status="scheduled",
    )
    db.add(sch)
    db.commit()
    db.refresh(sch)
    return _serialize_schedule(sch)


@router.patch("/schedules/{schedule_id}")
def update_schedule(
    schedule_id: str,
    payload: SchedulePatchRequest,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    sch = db.execute(
        select(ScheduledMeeting).where(
            ScheduledMeeting.id == schedule_id,
            ScheduledMeeting.workspace_id == ctx.workspace_id,
        )
    ).scalar_one_or_none()
    if sch is None:
        raise HTTPException(status_code=404, detail="Scheduled meeting not found.")

    if payload.title is not None:
        sch.title = payload.title.strip() or sch.title
    if payload.meeting_url is not None:
        sch.meeting_url = payload.meeting_url.strip()
        sch.platform = calendar_sync_service.classify_meeting_platform(sch.meeting_url)
    if payload.scheduled_start is not None:
        sch.scheduled_start = (
            payload.scheduled_start.replace(tzinfo=timezone.utc)
            if payload.scheduled_start.tzinfo is None
            else payload.scheduled_start.astimezone(timezone.utc)
        )
    if payload.scheduled_end is not None:
        sch.scheduled_end = (
            payload.scheduled_end.replace(tzinfo=timezone.utc)
            if payload.scheduled_end.tzinfo is None
            else payload.scheduled_end.astimezone(timezone.utc)
        )
    if payload.passcode is not None:
        if payload.passcode.strip():
            key = sch.passcode_vault_key or f"meeting_passcode_{sch.id}"
            secret_vault.set_secret(key, payload.passcode.strip())
            sch.passcode_vault_key = key
        elif sch.passcode_vault_key:
            secret_vault.delete_secret(sch.passcode_vault_key)
            sch.passcode_vault_key = None
    if payload.auto_join_enabled is not None:
        sch.auto_join_enabled = payload.auto_join_enabled
    if payload.status is not None:
        sch.status = payload.status
    if payload.display_name is not None:
        sch.display_name = payload.display_name.strip()
    if payload.disclosure_message is not None:
        sch.disclosure_message = payload.disclosure_message

    db.commit()
    db.refresh(sch)
    return _serialize_schedule(sch)


@router.delete("/schedules/{schedule_id}")
def delete_schedule(
    schedule_id: str,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    sch = db.execute(
        select(ScheduledMeeting).where(
            ScheduledMeeting.id == schedule_id,
            ScheduledMeeting.workspace_id == ctx.workspace_id,
        )
    ).scalar_one_or_none()
    if sch is None:
        raise HTTPException(status_code=404, detail="Scheduled meeting not found.")
    if sch.passcode_vault_key:
        secret_vault.delete_secret(sch.passcode_vault_key)
    db.delete(sch)
    db.commit()
    return {"id": schedule_id, "deleted": True}


@router.get("/calendar/connections")
def list_calendar_connections(
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    rows = (
        db.execute(
            select(CalendarConnection)
            .where(CalendarConnection.workspace_id == ctx.workspace_id)
            .order_by(CalendarConnection.created_at.desc())
        )
        .scalars()
        .all()
    )
    return {
        "connections": [
            {
                "id": c.id,
                "provider": c.provider,
                "label": c.label,
                "account_email": c.account_email,
                "sync_enabled": c.sync_enabled,
                "auto_join_default": c.auto_join_default,
                "last_synced_at": c.last_synced_at.isoformat() if c.last_synced_at else None,
                "last_error": c.last_error,
            }
            for c in rows
        ]
    }


@router.post("/calendar/ics")
def add_ics_calendar(
    payload: IcsConnectionRequest,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    conn_id = _new_id("cal")
    vault_key = f"cal_ics_url_{conn_id}"
    secret_vault.set_secret(vault_key, payload.ics_url.strip())
    conn = CalendarConnection(
        id=conn_id,
        workspace_id=ctx.workspace_id,
        provider="ics_url",
        label=payload.label.strip(),
        ics_url_vault_key=vault_key,
        sync_enabled=True,
        auto_join_default=payload.auto_join_default,
    )
    db.add(conn)
    db.commit()
    db.refresh(conn)

    sync_result: dict[str, Any] = {"created": 0, "updated": 0, "total": 0, "error": None}
    try:
        sync_result = calendar_sync_service.sync_connection(db, conn)
    except Exception as exc:
        sync_result["error"] = f"{type(exc).__name__}: {exc}"

    return {
        "connection": {
            "id": conn.id,
            "provider": conn.provider,
            "label": conn.label,
            "auto_join_default": conn.auto_join_default,
            "last_error": conn.last_error,
        },
        "sync": sync_result,
    }


@router.post("/calendar/connect")
def start_google_calendar_connect(
    payload: GoogleOAuthStartRequest,
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    try:
        return calendar_sync_service.start_google_oauth_pkce(
            client_id=payload.client_id,
            redirect_uri=payload.redirect_uri or "http://127.0.0.1:8000/api/agent/calendar/oauth/callback",
            workspace_id=ctx.workspace_id,
            auto_join_default=payload.auto_join_default,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/calendar/oauth/callback", response_class=HTMLResponse)
def google_oauth_callback_page(
    code: str = Query(default=""),
    state: str = Query(default=""),
    error: str = Query(default=""),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    if error:
        return HTMLResponse(f"<h3>Google Calendar Sign-In Cancelled</h3><p>{error}</p>", status_code=400)
    if not code or not state:
        return HTMLResponse("<h3>Missing OAuth code or state</h3>", status_code=400)
    try:
        conn = calendar_sync_service.complete_google_oauth_pkce(db, code=code, state=state)
        try:
            calendar_sync_service.sync_connection(db, conn)
        except Exception:
            pass
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;padding:32px;background:#F4EFE6;color:#2A1C14;'>"
            "<h2>Google Calendar Connected!</h2>"
            "<p>Your refresh token is encrypted in the Windows DPAPI vault. You can close this tab and return to MiniMote.</p>"
            "</body></html>"
        )
    except Exception as exc:
        return HTMLResponse(f"<h3>OAuth Exchange Failed</h3><p>{exc}</p>", status_code=400)


@router.post("/calendar/oauth/complete")
def complete_google_oauth_api(
    payload: GoogleOAuthCompleteRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        conn = calendar_sync_service.complete_google_oauth_pkce(
            db, code=payload.code, state=payload.state, client_secret=payload.client_secret
        )
        return {"id": conn.id, "label": conn.label, "account_email": conn.account_email}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/calendar/sync")
def sync_all_calendars(
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    conns = (
        db.execute(
            select(CalendarConnection).where(
                CalendarConnection.workspace_id == ctx.workspace_id,
                CalendarConnection.sync_enabled.is_(True),
            )
        )
        .scalars()
        .all()
    )
    results = []
    for c in conns:
        try:
            counts = calendar_sync_service.sync_connection(db, c)
            results.append({"id": c.id, "label": c.label, "ok": True, **counts})
        except Exception as exc:
            results.append({"id": c.id, "label": c.label, "ok": False, "error": str(exc)})
    return {"synced": results}


@router.delete("/calendar/connections/{connection_id}")
def delete_calendar_connection(
    connection_id: str,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    conn = db.execute(
        select(CalendarConnection).where(
            CalendarConnection.id == connection_id,
            CalendarConnection.workspace_id == ctx.workspace_id,
        )
    ).scalar_one_or_none()
    if conn is None:
        raise HTTPException(status_code=404, detail="Calendar connection not found.")
    if conn.ics_url_vault_key:
        secret_vault.delete_secret(conn.ics_url_vault_key)
    if conn.oauth_token_vault_key:
        secret_vault.delete_secret(conn.oauth_token_vault_key)
    db.delete(conn)
    db.commit()
    return {"id": connection_id, "deleted": True}


@router.get("/sessions")
def list_agent_sessions(
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    rows = (
        db.execute(
            select(AgentSession)
            .where(AgentSession.workspace_id == ctx.workspace_id)
            .order_by(AgentSession.created_at.desc())
            .limit(30)
        )
        .scalars()
        .all()
    )
    return {"sessions": [_serialize_session(r) for r in rows]}


@router.post("/sessions/join-now")
def join_meeting_now(
    payload: JoinNowRequest,
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    from app.services.agent.orchestrator import agent_orchestrator

    try:
        if payload.scheduled_meeting_id:
            session_obj = agent_orchestrator.start_scheduled_session(
                payload.scheduled_meeting_id, headless=payload.headless
            )
        else:
            if not payload.meeting_url or not payload.meeting_url.strip():
                raise HTTPException(
                    status_code=400, detail="Provide meeting_url or scheduled_meeting_id."
                )
            session_obj = agent_orchestrator.start_adhoc_session(
                meeting_url=payload.meeting_url.strip(),
                title=payload.title.strip() or "Ad-hoc Meeting",
                workspace_id=ctx.workspace_id,
                actor_id=ctx.actor_id,
                display_name=payload.display_name,
                disclosure_enabled=payload.disclosure_enabled,
                disclosure_message=payload.disclosure_message,
                headless=payload.headless,
            )
        return _serialize_session(session_obj)
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/leave")
def leave_agent_session(session_id: str) -> dict[str, Any]:
    from app.services.agent.orchestrator import agent_orchestrator

    ok = agent_orchestrator.request_leave(session_id, reason="user_requested")
    if not ok:
        raise HTTPException(status_code=404, detail="No active agent session found for that id.")
    return {"session_id": session_id, "leaving": True}


@router.get("/sessions/{session_id}/status")
def get_agent_session_status(
    session_id: str,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    row = db.execute(
        select(AgentSession).where(
            AgentSession.id == session_id,
            AgentSession.workspace_id == ctx.workspace_id,
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Agent session not found.")
    return _serialize_session(row)


@router.websocket("/sessions/{session_id}/events")
async def session_events_ws(websocket: WebSocket, session_id: str) -> None:
    await websocket.accept()
    loop = asyncio.get_running_loop()
    queue = scheduler_service.event_bus.subscribe(session_id, loop)
    try:
        await websocket.send_json({"type": "connected", "session_id": session_id})
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=20.0)
                await websocket.send_json(event)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "heartbeat", "session_id": session_id})
    except WebSocketDisconnect:
        pass
    finally:
        scheduler_service.event_bus.unsubscribe(session_id, queue)


@router.get("/browser/status")
def get_browser_status() -> dict[str, Any]:
    browsers = hardware_service.detect_installed_browsers()
    profile_dir = get_app_data_dir() / "agent_browser"
    has_profile = profile_dir.is_dir() and any(profile_dir.iterdir())
    settings = load_desktop_settings()
    return {
        "browsers": browsers,
        "available": bool(browsers.get("msedge") or browsers.get("chrome")),
        "profile_dir": str(profile_dir),
        "profile_initialized": has_profile,
        "agent_settings": {
            "agent_display_name": settings.get("agent_display_name"),
            "agent_disclosure_enabled": settings.get("agent_disclosure_enabled"),
            "agent_disclosure_message": settings.get("agent_disclosure_message"),
            "agent_lobby_timeout_sec": settings.get("agent_lobby_timeout_sec"),
            "agent_empty_leave_sec": settings.get("agent_empty_leave_sec"),
            "agent_max_duration_min": settings.get("agent_max_duration_min"),
            "agent_browser_channel": settings.get("agent_browser_channel"),
        },
    }


@router.post("/browser/settings")
def update_agent_settings(payload: AgentSettingsPatch) -> dict[str, Any]:
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    updated = save_desktop_settings(patch)
    return {"settings": updated}


@router.post("/browser/signin")
def open_browser_signin() -> dict[str, Any]:
    from app.services.agent.google_meet_adapter import launch_signin_browser_async

    try:
        return launch_signin_browser_async()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/briefings")
def list_briefings(
    scheduled_meeting_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    stmt = select(BriefingDoc).where(BriefingDoc.workspace_id == ctx.workspace_id)
    if scheduled_meeting_id:
        stmt = stmt.where(BriefingDoc.scheduled_meeting_id == scheduled_meeting_id)
    rows = db.execute(stmt.order_by(BriefingDoc.created_at.desc())).scalars().all()
    return {
        "briefings": [
            {
                "id": b.id,
                "scheduled_meeting_id": b.scheduled_meeting_id,
                "title": b.title,
                "content_text": b.content_text,
                "tags": json.loads(b.tags_json or "[]"),
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
            for b in rows
        ]
    }


@router.post("/briefings")
def create_briefing(
    payload: BriefingCreateRequest,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    doc = BriefingDoc(
        id=_new_id("brf"),
        workspace_id=ctx.workspace_id,
        scheduled_meeting_id=payload.scheduled_meeting_id,
        title=payload.title.strip(),
        content_text=payload.content_text.strip(),
        tags_json=json.dumps(payload.tags),
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return {
        "id": doc.id,
        "scheduled_meeting_id": doc.scheduled_meeting_id,
        "title": doc.title,
        "content_text": doc.content_text,
        "tags": payload.tags,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    }


@router.delete("/briefings/{briefing_id}")
def delete_briefing(
    briefing_id: str,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    doc = db.execute(
        select(BriefingDoc).where(
            BriefingDoc.id == briefing_id,
            BriefingDoc.workspace_id == ctx.workspace_id,
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="Briefing doc not found.")
    db.delete(doc)
    db.commit()
    return {"id": briefing_id, "deleted": True}
