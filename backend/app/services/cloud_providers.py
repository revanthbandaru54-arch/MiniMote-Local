"""Unified OpenAI-compatible cloud adapters (OpenAI, Groq, Cerebras) + Gemini vault metadata."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings, is_gemini_configured
from app.schemas import TranscriptSegmentIn
from app.services.secret_vault import secret_vault

PROVIDER_CATALOG: dict[str, dict[str, Any]] = {
    "gemini": {
        "id": "gemini",
        "name": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com",
        "vault_key": "provider_key_gemini",
        "env_var": "GEMINI_API_KEY",
        "supports_asr": True,
        "supports_llm": True,
        "default_llm_model": "gemini-3.5-flash",
        "default_asr_model": "gemini-3.5-flash",
        "available_llm_models": ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash"],
        "available_asr_models": ["gemini-3.5-flash", "gemini-2.5-flash"],
        "free_tier_available": True,
        "training_warning": (
            "On Google Gemini Free Tier, prompts and audio may be used by Google to improve products. "
            "Enable billing (Paid Tier) to opt out of data training."
        ),
    },
    "openai": {
        "id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "vault_key": "provider_key_openai",
        "env_var": "OPENAI_API_KEY",
        "supports_asr": True,
        "supports_llm": True,
        "default_llm_model": "gpt-4o-mini",
        "default_asr_model": "whisper-1",
        "available_llm_models": ["gpt-4o-mini", "gpt-4.1-mini"],
        "available_asr_models": ["whisper-1"],
        "free_tier_available": False,
        "training_warning": (
            "OpenAI API data is not used for model training by default. "
            "Audio and transcripts are transmitted over HTTPS to OpenAI servers."
        ),
    },
    "groq": {
        "id": "groq",
        "name": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "vault_key": "provider_key_groq",
        "env_var": "GROQ_API_KEY",
        "supports_asr": True,
        "supports_llm": True,
        "default_llm_model": "openai/gpt-oss-20b",
        "default_asr_model": "whisper-large-v3-turbo",
        "available_llm_models": ["openai/gpt-oss-20b", "openai/gpt-oss-120b"],
        "available_asr_models": ["whisper-large-v3-turbo", "whisper-large-v3"],
        "free_tier_available": True,
        "training_warning": (
            "Groq Free plan has org-level rate limits (~10-30 RPM, ~6K-8K TPM). "
            "Audio and transcripts are sent to Groq cloud endpoints."
        ),
    },
    "cerebras": {
        "id": "cerebras",
        "name": "Cerebras",
        "base_url": "https://api.cerebras.ai/v1",
        "vault_key": "provider_key_cerebras",
        "env_var": "CEREBRAS_API_KEY",
        "supports_asr": False,
        "supports_llm": True,
        "default_llm_model": "llama-3.3-70b",
        "default_asr_model": None,
        "available_llm_models": ["llama-3.3-70b", "qwen-3-32b"],
        "available_asr_models": [],
        "free_tier_available": True,
        "training_warning": (
            "Cerebras Free tier is rate-limited (~5-30 RPM, ~1M tokens/day). "
            "Transcript text is transmitted to Cerebras inference servers."
        ),
    },
}


def get_provider_api_key(provider_id: str, override: str | None = None) -> str | None:
    if override and override.strip():
        return override.strip()
    meta = PROVIDER_CATALOG.get(provider_id)
    if not meta:
        return None
    val = secret_vault.get_secret(meta["vault_key"])
    if val and val.strip():
        return val.strip()
    env_val = os.environ.get(meta["env_var"], "").strip()
    if env_val and (provider_id != "gemini" or is_gemini_configured(env_val)):
        return env_val
    if provider_id == "gemini":
        s = get_settings()
        if is_gemini_configured(s.gemini_api_key):
            return s.gemini_api_key
        if is_gemini_configured(s.gemini_spare_api_key):
            return s.gemini_spare_api_key
    return None


def set_provider_api_key(provider_id: str, api_key: str) -> None:
    if provider_id not in PROVIDER_CATALOG:
        raise ValueError(f"Unknown provider: {provider_id}")
    clean = (api_key or "").strip()
    if not clean:
        raise ValueError("API key must not be empty.")
    secret_vault.set_secret(PROVIDER_CATALOG[provider_id]["vault_key"], clean)


def delete_provider_api_key(provider_id: str) -> bool:
    if provider_id not in PROVIDER_CATALOG:
        raise ValueError(f"Unknown provider: {provider_id}")
    return secret_vault.delete_secret(PROVIDER_CATALOG[provider_id]["vault_key"])


def list_providers_status() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for pid, meta in PROVIDER_CATALOG.items():
        vault_val = secret_vault.get_secret(meta["vault_key"])
        effective = get_provider_api_key(pid)
        masked = (
            secret_vault.get_masked(meta["vault_key"])
            if vault_val
            else (f"{effective[:4]}...{effective[-4:]}" if (effective and len(effective) > 8) else ("configured" if effective else None))
        )
        out.append(
            {
                "id": pid,
                "name": meta["name"],
                "supports_asr": meta["supports_asr"],
                "supports_llm": meta["supports_llm"],
                "default_llm_model": meta["default_llm_model"],
                "default_asr_model": meta["default_asr_model"],
                "available_llm_models": meta["available_llm_models"],
                "available_asr_models": meta["available_asr_models"],
                "free_tier_available": meta["free_tier_available"],
                "training_warning": meta["training_warning"],
                "configured": bool(effective),
                "stored_in_vault": bool(vault_val),
                "masked_key": masked,
            }
        )
    return out


def chat_completion_cloud(
    provider_id: str,
    messages: list[dict[str, str]],
    *,
    json_schema: dict[str, Any] | None = None,
    model_override: str | None = None,
    api_key_override: str | None = None,
    temperature: float = 0.1,
    max_tokens: int = 2048,
    timeout_s: float = 120.0,
) -> tuple[str, dict[str, Any]]:
    if provider_id not in ("openai", "groq", "cerebras"):
        raise ValueError(f"Unsupported OpenAI-compatible provider: {provider_id}")
    meta = PROVIDER_CATALOG[provider_id]
    api_key = get_provider_api_key(provider_id, override=api_key_override)
    if not api_key:
        raise RuntimeError(
            f"No API key configured for {meta['name']}. Add one in Compute & Models -> Cloud Vault."
        )
    model = (model_override or "").strip() or meta["default_llm_model"]
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_schema is not None:
        payload["response_format"] = {"type": "json_object"}

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    url = f"{meta['base_url']}/chat/completions"
    with httpx.Client(timeout=timeout_s) as client:
        resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()

    choices = body.get("choices") or []
    content = str(((choices[0].get("message") or {}).get("content")) or "").strip() if choices else ""
    usage = body.get("usage")
    return content, {
        "model_name": f"{provider_id}:{model}",
        "token_usage": usage if isinstance(usage, dict) else None,
    }


def transcribe_audio_cloud(
    provider_id: str,
    audio_path: Path,
    *,
    language_hint: str | None = None,
    model_override: str | None = None,
    api_key_override: str | None = None,
    timeout_s: float = 300.0,
) -> list[TranscriptSegmentIn]:
    if provider_id not in ("openai", "groq"):
        raise ValueError(f"Provider '{provider_id}' does not support cloud audio transcription.")
    meta = PROVIDER_CATALOG[provider_id]
    api_key = get_provider_api_key(provider_id, override=api_key_override)
    if not api_key:
        raise RuntimeError(
            f"No API key configured for {meta['name']}. Add one in Compute & Models -> Cloud Vault."
        )
    model = (model_override or "").strip() or meta["default_asr_model"]
    data: dict[str, str] = {
        "model": model,
        "response_format": "verbose_json",
    }
    clean_lang = (language_hint or "").strip().lower()
    if clean_lang and len(clean_lang) == 2 and clean_lang.isalpha():
        data["language"] = clean_lang
    elif clean_lang.startswith("en"):
        data["language"] = "en"
    elif clean_lang.startswith("te"):
        data["language"] = "te"

    headers = {"Authorization": f"Bearer {api_key}"}
    url = f"{meta['base_url']}/audio/transcriptions"
    with audio_path.open("rb") as fh:
        files = {"file": (audio_path.name, fh, "application/octet-stream")}
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.post(url, headers=headers, data=data, files=files)
            resp.raise_for_status()
            body = resp.json()

    raw_segments = body.get("segments") or []
    segments: list[TranscriptSegmentIn] = []
    if raw_segments:
        for idx, item in enumerate(raw_segments, start=1):
            txt = str(item.get("text") or "").strip()
            if not txt:
                continue
            start_sec = round(float(item["start"]), 2) if item.get("start") is not None else None
            end_sec = round(float(item["end"]), 2) if item.get("end") is not None else None
            segments.append(
                TranscriptSegmentIn(
                    segment_id=f"seg-{idx}",
                    speaker_label="Speaker 1",
                    start_sec=start_sec,
                    end_sec=end_sec,
                    text=txt,
                )
            )
    else:
        txt = str(body.get("text") or "").strip()
        if txt:
            segments.append(
                TranscriptSegmentIn(
                    segment_id="seg-1",
                    speaker_label="Speaker 1",
                    text=txt,
                )
            )
    return segments


def test_provider_connection(provider_id: str) -> dict[str, Any]:
    if provider_id not in PROVIDER_CATALOG:
        return {"ok": False, "provider": provider_id, "error": f"Unknown provider: {provider_id}"}
    meta = PROVIDER_CATALOG[provider_id]
    api_key = get_provider_api_key(provider_id)
    if not api_key:
        return {"ok": False, "provider": provider_id, "error": "No API key configured."}
    try:
        with httpx.Client(timeout=8.0) as client:
            if provider_id == "gemini":
                url = f"{meta['base_url']}/v1beta/models?key={api_key}"
                resp = client.get(url)
            else:
                resp = client.get(
                    f"{meta['base_url']}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            resp.raise_for_status()
        return {"ok": True, "provider": provider_id, "error": None}
    except Exception as exc:
        return {
            "ok": False,
            "provider": provider_id,
            "error": f"Connection check failed ({type(exc).__name__}).",
        }
