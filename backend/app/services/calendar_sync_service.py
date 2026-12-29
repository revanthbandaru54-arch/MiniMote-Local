"""Inbound calendar sync via zero-setup .ics feeds and Google Calendar OAuth2 PKCE."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import secrets
import threading
from typing import Any
from urllib.parse import urlencode
import uuid

from dateutil import parser as dt_parser
from dateutil.rrule import rrulestr
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import load_desktop_settings
from app.logging_config import log_app_event
from app.models import CalendarConnection, ScheduledMeeting
from app.services.secret_vault import secret_vault

_MEET_RE = re.compile(r"https?://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}(?:\?[^\s<>\"']*)?", re.IGNORECASE)
_ZOOM_RE = re.compile(r"https?://[a-z0-9.-]*zoom\.us/j/\d+(?:\?[^\s<>\"']*)?", re.IGNORECASE)
_TEAMS_RE = re.compile(
    r"https?://(?:teams\.microsoft\.com/l/meetup-join/[^\s<>\"']+|teams\.live\.com/meet/[^\s<>\"']+)",
    re.IGNORECASE,
)

_PKCE_LOCK = threading.Lock()
_PENDING_PKCE: dict[str, dict[str, Any]] = {}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def extract_meeting_url(text: str | None) -> tuple[str | None, str]:
    """Extract first supported meeting URL and classify platform."""
    raw = text or ""
    for pattern, platform in (
        (_MEET_RE, "google_meet"),
        (_ZOOM_RE, "zoom"),
        (_TEAMS_RE, "teams"),
    ):
        m = pattern.search(raw)
        if m:
            url = m.group(0).rstrip(".,);]>")
            return url, platform
    return None, "other"


def classify_meeting_platform(url: str) -> str:
    low = (url or "").strip().lower()
    if "meet.google.com" in low:
        return "google_meet"
    if "zoom.us" in low:
        return "zoom"
    if "teams.microsoft.com" in low or "teams.live.com" in low:
        return "teams"
    return "other"


def _unfold_ics_lines(ics_text: str) -> list[str]:
    """Unfold RFC 5545 folded lines (CRLF/LF followed by space or tab)."""
    normalized = ics_text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for line in normalized.split("\n"):
        if line.startswith((" ", "\t")) and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    return lines


def _unescape_ics_text(val: str) -> str:
    return (
        val.replace("\\n", "\n")
        .replace("\\N", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
    )


def _parse_ics_datetime(raw: str) -> datetime | None:
    clean = (raw or "").strip()
    if not clean:
        return None
    try:
        dt = dt_parser.parse(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def parse_ics_events(
    ics_text: str,
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> list[dict[str, Any]]:
    """Parse RFC 5545 VEVENT blocks (including RRULE expansion) with meeting URL extraction."""
    now = window_start or (_utcnow() - timedelta(minutes=15))
    end_limit = window_end or (_utcnow() + timedelta(days=7))
    lines = _unfold_ics_lines(ics_text)

    events: list[dict[str, Any]] = []
    in_event = False
    cur: dict[str, str] = {}

    for line in lines:
        upper = line.upper()
        if upper == "BEGIN:VEVENT":
            in_event = True
            cur = {}
            continue
        if upper == "END:VEVENT":
            if in_event:
                _collect_parsed_vevent(cur, now, end_limit, events)
            in_event = False
            cur = {}
            continue
        if not in_event or ":" not in line:
            continue
        key_part, val_part = line.split(":", 1)
        prop_name = key_part.split(";", 1)[0].strip().upper()
        cur[prop_name] = val_part.strip()

    events.sort(key=lambda e: e["scheduled_start"])
    return events


def _collect_parsed_vevent(
    props: dict[str, str],
    window_start: datetime,
    window_end: datetime,
    out: list[dict[str, Any]],
) -> None:
    if (props.get("STATUS") or "").strip().upper() == "CANCELLED":
        return

    search_blob = "\n".join(
        _unescape_ics_text(props.get(k, ""))
        for k in ("X-GOOGLE-CONFERENCE", "LOCATION", "DESCRIPTION", "URL")
    )
    meeting_url, platform = extract_meeting_url(search_blob)
    if not meeting_url:
        return

    dt_start = _parse_ics_datetime(props.get("DTSTART", ""))
    if dt_start is None:
        return
    dt_end = _parse_ics_datetime(props.get("DTEND", ""))
    duration = (dt_end - dt_start) if (dt_end and dt_end > dt_start) else timedelta(hours=1)

    uid = (props.get("UID") or _new_id("ics")).strip()
    title = _unescape_ics_text(props.get("SUMMARY") or "Scheduled Meeting").strip() or "Scheduled Meeting"
    rrule_raw = (props.get("RRULE") or "").strip()

    if rrule_raw:
        try:
            rule = rrulestr(rrule_raw, dtstart=dt_start)
            occurrences = rule.between(window_start, window_end, inc=True)
            for occ in occurrences[:25]:
                occ_utc = occ.astimezone(timezone.utc) if occ.tzinfo else occ.replace(tzinfo=timezone.utc)
                out.append(
                    {
                        "external_event_id": f"{uid}::{occ_utc.strftime('%Y%m%dT%H%M%SZ')}",
                        "title": title,
                        "platform": platform,
                        "meeting_url": meeting_url,
                        "scheduled_start": occ_utc,
                        "scheduled_end": occ_utc + duration,
                    }
                )
            return
        except Exception:
            pass

    effective_end = dt_start + duration
    if effective_end >= window_start and dt_start <= window_end:
        out.append(
            {
                "external_event_id": uid,
                "title": title,
                "platform": platform,
                "meeting_url": meeting_url,
                "scheduled_start": dt_start,
                "scheduled_end": effective_end,
            }
        )


def upsert_calendar_events(
    db: Session,
    connection: CalendarConnection,
    events: list[dict[str, Any]],
) -> dict[str, int]:
    """Idempotently upsert parsed calendar events into scheduled_meetings."""
    settings = load_desktop_settings()
    created = 0
    updated = 0
    for ev in events:
        ext_id = ev["external_event_id"]
        existing = db.execute(
            select(ScheduledMeeting).where(
                ScheduledMeeting.workspace_id == connection.workspace_id,
                ScheduledMeeting.calendar_connection_id == connection.id,
                ScheduledMeeting.external_event_id == ext_id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.title = ev["title"][:256]
            existing.platform = ev["platform"]
            existing.meeting_url = ev["meeting_url"]
            existing.scheduled_start = ev["scheduled_start"]
            existing.scheduled_end = ev["scheduled_end"]
            updated += 1
        else:
            db.add(
                ScheduledMeeting(
                    id=_new_id("sch"),
                    workspace_id=connection.workspace_id,
                    calendar_connection_id=connection.id,
                    external_event_id=ext_id,
                    title=ev["title"][:256],
                    platform=ev["platform"],
                    meeting_url=ev["meeting_url"],
                    scheduled_start=ev["scheduled_start"],
                    scheduled_end=ev["scheduled_end"],
                    auto_join_enabled=bool(connection.auto_join_default),
                    display_name=settings.get("agent_display_name") or "MiniMote AI Assistant",
                    disclosure_message=(
                        settings.get("agent_disclosure_message")
                        if settings.get("agent_disclosure_enabled", True)
                        else None
                    ),
                    lobby_timeout_sec=int(settings.get("agent_lobby_timeout_sec") or 600),
                    auto_leave_empty_sec=int(settings.get("agent_empty_leave_sec") or 180),
                    max_duration_min=int(settings.get("agent_max_duration_min") or 120),
                    status="scheduled",
                )
            )
            created += 1

    connection.last_synced_at = _utcnow()
    connection.last_error = None
    db.commit()
    return {"created": created, "updated": updated, "total": len(events)}


def sync_ics_connection(db: Session, connection: CalendarConnection) -> dict[str, Any]:
    if not connection.ics_url_vault_key:
        raise ValueError("Missing ICS vault key.")
    ics_url = secret_vault.get_secret(connection.ics_url_vault_key)
    if not ics_url:
        raise ValueError("ICS URL not found in secure vault.")
    with httpx.Client(follow_redirects=True, timeout=20.0) as client:
        resp = client.get(ics_url)
        resp.raise_for_status()
        text = resp.text
    events = parse_ics_events(text)
    counts = upsert_calendar_events(db, connection, events)
    log_app_event(
        "calendar_ics_synced",
        workspace_id=connection.workspace_id,
        metadata={"connection_id": connection.id, **counts},
    )
    return counts


def _pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def start_google_oauth_pkce(
    *,
    client_id: str | None = None,
    redirect_uri: str = "http://127.0.0.1:8000/api/agent/calendar/oauth/callback",
    workspace_id: str = "default-workspace",
    auto_join_default: bool = False,
) -> dict[str, Any]:
    eff_client_id = (
        (client_id or "").strip()
        or secret_vault.get_secret("google_oauth_client_id")
        or os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    )
    if not eff_client_id:
        raise ValueError(
            "Provide a Google Desktop OAuth Client ID (or use Zero-Setup .ics Calendar Feed URL)."
        )
    if client_id and client_id.strip():
        secret_vault.set_secret("google_oauth_client_id", client_id.strip())

    state = secrets.token_urlsafe(24)
    verifier, challenge = _pkce_pair()
    with _PKCE_LOCK:
        _PENDING_PKCE[state] = {
            "verifier": verifier,
            "client_id": eff_client_id,
            "redirect_uri": redirect_uri,
            "workspace_id": workspace_id,
            "auto_join_default": auto_join_default,
            "created_at": _utcnow(),
        }
    params = {
        "client_id": eff_client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/calendar.readonly openid email",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)
    return {"auth_url": auth_url, "state": state, "redirect_uri": redirect_uri}


def complete_google_oauth_pkce(
    db: Session,
    *,
    code: str,
    state: str,
    client_secret: str | None = None,
) -> CalendarConnection:
    with _PKCE_LOCK:
        pending = _PENDING_PKCE.pop(state, None)
    if pending is None:
        raise ValueError("Invalid or expired OAuth state token.")

    token_data: dict[str, str] = {
        "client_id": pending["client_id"],
        "code": code.strip(),
        "code_verifier": pending["verifier"],
        "grant_type": "authorization_code",
        "redirect_uri": pending["redirect_uri"],
    }
    eff_secret = (client_secret or "").strip() or os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    if eff_secret:
        token_data["client_secret"] = eff_secret

    with httpx.Client(timeout=20.0) as client:
        resp = client.post("https://oauth2.googleapis.com/token", data=token_data)
        resp.raise_for_status()
        tokens = resp.json()

    expires_in = int(tokens.get("expires_in") or 3600)
    token_bundle = {
        "access_token": tokens.get("access_token"),
        "refresh_token": tokens.get("refresh_token"),
        "client_id": pending["client_id"],
        "expires_at": (_utcnow() + timedelta(seconds=max(60, expires_in - 60))).isoformat(),
    }

    email: str | None = None
    if token_bundle["access_token"]:
        try:
            with httpx.Client(timeout=10.0) as client:
                uinfo = client.get(
                    "https://www.googleapis.com/oauth2/v2/userinfo",
                    headers={"Authorization": f"Bearer {token_bundle['access_token']}"},
                )
                if uinfo.status_code == 200:
                    email = uinfo.json().get("email")
        except Exception:
            pass

    conn_id = _new_id("cal")
    vault_key = f"cal_google_oauth_{conn_id}"
    secret_vault.set_secret(vault_key, json.dumps(token_bundle))

    conn = CalendarConnection(
        id=conn_id,
        workspace_id=pending["workspace_id"],
        provider="google_oauth",
        label=f"Google Calendar ({email})" if email else "Google Calendar",
        account_email=email,
        oauth_token_vault_key=vault_key,
        sync_enabled=True,
        auto_join_default=bool(pending["auto_join_default"]),
    )
    db.add(conn)
    db.commit()
    db.refresh(conn)
    return conn


def _get_valid_google_access_token(connection: CalendarConnection) -> str:
    if not connection.oauth_token_vault_key:
        raise ValueError("Missing Google OAuth vault key.")
    raw = secret_vault.get_secret(connection.oauth_token_vault_key)
    if not raw:
        raise ValueError("Google OAuth tokens not found in DPAPI vault.")
    bundle = json.loads(raw)
    expires_at = _parse_ics_datetime(bundle.get("expires_at", ""))
    if bundle.get("access_token") and expires_at and expires_at > _utcnow():
        return str(bundle["access_token"])

    refresh_token = bundle.get("refresh_token")
    client_id = bundle.get("client_id")
    if not refresh_token or not client_id:
        raise RuntimeError("Google OAuth session expired. Reconnect Google Calendar.")

    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        resp.raise_for_status()
        refreshed = resp.json()

    bundle["access_token"] = refreshed["access_token"]
    expires_in = int(refreshed.get("expires_in") or 3600)
    bundle["expires_at"] = (_utcnow() + timedelta(seconds=max(60, expires_in - 60))).isoformat()
    secret_vault.set_secret(connection.oauth_token_vault_key, json.dumps(bundle))
    return str(bundle["access_token"])


def sync_google_oauth_connection(db: Session, connection: CalendarConnection) -> dict[str, Any]:
    access_token = _get_valid_google_access_token(connection)
    now = _utcnow()
    params = {
        "singleEvents": "true",
        "orderBy": "startTime",
        "timeMin": (now - timedelta(minutes=15)).isoformat(),
        "timeMax": (now + timedelta(days=7)).isoformat(),
        "maxResults": "100",
    }
    with httpx.Client(timeout=20.0) as client:
        resp = client.get(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
        )
        resp.raise_for_status()
        body = resp.json()

    events: list[dict[str, Any]] = []
    for item in body.get("items") or []:
        if item.get("status") == "cancelled":
            continue
        url_candidates = [item.get("hangoutLink") or ""]
        conf = item.get("conferenceData") or {}
        for ep in conf.get("entryPoints") or []:
            if ep.get("uri"):
                url_candidates.append(str(ep["uri"]))
        url_candidates.append(str(item.get("location") or ""))
        url_candidates.append(str(item.get("description") or ""))
        meeting_url, platform = extract_meeting_url("\n".join(url_candidates))
        if not meeting_url:
            continue
        start_obj = item.get("start") or {}
        end_obj = item.get("end") or {}
        dt_start = _parse_ics_datetime(start_obj.get("dateTime") or start_obj.get("date") or "")
        if dt_start is None:
            continue
        dt_end = _parse_ics_datetime(end_obj.get("dateTime") or end_obj.get("date") or "")
        events.append(
            {
                "external_event_id": str(item.get("id") or _new_id("gcal")),
                "title": str(item.get("summary") or "Google Calendar Meeting"),
                "platform": platform,
                "meeting_url": meeting_url,
                "scheduled_start": dt_start,
                "scheduled_end": dt_end or (dt_start + timedelta(hours=1)),
            }
        )

    counts = upsert_calendar_events(db, connection, events)
    log_app_event(
        "calendar_google_synced",
        workspace_id=connection.workspace_id,
        metadata={"connection_id": connection.id, **counts},
    )
    return counts


def sync_connection(db: Session, connection: CalendarConnection) -> dict[str, Any]:
    try:
        if connection.provider == "ics_url":
            return sync_ics_connection(db, connection)
        if connection.provider == "google_oauth":
            return sync_google_oauth_connection(db, connection)
        raise ValueError(f"Unsupported calendar provider: {connection.provider}")
    except Exception as exc:
        connection.last_error = f"{type(exc).__name__}: {exc}"[:500]
        db.commit()
        raise
