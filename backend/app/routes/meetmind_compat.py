import base64
from pathlib import Path
import shutil
import tempfile
from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings, is_desktop_mode, is_gemini_configured
from app.database import get_db
from app.logging_config import log_app_event
from app.models import Meeting
from app.schemas import (
    MeetingCreateRequest,
    TranscriptIngestRequest,
    TranscriptSegmentIn,
)
from app.security import RequestContext, get_request_context
from app.services import ai_provider, hardware_service, meeting_service, transcript_parser
from app.services.model_manager import model_manager

router = APIRouter(prefix="/api", tags=["meetmind-compat"])

EXTENDED_AUDIO_MIME = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
}
MAX_MEDIA_BYTES = 512 * 1024 * 1024  # 512 MB
MAX_BASE64_MEDIA_BYTES = MAX_MEDIA_BYTES


class CompatTranscriptLine(BaseModel):
    id: str | None = None
    speaker: str = "Speaker 1"
    text: str = ""
    timestamp: str | None = None


class CompatAnalyzeRequest(BaseModel):
    title: str = "Untitled Meeting"
    date: str | None = None
    participants: list[str] = Field(default_factory=list)
    language: str = "en"
    rawTranscript: str = ""
    transcriptLines: list[CompatTranscriptLine] = Field(default_factory=list)


class CompatTranscribeRequest(BaseModel):
    mediaBase64: str
    mimeType: str = "audio/webm"
    fileName: str = "recording.webm"
    language: str = "en-te"
    consentConfirmed: bool = False
    autoDelete: bool = True


class CompatFollowUpRequest(BaseModel):
    meeting: dict[str, Any]
    tone: str = "professional"
    language: str = "en"


@router.get("/health")
def compat_health() -> dict[str, Any]:
    settings = get_settings()
    compute_mode = ai_provider.resolve_compute_mode()
    llm_ready = ai_provider.is_local_llm_ready()
    whisper_ready = ai_provider.is_local_whisper_ready()
    active_llm = model_manager.resolve_active_model_path("llm")
    active_whisper = model_manager.resolve_active_model_path("whisper")
    hw = hardware_service.detect_hardware() if is_desktop_mode() else None
    return {
        "status": "ok",
        "geminiConfigured": settings.gemini_configured,
        "model": settings.gemini_model,
        "fallbackModel": settings.gemini_fallback_model,
        "liveStreaming": True,
        "desktopMode": is_desktop_mode(),
        "computeMode": compute_mode,
        "localReady": bool(llm_ready and whisper_ready),
        "llmReady": llm_ready,
        "whisperReady": whisper_ready,
        "activeLlmModel": active_llm[0] if active_llm else None,
        "activeWhisperModel": active_whisper[0] if active_whisper else None,
        "gpuSummary": hw["gpu_summary"] if hw else None,
    }


def _to_segment_inputs(payload: CompatAnalyzeRequest) -> list[TranscriptSegmentIn]:
    if payload.transcriptLines:
        segments: list[TranscriptSegmentIn] = []
        for idx, line in enumerate(payload.transcriptLines, start=1):
            text = (line.text or "").strip()
            if not text:
                continue
            segments.append(
                TranscriptSegmentIn(
                    segment_id=(line.id or f"s{idx}").strip(),
                    speaker_label=(line.speaker or "Speaker 1").strip(),
                    text=text,
                )
            )
        if segments:
            return segments
    if payload.rawTranscript.strip():
        return transcript_parser.parse_ami_or_plain_text(payload.rawTranscript)
    return []


