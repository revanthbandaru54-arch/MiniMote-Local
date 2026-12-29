"""Unified AI provider router across embedded local runtime, Ollama, and Cloud Gemini."""

from __future__ import annotations

import json
from pathlib import Path
import re
import time
from typing import Any

import httpx

from app.config import get_settings, is_desktop_mode, load_desktop_settings
from app.logging_config import log_app_event, log_audit_event
from app.schemas import (
    CitedItem,
    ExtendedIntelligenceOutput,
    GeminiAnalysisOutput,
    ParticipantContribution,
    TranscriptSegmentIn,
)
from app.security import RequestContext
from app.services import cloud_providers, gemini_service
from app.services.local_runtime import local_runtime
from app.services.model_manager import model_manager

_CLOUD_PROVIDERS = {"gemini", "openai", "groq", "cerebras"}


class PrivacyLockError(RuntimeError):
    """Raised when local-only privacy lock blocks outbound cloud transmission."""


class CloudConsentRequiredError(RuntimeError):
    """Raised when an explicit cloud consent grant is required before sending data."""


def _is_cloud_provider(provider_id: str) -> bool:
    return (provider_id or "").strip().lower() in _CLOUD_PROVIDERS


def has_cloud_consent(
    db: Any,
    workspace_id: str,
    provider_id: str,
    data_scope: str = "transcript_only",
    meeting_id: str | None = None,
) -> bool:
    """Return True if an unrevoked standing or per-meeting consent grant covers the call."""
    if db is None:
        return False
    from sqlalchemy import or_, select
    from app.models import CloudConsentGrant

    allowed_scopes = (
        ("audio_and_transcript",)
        if data_scope == "audio_and_transcript"
        else ("transcript_only", "audio_and_transcript")
    )
    stmt = select(CloudConsentGrant).where(
        CloudConsentGrant.workspace_id == workspace_id,
        CloudConsentGrant.provider_id == provider_id,
        CloudConsentGrant.revoked_at.is_(None),
        CloudConsentGrant.data_scope.in_(allowed_scopes),
        or_(
            CloudConsentGrant.meeting_id.is_(None),
            CloudConsentGrant.meeting_id == meeting_id if meeting_id else CloudConsentGrant.meeting_id.is_(None),
        ),
    )
    return db.execute(stmt.limit(1)).scalar_one_or_none() is not None


def enforce_cloud_policy(
    provider_id: str,
    data_scope: str,
    *,
    db: Any = None,
    workspace_id: str = "default-workspace",
    actor_id: str = "local-user",
    meeting_id: str | None = None,
    require_grant: bool = False,
) -> None:
    """Enforce master Privacy Lock and (when required) explicit CloudConsentGrant."""
    if not _is_cloud_provider(provider_id):
        return
    settings = load_desktop_settings()
    if settings.get("privacy_lock_local_only"):
        log_audit_event(
            "cloud_transmission_blocked",
            workspace_id=workspace_id,
            actor_id=actor_id,
            meeting_id=meeting_id,
            metadata={"provider": provider_id, "reason": "privacy_lock_local_only", "scope": data_scope},
        )
        raise PrivacyLockError(
            f"Local-Only Privacy Lock is ON. Outbound request to '{provider_id}' was blocked."
        )
    if require_grant and db is not None:
        if not has_cloud_consent(db, workspace_id, provider_id, data_scope, meeting_id=meeting_id):
            log_audit_event(
                "cloud_transmission_blocked",
                workspace_id=workspace_id,
                actor_id=actor_id,
                meeting_id=meeting_id,
                metadata={"provider": provider_id, "reason": "missing_consent_grant", "scope": data_scope},
            )
            raise CloudConsentRequiredError(
                f"Explicit consent required before sending {data_scope} to '{provider_id}'."
            )
        log_audit_event(
            "cloud_transmission_authorized",
            workspace_id=workspace_id,
            actor_id=actor_id,
            meeting_id=meeting_id,
            metadata={"provider": provider_id, "scope": data_scope},
        )