@router.post("/analyze")
def compat_analyze(
    payload: CompatAnalyzeRequest,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> JSONResponse:
    segments = _to_segment_inputs(payload)
    if not segments:
        return JSONResponse(
            status_code=400,
            content={"error": "Provide a non-empty transcript to analyze."},
        )

    settings = get_settings()
    compute_mode = ai_provider.resolve_compute_mode(ctx)
    effective_key = (ctx.gemini_api_key_override or "").strip() or settings.gemini_api_key
    use_offline_demo = compute_mode == "gemini" and not is_gemini_configured(effective_key)

    # Persist into normalized SQLite database so backend state stays in sync
    meeting = meeting_service.create_meeting(
        db,
        MeetingCreateRequest(
            title=payload.title.strip() or "Untitled Meeting",
            consent_confirmed=True,
            delete_audio_after_processing=True,
        ),
        ctx,
    )
    meeting_service.ingest_transcript(
        db,
        meeting.id,
        TranscriptIngestRequest(segments=segments, source_type="text_json"),
        ctx,
    )

    try:
        result = meeting_service.summarize_meeting(
            db, meeting.id, ctx, offline_demo=use_offline_demo
        )
    except Exception as exc:
        detail = getattr(exc, "detail", str(exc))
        status_code = getattr(exc, "status_code", 502)
        return JSONResponse(
            status_code=status_code,
            content={"error": str(detail)},
        )

    # Map backend SummaryOut + TaskOut[] -> MeetMind RawAnalysisResponse
    active_tasks = [
        t for t in result.tasks if t.status not in {"rejected", "superseded"}
    ]
    raw_tasks = []
    review_items = []
    for t in active_tasks:
        src_id = t.source_segment_ids[0] if t.source_segment_ids else ""
        needs_review = bool(
            t.needs_owner_input or t.needs_deadline_input or not t.grounding_verified
        )
        reasons = []
        if t.needs_owner_input:
            reasons.append("Owner not clearly assigned")
        if t.needs_deadline_input:
            reasons.append("Deadline not specified")
        if not t.grounding_verified:
            reasons.append("Quote could not be verbatim-verified")
        raw_tasks.append(
            {
                "description": t.title,
                "owner": t.owner or "Not Assigned",
                "deadline": t.deadline or "No Deadline Specified",
                "deadlineIso": None,
                "ownerNeedsReview": t.needs_owner_input,
                "deadlineNeedsReview": t.needs_deadline_input,
                "priority": "high" if t.deadline_confidence == "explicit" else "medium",
                "priorityBasis": (
                    "Explicit deadline stated"
                    if t.deadline_confidence == "explicit"
                    else "Standard draft extraction"
                ),
                "sourceSentenceId": src_id,
                "sourceQuote": t.evidence_quote or "",
                "needsReview": needs_review,
                "reviewReason": "; ".join(reasons) if reasons else None,
            }
        )
        if needs_review:
            review_items.append(
                {
                    "item": t.title,
                    "reason": "; ".join(reasons),
                    "sourceQuote": t.evidence_quote or "",
                }
            )

    decisions = [
        {
            "text": d,
            "peopleInvolved": payload.participants,
            "sourceSentenceId": segments[0].segment_id or "s1",
            "sourceQuote": d,
        }
        for d in result.summary.decisions
    ]

    intel = result.summary.intelligence
    analysis_payload = {
        "executiveSummary": result.summary.executive_summary,
        "detailedSummary": (intel.detailed_summary if intel and intel.detailed_summary else result.summary.executive_summary),
        "mainTopics": (intel.main_topics if intel and intel.main_topics else [payload.title.strip() or "Meeting Discussion"]),
        "keyDiscussionPoints": (
            [kp.text for kp in intel.key_discussion_points]
            if intel and intel.key_discussion_points
            else [line.strip() for line in result.summary.executive_summary.splitlines() if line.strip()][:5]
        ),
        "confirmedDecisions": decisions,
        "suggestions": [],
        "scheduledEvents": [],
        "tasks": raw_tasks,
        "unresolvedQuestions": ([q.text for q in intel.unanswered_questions] if intel else []),
        "pendingDiscussions": ([p.model_dump() for p in intel.pending_discussions] if intel else []),
        "participantContributions": ([pc.model_dump() for pc in intel.participant_contributions] if intel else []),
        "risksAndBlockers": ([r.text for r in intel.risks_and_blockers] if intel else []),
        "followUpRecommendations": ([f.model_dump() for f in intel.follow_up_recommendations] if intel else []),
        "nextSteps": [t.title for t in active_tasks[:4]],
        "itemsRequiringReview": review_items,
        "extractionPasses": (intel.extraction_passes if intel else 1),
    }

    return JSONResponse(
        status_code=200,
        content={
            "analysis": analysis_payload,
            "meetingId": meeting.id,
            "modelUsed": result.summary.model_name,
            "offlineDemo": use_offline_demo,
        },
    )


@router.post("/transcribe")
def compat_transcribe(
    payload: CompatTranscribeRequest,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> JSONResponse:
    if not payload.consentConfirmed:
        return JSONResponse(
            status_code=400,
            content={
                "error": "Confirm participant consent before uploading or transcribing audio.",
                "audioDeleted": True,
            },
        )

    ext = Path(payload.fileName or "recording.webm").suffix.lower() or ".webm"
    clean_payload_mime = (payload.mimeType or "audio/webm").split(";", 1)[0].strip().lower()
    mime_type = EXTENDED_AUDIO_MIME.get(ext, clean_payload_mime or "audio/webm")
    media_kind = "video" if mime_type.startswith("video/") else "audio"

    raw_b64 = payload.mediaBase64.strip()
    if "," in raw_b64 and raw_b64.startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1]

    try:
        audio_bytes = base64.b64decode(raw_b64)
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid base64 media payload.", "audioDeleted": True},
        )

    if not audio_bytes:
        return JSONResponse(
            status_code=400,
            content={"error": "Uploaded media file is empty.", "audioDeleted": True},
        )
    if len(audio_bytes) > MAX_BASE64_MEDIA_BYTES:
        return JSONResponse(
            status_code=413,
            content={"error": "Media exceeds 512 MB upload limit.", "audioDeleted": True},
        )

    temp_dir = Path(tempfile.mkdtemp(prefix="minimote_audio_"))
    temp_path = temp_dir / f"upload{ext}"

    try:
        temp_path.write_bytes(audio_bytes)
        segments = ai_provider.transcribe_and_diarize_audio(
            temp_path,
            mime_type,
            ctx=ctx,
            language_hint=payload.language,
        )
        formatted = "\n".join(
            f"{seg.speaker_label}: {seg.text}" for seg in segments if seg.text.strip()
        )
        log_app_event(
            "compat_audio_transcribed",
            workspace_id=ctx.workspace_id,
            actor_id=ctx.actor_id,
            metadata={"ext": ext, "bytes": len(audio_bytes), "segments": len(segments)},
        )
        return JSONResponse(
            status_code=200,
            content={
                "transcript": formatted,
                "audioDeleted": True,
                "mediaKind": media_kind,
            },
        )
    except RuntimeError as exc:
        return JSONResponse(
            status_code=503,
            content={"error": str(exc), "audioDeleted": True},
        )
    except Exception as exc:
        log_app_event(
            "compat_audio_failed",
            level=40,
            workspace_id=ctx.workspace_id,
            actor_id=ctx.actor_id,
            metadata={"error_type": type(exc).__name__},
        )
        return JSONResponse(
            status_code=502,
            content={
                "error": f"Audio transcription failed ({type(exc).__name__}).",
                "audioDeleted": True,
            },
        )
    finally:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        shutil.rmtree(temp_dir, ignore_errors=True)


@router.post("/transcribe/upload")
async def compat_transcribe_upload(
    file: UploadFile = File(...),
    language: str = Form("en-te"),
    consentConfirmed: bool = Form(False),
    autoDelete: bool = Form(True),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> JSONResponse:
    """Memory-safe streaming multipart upload (up to 512 MB) for recorded meetings."""
    if not consentConfirmed:
        await file.close()
        return JSONResponse(
            status_code=400,
            content={
                "error": "Confirm participant consent before uploading or transcribing audio.",
                "audioDeleted": True,
            },
        )

    filename = file.filename or "recording.webm"
    ext = Path(filename).suffix.lower() or ".webm"
    clean_mime = (file.content_type or "audio/webm").split(";", 1)[0].strip().lower()
    mime_type = EXTENDED_AUDIO_MIME.get(ext, clean_mime or "audio/webm")
    if ext not in EXTENDED_AUDIO_MIME and not (
        mime_type.startswith("audio/") or mime_type.startswith("video/")
    ):
        await file.close()
        return JSONResponse(
            status_code=400,
            content={
                "error": "Unsupported media format.",
                "audioDeleted": True,
            },
        )
    media_kind = "video" if mime_type.startswith("video/") else "audio"

    temp_dir = Path(tempfile.mkdtemp(prefix="minimote_audio_"))
    temp_path = temp_dir / f"upload{ext}"
    total_bytes = 0

    try:
        with temp_path.open("wb") as out_file:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_MEDIA_BYTES:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "error": "Media exceeds 512 MB upload limit.",
                            "audioDeleted": True,
                        },
                    )
                out_file.write(chunk)

        if total_bytes == 0:
            return JSONResponse(
                status_code=400,
                content={"error": "Uploaded media file is empty.", "audioDeleted": True},
            )

        segments = ai_provider.transcribe_and_diarize_audio(
            temp_path,
            mime_type,
            ctx=ctx,
            language_hint=language,
        )
        formatted = "\n".join(
            f"{seg.speaker_label}: {seg.text}" for seg in segments if seg.text.strip()
        )
        log_app_event(
            "compat_audio_transcribed_stream",
            workspace_id=ctx.workspace_id,
            actor_id=ctx.actor_id,
            metadata={"ext": ext, "bytes": total_bytes, "segments": len(segments)},
        )
        return JSONResponse(
            status_code=200,
            content={
                "transcript": formatted,
                "audioDeleted": True,
                "mediaKind": media_kind,
            },
        )
    except RuntimeError as exc:
        return JSONResponse(
            status_code=503,
            content={"error": str(exc), "audioDeleted": True},
        )
    except Exception as exc:
        log_app_event(
            "compat_audio_failed",
            level=40,
            workspace_id=ctx.workspace_id,
            actor_id=ctx.actor_id,
            metadata={"error_type": type(exc).__name__},
        )
        return JSONResponse(
            status_code=502,
            content={
                "error": f"Audio transcription failed ({type(exc).__name__}).",
                "audioDeleted": True,
            },
        )
    finally:
        await file.close()
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        shutil.rmtree(temp_dir, ignore_errors=True)