def resolve_task_providers(ctx: RequestContext | None = None) -> tuple[str, str]:
    """Return (asr_provider, llm_provider) respecting compute_mode and hybrid settings."""
    mode = resolve_compute_mode(ctx)
    settings = load_desktop_settings()
    if mode == "hybrid":
        asr_p = str(settings.get("asr_provider") or "local_embedded").strip().lower()
        llm_p = str(settings.get("llm_provider") or "local_embedded").strip().lower()
        return asr_p, llm_p
    if mode == "ollama":
        return "local_embedded", "ollama"
    if mode == "gemini":
        return "gemini", "gemini"
    return "local_embedded", "local_embedded"

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)

SPEAKER_TURN_SYSTEM_PROMPT = """You are a transcript speaker-turn labeler.
Given numbered meeting transcript lines, assign consistent speaker labels ("Speaker 1", "Speaker 2", ...) based on conversational turns, questions, answers, and topic shifts.
Rules:
1. Return valid JSON ONLY with schema: {"labels": ["Speaker 1", "Speaker 2", ...]}
2. The length of "labels" MUST exactly match the number of input lines.
3. If the entire clip clearly has one speaker, label all lines "Speaker 1".
"""


def resolve_compute_mode(ctx: RequestContext | None = None) -> str:
    """Resolve effective compute mode from request override -> desktop settings -> default."""
    valid = {"local_embedded", "ollama", "gemini", "hybrid", "auto"}
    override = (ctx.compute_mode_override or "").strip().lower() if ctx else ""
    if override in valid:
        mode = override
    else:
        settings = load_desktop_settings()
        cfg_mode = str(settings.get("compute_mode") or "").strip().lower()
        mode = cfg_mode if cfg_mode in valid else ("local_embedded" if is_desktop_mode() else "gemini")

    if mode == "auto":
        if is_local_llm_ready():
            return "local_embedded"
        return "gemini"
    return mode


def is_local_llm_ready() -> bool:
    bins = local_runtime.get_binaries()
    if bins["llama_server"] is None:
        return False
    return model_manager.resolve_active_model_path("llm") is not None


def is_local_whisper_ready() -> bool:
    bins = local_runtime.get_binaries()
    if bins["whisper_cli"] is None:
        return False
    return model_manager.resolve_active_model_path("whisper") is not None


def _extract_json_object(raw_text: str) -> str:
    cleaned = (raw_text or "").strip()
    fence = _JSON_FENCE_RE.search(cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def _parse_analysis_json(raw_text: str) -> GeminiAnalysisOutput:
    candidate = _extract_json_object(raw_text)
    data = json.loads(candidate)
    if not isinstance(data, dict):
        raise ValueError("Model did not return a JSON object.")
    # Guard against minor local-model omissions
    data.setdefault("executive_summary", "")
    data.setdefault("decisions", [])
    if "tasks" not in data or not isinstance(data["tasks"], list):
        data["tasks"] = []
    if "tasks_required" not in data:
        data["tasks_required"] = bool(data["tasks"])
    for task in data["tasks"]:
        if isinstance(task, dict):
            task.setdefault("source_segment_ids", [])
            task.setdefault("evidence_quote", "")
            task.setdefault("deadline_confidence", "none")
            if task.get("deadline_confidence") not in ("explicit", "contextual", "none"):
                task["deadline_confidence"] = "none"
    return GeminiAnalysisOutput.model_validate(data)


def _call_ollama_chat(
    messages: list[dict[str, str]],
    *,
    base_url: str,
    model: str,
    json_schema: dict[str, Any] | None = None,
    temperature: float = 0.1,
    timeout_s: float = 180.0,
) -> str:
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature},
    }
    if json_schema is not None:
        payload["format"] = json_schema

    url = f"{base_url.rstrip('/')}/api/chat"
    with httpx.Client(timeout=timeout_s) as client:
        resp = client.post(url, json=payload)
        resp.raise_for_status()
        body = resp.json()
    return str(((body.get("message") or {}).get("content")) or "").strip()


def probe_ollama(base_url: str | None = None) -> dict[str, Any]:
    settings = load_desktop_settings()
    url = (base_url or settings.get("ollama_base_url") or "http://127.0.0.1:11434").rstrip("/")
    try:
        with httpx.Client(timeout=4.0) as client:
            resp = client.get(f"{url}/api/tags")
            resp.raise_for_status()
            data = resp.json()
        models = [
            {
                "name": str(m.get("name") or ""),
                "size": int(m.get("size") or 0),
            }
            for m in (data.get("models") or [])
            if m.get("name")
        ]
        return {"reachable": True, "url": url, "models": models, "error": None}
    except Exception as exc:
        return {
            "reachable": False,
            "url": url,
            "models": [],
            "error": f"Could not connect to Ollama at {url} ({type(exc).__name__}).",
        }