def _build_local_followup(meeting: dict[str, Any], tone: str) -> str:
    title = str(meeting.get("title") or "Meeting")
    summary = str(meeting.get("executiveSummary") or "").strip()
    decisions = meeting.get("decisions") or []
    tasks = [
        t
        for t in (meeting.get("tasks") or [])
        if isinstance(t, dict) and t.get("status") != "rejected"
    ]
    greeting = (
        "Hi team,"
        if tone != "concise"
        else f"Recap — {title}:"
    )
    lines = [greeting, "", f"Here is a concise recap from **{title}**:"]
    if summary:
        lines.append(summary)
    if decisions:
        lines.append("")
        lines.append("Key Decisions:")
        for d in decisions:
            txt = d.get("text") if isinstance(d, dict) else str(d)
            if txt:
                lines.append(f"- {txt}")
    if tasks:
        lines.append("")
        lines.append("Action Items:")
        for t in tasks:
            owner = t.get("owner") or "Not Assigned"
            deadline = t.get("deadline") or "No Deadline Specified"
            lines.append(f"- {t.get('description', '')} — Owner: {owner} | Due: {deadline}")
    return "\n".join(lines).strip()


@router.post("/followup")
def compat_followup(
    payload: CompatFollowUpRequest,
    ctx: RequestContext = Depends(get_request_context),
) -> JSONResponse:
    settings = get_settings()
    compute_mode = ai_provider.resolve_compute_mode(ctx)
    override = (ctx.gemini_api_key_override or "").strip()
    gemini_ready = is_gemini_configured(override) if override else settings.gemini_configured
    if compute_mode == "gemini" and not gemini_ready:
        return JSONResponse(
            status_code=200,
            content={"message": _build_local_followup(payload.meeting, payload.tone)},
        )

    try:
        prompt = (
            f"Write a {payload.tone} follow-up message in {payload.language} "
            "strictly grounded in this meeting record. Do not invent facts or deadlines.\n"
            f"Title: {payload.meeting.get('title')}\n"
            f"Summary: {payload.meeting.get('executiveSummary')}\n"
            f"Decisions: {payload.meeting.get('decisions')}\n"
            f"Tasks: {payload.meeting.get('tasks')}\n"
        )
        text = ai_provider.generate_followup(prompt, ctx=ctx)
        if not text:
            text = _build_local_followup(payload.meeting, payload.tone)
        return JSONResponse(status_code=200, content={"message": text})
    except Exception:
        return JSONResponse(
            status_code=200,
            content={"message": _build_local_followup(payload.meeting, payload.tone)},
        )


def _format_sec_timestamp(sec: float | None) -> str | None:
    if sec is None:
        return None
    total = max(0, int(sec))
    mm = total // 60
    ss = total % 60
    return f"{mm:02d}:{ss:02d}"