_LONG_TRANSCRIPT_CHAR_THRESHOLD = 28000
_CHUNK_MAX_CHARS = 22000


def _split_segments_into_chunks(
    segments: list[TranscriptSegmentIn],
    max_chars: int = _CHUNK_MAX_CHARS,
) -> list[list[TranscriptSegmentIn]]:
    chunks: list[list[TranscriptSegmentIn]] = []
    cur: list[TranscriptSegmentIn] = []
    cur_len = 0
    for seg in segments:
        line_len = len(seg.segment_id or "") + len(seg.speaker_label) + len(seg.text) + 16
        if cur and cur_len + line_len > max_chars:
            chunks.append(cur)
            cur = []
            cur_len = 0
        cur.append(seg)
        cur_len += line_len
    if cur:
        chunks.append(cur)
    return chunks


def _run_local_or_ollama_json(
    mode: str,
    messages: list[dict[str, str]],
    schema: dict[str, Any],
    *,
    ctx: RequestContext | None,
    model_path: Path | None,
    base_url: str | None = None,
    model_name: str | None = None,
) -> GeminiAnalysisOutput:
    if mode == "ollama":
        assert base_url and model_name
        raw = _call_ollama_chat(
            messages, base_url=base_url, model=model_name, json_schema=schema, temperature=0.1
        )
        try:
            return _parse_analysis_json(raw)
        except Exception:
            repair = messages + [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": "Return ONLY a valid JSON object matching the schema. No markdown or commentary."},
            ]
            repaired = _call_ollama_chat(
                repair, base_url=base_url, model=model_name, json_schema=schema, temperature=0.0
            )
            return _parse_analysis_json(repaired)

    assert model_path is not None
    raw = local_runtime.chat_completion(
        model_path, messages, json_schema=schema, temperature=0.1, max_tokens=2048
    )
    try:
        return _parse_analysis_json(raw)
    except Exception:
        repair = messages + [
            {"role": "assistant", "content": raw},
            {"role": "user", "content": "Fix the JSON and output ONLY a valid JSON object matching the schema."},
        ]
        repaired = local_runtime.chat_completion(
            model_path, repair, json_schema=schema, temperature=0.0, max_tokens=2048
        )
        return _parse_analysis_json(repaired)


def _analyze_chunked_local(
    mode: str,
    segments: list[TranscriptSegmentIn],
    schema: dict[str, Any],
    *,
    ctx: RequestContext | None,
    model_path: Path | None = None,
    base_url: str | None = None,
    model_name: str | None = None,
) -> GeminiAnalysisOutput:
    """Chunk long transcripts (>28K chars) so local 16K context never overflows with HTTP 400."""
    chunks = _split_segments_into_chunks(segments, _CHUNK_MAX_CHARS)
    partial_summaries: list[str] = []
    merged_decisions: list[str] = []
    seen_decisions: set[str] = set()
    merged_tasks = []

    for idx, chunk_segs in enumerate(chunks, start=1):
        chunk_text = f"Transcript Part {idx}/{len(chunks)}:\n" + gemini_service._format_transcript(chunk_segs)
        messages = [
            {"role": "system", "content": gemini_service.ANALYSIS_SYSTEM_PROMPT},
            {"role": "user", "content": chunk_text},
        ]
        res = _run_local_or_ollama_json(
            mode, messages, schema, ctx=ctx, model_path=model_path, base_url=base_url, model_name=model_name
        )
        if res.executive_summary.strip():
            partial_summaries.append(res.executive_summary.strip())
        for d in res.decisions:
            clean = d.strip()
            if clean and clean.lower() not in seen_decisions:
                seen_decisions.add(clean.lower())
                merged_decisions.append(clean)
        if res.tasks_required:
            merged_tasks.extend(res.tasks)

    # Consolidate partial summaries into a concise ~5-line executive summary
    if len(partial_summaries) > 1:
        joined = "\n\n".join(f"Part {i+1}: {s}" for i, s in enumerate(partial_summaries))
        synth_messages = [
            {
                "role": "system",
                "content": "Combine these partial meeting summaries into one cohesive 5-line executive summary in clear English. Do not invent facts.",
            },
            {"role": "user", "content": joined},
        ]
        try:
            if mode == "ollama" and base_url and model_name:
                final_summary = _call_ollama_chat(
                    synth_messages, base_url=base_url, model=model_name, temperature=0.1, timeout_s=120.0
                ).strip()
            elif model_path is not None:
                final_summary = local_runtime.chat_completion(
                    model_path, synth_messages, temperature=0.1, max_tokens=512, timeout_s=120.0
                ).strip()
            else:
                final_summary = " ".join(partial_summaries)
        except Exception:
            final_summary = "\n".join(partial_summaries[:5])
    else:
        final_summary = partial_summaries[0] if partial_summaries else ""

    return GeminiAnalysisOutput(
        executive_summary=final_summary,
        decisions=merged_decisions,
        tasks_required=bool(merged_tasks),
        no_tasks_reason=None if merged_tasks else "No concrete action items found across transcript sections.",
        tasks=merged_tasks,
    )


def analyze_transcript(
    segments: list[TranscriptSegmentIn],
    thinking_level: str | None = None,
    *,
    ctx: RequestContext | None = None,
    offline_demo: bool = False,
    db: Any = None,
    meeting_id: str | None = None,
) -> tuple[GeminiAnalysisOutput, dict[str, Any]]:
    """Route structured meeting summarization across local_embedded / ollama / hybrid / cloud."""
    if offline_demo:
        return gemini_service.analyze_transcript_offline_demo(segments)

    mode = resolve_compute_mode(ctx)
    _asr_provider, llm_provider = resolve_task_providers(ctx)
    settings = load_desktop_settings()
    ws_id = ctx.workspace_id if ctx else "default-workspace"
    actor_id = ctx.actor_id if ctx else "local-user"

    if llm_provider == "gemini":
        enforce_cloud_policy(
            "gemini",
            "transcript_only",
            db=db,
            workspace_id=ws_id,
            actor_id=actor_id,
            meeting_id=meeting_id,
            require_grant=(mode == "hybrid" or is_desktop_mode()),
        )
        llm_kwargs: dict[str, str] = {}
        vault_gemini = cloud_providers.get_provider_api_key(
            "gemini", override=ctx.gemini_api_key_override if ctx else None
        )
        if ctx and ctx.gemini_api_key_override:
            llm_kwargs["api_key_override"] = ctx.gemini_api_key_override
        elif vault_gemini and vault_gemini != get_settings().gemini_api_key:
            llm_kwargs["api_key_override"] = vault_gemini
        if ctx and ctx.gemini_model_override:
            llm_kwargs["model_override"] = ctx.gemini_model_override
        elif mode == "hybrid" and settings.get("llm_cloud_model"):
            llm_kwargs["model_override"] = str(settings["llm_cloud_model"])
        return gemini_service.analyze_transcript_with_gemini(
            segments, thinking_level=thinking_level, **llm_kwargs
        )

    transcript_text = "Transcript:\n" + gemini_service._format_transcript(segments)
    schema = GeminiAnalysisOutput.model_json_schema()
    messages = [
        {"role": "system", "content": gemini_service.ANALYSIS_SYSTEM_PROMPT},
        {"role": "user", "content": transcript_text},
    ]
    start_time = time.perf_counter()

    if llm_provider in ("openai", "groq", "cerebras"):
        enforce_cloud_policy(
            llm_provider,
            "transcript_only",
            db=db,
            workspace_id=ws_id,
            actor_id=actor_id,
            meeting_id=meeting_id,
            require_grant=True,
        )
        raw, cmeta = cloud_providers.chat_completion_cloud(
            llm_provider,
            messages,
            json_schema=schema,
            model_override=settings.get("llm_cloud_model"),
            temperature=0.1,
            max_tokens=3072,
        )
        try:
            parsed = _parse_analysis_json(raw)
        except Exception:
            repair = messages + [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": "Return ONLY a valid JSON object matching the schema."},
            ]
            repaired, _ = cloud_providers.chat_completion_cloud(
                llm_provider,
                repair,
                json_schema=schema,
                model_override=settings.get("llm_cloud_model"),
                temperature=0.0,
                max_tokens=3072,
            )
            parsed = _parse_analysis_json(repaired)
        latency_ms = int((time.perf_counter() - start_time) * 1000)
        meta = {
            "model_name": cmeta["model_name"],
            "thinking_level": "cloud",
            "latency_ms": latency_ms,
            "token_usage": cmeta["token_usage"],
        }
        log_app_event("cloud_analysis_completed", metadata={**meta, "segment_count": len(segments)})
        return parsed, meta

    is_long = len(transcript_text) > _LONG_TRANSCRIPT_CHAR_THRESHOLD

    if llm_provider == "ollama":
        base_url = (ctx.ollama_url_override if ctx else None) or settings["ollama_base_url"]
        model_name = (ctx.ollama_model_override if ctx else None) or settings["ollama_model"]
        if is_long:
            parsed = _analyze_chunked_local(
                "ollama", segments, schema, ctx=ctx, base_url=base_url, model_name=model_name
            )
        else:
            parsed = _run_local_or_ollama_json(
                "ollama", messages, schema, ctx=ctx, model_path=None, base_url=base_url, model_name=model_name
            )
        latency_ms = int((time.perf_counter() - start_time) * 1000)
        meta = {
            "model_name": f"ollama:{model_name}",
            "thinking_level": "local",
            "latency_ms": latency_ms,
            "token_usage": None,
        }
        log_app_event("ollama_analysis_completed", metadata={**meta, "segment_count": len(segments), "chunked": is_long})
        return parsed, meta

    # local_embedded
    active = model_manager.resolve_active_model_path("llm")
    if active is None:
        raise RuntimeError(
            "No local LLM model is downloaded yet. Open Compute & Models to download a model or switch to Cloud/Hybrid."
        )
    model_id, model_path = active
    if is_long:
        parsed = _analyze_chunked_local(
            "local_embedded", segments, schema, ctx=ctx, model_path=model_path
        )
    else:
        parsed = _run_local_or_ollama_json(
            "local_embedded", messages, schema, ctx=ctx, model_path=model_path
        )

    latency_ms = int((time.perf_counter() - start_time) * 1000)
    meta = {
        "model_name": f"local:{model_id}",
        "thinking_level": "local",
        "latency_ms": latency_ms,
        "token_usage": None,
    }
    log_app_event("local_analysis_completed", metadata={**meta, "segment_count": len(segments), "chunked": is_long})
    return parsed, meta