def _serialize_meeting_record(detail: Any) -> dict[str, Any]:
    created_iso = detail.created_at.isoformat() if detail.created_at else ""
    updated_iso = detail.updated_at.isoformat() if detail.updated_at else created_iso
    date_str = created_iso[:10] if len(created_iso) >= 10 else ""

    transcript_lines = []
    raw_lines = []
    if detail.latest_transcript and detail.latest_transcript.segments:
        for seg in detail.latest_transcript.segments:
            ts = _format_sec_timestamp(seg.start_sec)
            transcript_lines.append(
                {
                    "id": seg.segment_id,
                    "speaker": seg.speaker_label,
                    "text": seg.text,
                    **({"timestamp": ts} if ts else {}),
                }
            )
            raw_lines.append(f"{seg.speaker_label}: {seg.text}")

    participants = [p.display_name or p.speaker_label for p in detail.participants]
    summary_text = detail.latest_summary.executive_summary if detail.latest_summary else ""
    decisions_raw = detail.latest_summary.decisions if detail.latest_summary else []
    decisions = [
        {
            "id": f"dec-{detail.id}-{idx}",
            "meetingId": detail.id,
            "text": d,
            "status": "confirmed",
            "peopleInvolved": participants,
            "sourceSentenceId": transcript_lines[0]["id"] if transcript_lines else "",
            "sourceQuote": d,
            "createdAt": created_iso,
        }
        for idx, d in enumerate(decisions_raw, start=1)
    ]

    status_map = {
        "draft": "draft",
        "confirmed": "pending",
        "todo": "pending",
        "done": "completed",
        "rejected": "rejected",
        "superseded": "rejected",
    }
    tasks = []
    review_items = []
    for t in detail.tasks:
        if t.status == "superseded":
            continue
        mapped_status = status_map.get(t.status, "draft")
        needs_review = bool(
            t.needs_owner_input or t.needs_deadline_input or not t.grounding_verified
        )
        reasons = []
        if t.needs_owner_input:
            reasons.append("Owner not clearly assigned")
        if t.needs_deadline_input:
            reasons.append("Deadline not specified")
        if not t.grounding_verified:
            reasons.append("Quote could not be verbatim-verified")
        tasks.append(
            {
                "id": t.id,
                "meetingId": detail.id,
                "description": t.title,
                "owner": t.owner or "Not Assigned",
                "deadline": t.deadline or "No Deadline Specified",
                "deadlineNeedsReview": t.needs_deadline_input,
                "ownerNeedsReview": t.needs_owner_input,
                "priority": "high" if t.deadline_confidence == "explicit" else "medium",
                "priorityBasis": (
                    "Explicit deadline stated"
                    if t.deadline_confidence == "explicit"
                    else "Standard draft extraction"
                ),
                "status": mapped_status,
                "approved": t.status in {"confirmed", "todo", "done"},
                "sourceSentenceId": t.source_segment_ids[0] if t.source_segment_ids else "",
                "sourceQuote": t.evidence_quote or "",
                "needsReview": needs_review,
                "reviewReason": "; ".join(reasons) if reasons else None,
                "createdAt": t.created_at.isoformat() if t.created_at else created_iso,
                "updatedAt": t.updated_at.isoformat() if t.updated_at else updated_iso,
            }
        )
        if needs_review:
            review_items.append(
                {
                    "id": f"rev-{t.id}",
                    "item": t.title,
                    "reason": "; ".join(reasons),
                    "sourceQuote": t.evidence_quote or "",
                }
            )

    source_type = detail.latest_transcript.source_type if detail.latest_transcript else "text_json"
    source_mode = "audio" if source_type in {"audio_asr", "live_stream"} else "paste"
    intel = detail.latest_summary.intelligence if detail.latest_summary else None

    return {
        "id": detail.id,
        "title": detail.title,
        "date": date_str,
        "participants": participants,
        "language": "en-te",
        "sourceMode": source_mode,
        "audioDeleted": detail.privacy.audio_deleted or None,
        "isDemo": False,
        "rawTranscript": "\n".join(raw_lines),
        "transcript": transcript_lines,
        "executiveSummary": summary_text,
        "detailedSummary": (intel.detailed_summary if intel and intel.detailed_summary else summary_text),
        "mainTopics": (intel.main_topics if intel and intel.main_topics else [detail.title]),
        "keyDiscussionPoints": (
            [kp.text for kp in intel.key_discussion_points]
            if intel and intel.key_discussion_points
            else [line.strip() for line in summary_text.splitlines() if line.strip()][:5]
        ),
        "decisions": decisions,
        "suggestions": [],
        "scheduledEvents": [],
        "unresolvedQuestions": ([q.text for q in intel.unanswered_questions] if intel else []),
        "pendingDiscussions": ([p.model_dump() for p in intel.pending_discussions] if intel else []),
        "participantContributions": ([pc.model_dump() for pc in intel.participant_contributions] if intel else []),
        "risksAndBlockers": ([r.text for r in intel.risks_and_blockers] if intel else []),
        "followUpRecommendations": ([f.model_dump() for f in intel.follow_up_recommendations] if intel else []),
        "nextSteps": [t["description"] for t in tasks[:4]],
        "reviewItems": review_items,
        "tasks": tasks,
        "createdAt": created_iso,
        "updatedAt": updated_iso,
    }


@router.get("/meetings/sync")
def compat_meetings_sync(
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> JSONResponse:
    rows = (
        db.query(Meeting)
        .filter(
            Meeting.workspace_id == ctx.workspace_id,
            Meeting.status != "purged",
        )
        .order_by(Meeting.updated_at.desc())
        .limit(100)
        .all()
    )
    records = [
        _serialize_meeting_record(meeting_service.build_meeting_detail(db, m))
        for m in rows
    ]
    return JSONResponse(status_code=200, content={"meetings": records})