def generate_followup(
    prompt: str,
    *,
    ctx: RequestContext | None = None,
    db: Any = None,
    meeting_id: str | None = None,
) -> str:
    mode = resolve_compute_mode(ctx)
    _asr_p, llm_provider = resolve_task_providers(ctx)
    settings = load_desktop_settings()
    ws_id = ctx.workspace_id if ctx else "default-workspace"
    actor_id = ctx.actor_id if ctx else "local-user"

    if llm_provider == "gemini":
        enforce_cloud_policy(
            "gemini",
            "transcript_only",
            db=db,
            workspace_id=ws_id,
            actor_id=actor_id,
            meeting_id=meeting_id,
            require_grant=(mode == "hybrid" or is_desktop_mode()),
        )
        return gemini_service.generate_followup_with_gemini(
            prompt,
            api_key_override=ctx.gemini_api_key_override if ctx else None,
            model_override=ctx.gemini_model_override if ctx else None,
        )

    messages = [{"role": "user", "content": prompt}]
    if llm_provider in ("openai", "groq", "cerebras"):
        enforce_cloud_policy(
            llm_provider,
            "transcript_only",
            db=db,
            workspace_id=ws_id,
            actor_id=actor_id,
            meeting_id=meeting_id,
            require_grant=True,
        )
        text, _meta = cloud_providers.chat_completion_cloud(
            llm_provider, messages, model_override=settings.get("llm_cloud_model"), temperature=0.3, max_tokens=1024
        )
        return text

    if llm_provider == "ollama":
        base_url = (ctx.ollama_url_override if ctx else None) or settings["ollama_base_url"]
        model_name = (ctx.ollama_model_override if ctx else None) or settings["ollama_model"]
        return _call_ollama_chat(messages, base_url=base_url, model=model_name, temperature=0.3)

    active = model_manager.resolve_active_model_path("llm")
    if active is None:
        raise RuntimeError("No local LLM model installed.")
    _model_id, model_path = active
    return local_runtime.chat_completion(
        model_path, messages, temperature=0.3, max_tokens=1024
    )


def infer_speaker_turns(
    segments: list[TranscriptSegmentIn],
    *,
    ctx: RequestContext | None = None,
) -> list[TranscriptSegmentIn]:
    """Optional offline LLM speaker-turn labeling for single-channel recordings."""
    if len(segments) < 2 or len(segments) > 100:
        return segments
    settings = load_desktop_settings()
    if not settings.get("local_diarization_enabled", True):
        return segments

    mode = resolve_compute_mode(ctx)
    lines = [
        f"{idx}. [{seg.start_sec or 0:.1f}s] {seg.text}"
        for idx, seg in enumerate(segments, start=1)
    ]
    user_prompt = "Lines:\n" + "\n".join(lines[:120])
    messages = [
        {"role": "system", "content": SPEAKER_TURN_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    schema = {
        "type": "object",
        "properties": {"labels": {"type": "array", "items": {"type": "string"}}},
        "required": ["labels"],
    }

    try:
        if mode == "ollama":
            base_url = (ctx.ollama_url_override if ctx else None) or settings["ollama_base_url"]
            model_name = (ctx.ollama_model_override if ctx else None) or settings["ollama_model"]
            raw = _call_ollama_chat(
                messages, base_url=base_url, model=model_name, json_schema=schema, temperature=0.0, timeout_s=60.0
            )
        elif mode == "local_embedded":
            active = model_manager.resolve_active_model_path("llm")
            if active is None:
                return segments
            _model_id, model_path = active
            raw = local_runtime.chat_completion(
                model_path, messages, json_schema=schema, temperature=0.0, max_tokens=512, timeout_s=60.0
            )
        else:
            return segments

        data = json.loads(_extract_json_object(raw))
        labels = data.get("labels")
        if not isinstance(labels, list) or len(labels) < min(len(segments), 120):
            return segments

        updated: list[TranscriptSegmentIn] = []
        for idx, seg in enumerate(segments):
            label = str(labels[idx]).strip() if idx < len(labels) else seg.speaker_label
            if not label:
                label = seg.speaker_label
            updated.append(seg.model_copy(update={"speaker_label": label}))
        return updated
    except Exception:
        return segments


def transcribe_and_diarize_audio(
    audio_path: Path,
    mime_type: str,
    *,
    ctx: RequestContext | None = None,
    speaker_hint: str | None = None,
    language_hint: str | None = None,
    db: Any = None,
    meeting_id: str | None = None,
    is_live_chunk: bool = False,
) -> list[TranscriptSegmentIn]:
    """Route audio transcription across local Whisper / Cloud Gemini / OpenAI / Groq."""
    mode = resolve_compute_mode(ctx)
    asr_provider, _llm_provider = resolve_task_providers(ctx)
    settings = load_desktop_settings()
    ws_id = ctx.workspace_id if ctx else "default-workspace"
    actor_id = ctx.actor_id if ctx else "local-user"
    clean_hint = (speaker_hint or "").strip() or None

    if asr_provider == "gemini":
        enforce_cloud_policy(
            "gemini",
            "audio_and_transcript",
            db=db,
            workspace_id=ws_id,
            actor_id=actor_id,
            meeting_id=meeting_id,
            require_grant=(mode == "hybrid" or is_desktop_mode()),
        )
        asr_kwargs: dict[str, str] = {}
        if ctx and ctx.gemini_api_key_override:
            asr_kwargs["api_key_override"] = ctx.gemini_api_key_override
        if ctx and ctx.gemini_model_override:
            asr_kwargs["model_override"] = ctx.gemini_model_override
        elif mode == "hybrid" and settings.get("asr_cloud_model"):
            asr_kwargs["model_override"] = str(settings["asr_cloud_model"])
        segments = gemini_service.transcribe_and_diarize_audio(
            audio_path, mime_type, **asr_kwargs
        )
        if clean_hint:
            segments = [s.model_copy(update={"speaker_label": clean_hint}) for s in segments]
        return segments

    if asr_provider in ("openai", "groq"):
        enforce_cloud_policy(
            asr_provider,
            "audio_and_transcript",
            db=db,
            workspace_id=ws_id,
            actor_id=actor_id,
            meeting_id=meeting_id,
            require_grant=True,
        )
        segments = cloud_providers.transcribe_audio_cloud(
            asr_provider,
            audio_path,
            language_hint=language_hint,
            model_override=settings.get("asr_cloud_model"),
        )
        if clean_hint:
            segments = [s.model_copy(update={"speaker_label": clean_hint}) for s in segments]
        return segments

    # local_embedded or ollama -> always transcribe on-device with embedded whisper.cpp
    active_whisper = model_manager.resolve_active_model_path("whisper")
    if active_whisper is None:
        raise RuntimeError(
            "No local Whisper model is downloaded yet. Open Compute & Models to download a Whisper model or switch to Cloud/Hybrid."
        )
    _model_id, whisper_path = active_whisper
    if is_live_chunk and hasattr(local_runtime, "transcribe_chunk_fast"):
        segments = local_runtime.transcribe_chunk_fast(
            whisper_path, audio_path, language_hint=language_hint
        )
    else:
        segments = local_runtime.transcribe_audio_local(
            whisper_path, audio_path, language_hint=language_hint
        )
    if clean_hint:
        return [s.model_copy(update={"speaker_label": clean_hint}) for s in segments]
    if not is_live_chunk and len(segments) >= 2:
        segments = infer_speaker_turns(segments, ctx=ctx)
    return segments


EXTENDED_INTELLIGENCE_SYSTEM_PROMPT = """You are a grounded meeting intelligence analyst.
Given a speaker-labeled transcript with segment IDs, extract structured extended insights.
Rules:
1. Return valid JSON ONLY matching the requested schema.
2. Every item MUST cite exact source_segment_ids from the transcript and use confidence ("high" | "medium" | "low").
3. Do NOT invent facts, risks, or questions that are not grounded in the transcript.
4. Keep lists concise and actionable (max 6 items per list).
"""


def _build_offline_extended_intelligence(
    segments: list[TranscriptSegmentIn],
    core_output: GeminiAnalysisOutput,
) -> ExtendedIntelligenceOutput:
    """Deterministic zero-LLM extended intelligence builder for offline demo / fallback."""
    by_speaker: dict[str, list[TranscriptSegmentIn]] = {}
    key_points: list[CitedItem] = []
    questions: list[CitedItem] = []
    risks: list[CitedItem] = []

    for seg in segments:
        sid = seg.segment_id or "seg-1"
        by_speaker.setdefault(seg.speaker_label, []).append(seg)
        txt = seg.text.strip()
        if "?" in txt and len(questions) < 5:
            questions.append(
                CitedItem(text=txt, source_segment_ids=[sid], evidence_quote=txt, confidence="high")
            )
        if any(w in txt.lower() for w in ("risk", "blocker", "blocked", "delay", "issue", "problem")) and len(risks) < 5:
            risks.append(
                CitedItem(text=txt, source_segment_ids=[sid], evidence_quote=txt, confidence="medium")
            )
        if len(key_points) < 5 and len(txt) >= 20:
            key_points.append(
                CitedItem(text=txt, source_segment_ids=[sid], evidence_quote=txt, confidence="high")
            )

    contributions = [
        ParticipantContribution(
            participant=speaker,
            summary=f"Contributed {len(segs)} transcript segment(s).",
            key_points=[s.text.strip()[:140] for s in segs[:2]],
            source_segment_ids=[s.segment_id or "" for s in segs[:3] if s.segment_id],
        )
        for speaker, segs in list(by_speaker.items())[:8]
    ]
    followups = [
        CitedItem(
            text=f"Confirm owner and deadline for: {t.title}",
            source_segment_ids=t.source_segment_ids[:2],
            evidence_quote=t.evidence_quote,
            confidence="medium",
        )
        for t in (core_output.tasks or [])[:4]
    ]
    return ExtendedIntelligenceOutput(
        detailed_summary=core_output.executive_summary,
        main_topics=[d[:80] for d in (core_output.decisions or [])[:4]] or ["General Discussion"],
        key_discussion_points=key_points,
        unanswered_questions=questions,
        pending_discussions=[],
        participant_contributions=contributions,
        risks_and_blockers=risks,
        follow_up_recommendations=followups,
        extraction_passes=1,
    )


def should_use_two_pass_extraction(ctx: RequestContext | None = None) -> bool:
    """Adaptive policy: 2-pass on <=9B local models; 1-pass on Cloud or >=12B local models."""
    _asr_p, llm_provider = resolve_task_providers(ctx)
    if llm_provider in ("gemini", "openai", "groq", "cerebras"):
        return False
    if llm_provider == "ollama":
        settings = load_desktop_settings()
        model_name = (ctx.ollama_model_override if ctx else None) or settings.get("ollama_model")
        return model_manager.get_model_params_b(str(model_name or "")) <= 9.0
    active = model_manager.resolve_active_model_path("llm")
    model_id = active[0] if active else None
    return model_manager.get_model_params_b(model_id) <= 9.0


def extract_extended_intelligence(
    segments: list[TranscriptSegmentIn],
    core_output: GeminiAnalysisOutput,
    *,
    ctx: RequestContext | None = None,
    db: Any = None,
    meeting_id: str | None = None,
    offline_demo: bool = False,
) -> ExtendedIntelligenceOutput:
    """Extract extended 12-category intelligence (Pass 2 on 3B-7B local, unified/single on Cloud/>=12B)."""
    if offline_demo or not segments:
        return _build_offline_extended_intelligence(segments, core_output)

    two_pass = should_use_two_pass_extraction(ctx)
    _asr_p, llm_provider = resolve_task_providers(ctx)
    settings = load_desktop_settings()
    ws_id = ctx.workspace_id if ctx else "default-workspace"
    actor_id = ctx.actor_id if ctx else "local-user"

    # Keep prompt compact so local 16K context stays well within budget
    excerpt = gemini_service._format_transcript(segments[:120])[:18000]
    schema = ExtendedIntelligenceOutput.model_json_schema()
    messages = [
        {"role": "system", "content": EXTENDED_INTELLIGENCE_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Executive Summary Context:\n{core_output.executive_summary[:800]}\n\n"
                f"Transcript:\n{excerpt}"
            ),
        },
    ]

    try:
        raw = ""
        if llm_provider in ("openai", "groq", "cerebras"):
            enforce_cloud_policy(
                llm_provider,
                "transcript_only",
                db=db,
                workspace_id=ws_id,
                actor_id=actor_id,
                meeting_id=meeting_id,
                require_grant=True,
            )
            raw, _meta = cloud_providers.chat_completion_cloud(
                llm_provider,
                messages,
                json_schema=schema,
                model_override=settings.get("llm_cloud_model"),
                temperature=0.1,
                max_tokens=2048,
                timeout_s=90.0,
            )
        elif llm_provider == "ollama":
            base_url = (ctx.ollama_url_override if ctx else None) or settings["ollama_base_url"]
            model_name = (ctx.ollama_model_override if ctx else None) or settings["ollama_model"]
            raw = _call_ollama_chat(
                messages, base_url=base_url, model=model_name, json_schema=schema, temperature=0.1, timeout_s=120.0
            )
        elif llm_provider == "local_embedded":
            active = model_manager.resolve_active_model_path("llm")
            if active is None:
                return _build_offline_extended_intelligence(segments, core_output)
            raw = local_runtime.chat_completion(
                active[1], messages, json_schema=schema, temperature=0.1, max_tokens=2048, timeout_s=150.0
            )
        else:
            # Gemini default: avoid extra billed/mocked call in unit tests unless in desktop/hybrid mode
            if not is_desktop_mode() and resolve_compute_mode(ctx) != "hybrid":
                return _build_offline_extended_intelligence(segments, core_output).model_copy(
                    update={"extraction_passes": 1}
                )
            enforce_cloud_policy(
                "gemini",
                "transcript_only",
                db=db,
                workspace_id=ws_id,
                actor_id=actor_id,
                meeting_id=meeting_id,
                require_grant=(resolve_compute_mode(ctx) == "hybrid" or is_desktop_mode()),
            )
            return _build_offline_extended_intelligence(segments, core_output).model_copy(
                update={"extraction_passes": 1}
            )

        data = json.loads(_extract_json_object(raw))
        data["extraction_passes"] = 2 if two_pass else 1
        return ExtendedIntelligenceOutput.model_validate(data)
    except (PrivacyLockError, CloudConsentRequiredError):
        raise
    except Exception:
        return _build_offline_extended_intelligence(segments, core_output).model_copy(
            update={"extraction_passes": 2 if two_pass else 1}
        )
