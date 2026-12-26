import secrets

from fastapi import Header, HTTPException
from pydantic import BaseModel

from app.config import get_settings


class RequestContext(BaseModel):
    workspace_id: str
    actor_id: str
    gemini_api_key_override: str | None = None
    gemini_model_override: str | None = None
    compute_mode_override: str | None = None
    ollama_url_override: str | None = None
    ollama_model_override: str | None = None


def _extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip() or None
    return None


def get_request_context(
    x_workspace_id: str = Header(default="default-workspace"),
    x_user_id: str = Header(default="anonymous-user"),
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    x_gemini_api_key: str | None = Header(default=None),
    x_gemini_model: str | None = Header(default=None),
    x_compute_mode: str | None = Header(default=None),
    x_ollama_url: str | None = Header(default=None),
    x_ollama_model: str | None = Header(default=None),
) -> RequestContext:
    """Enforce optional API_KEY and resolve tenant/actor scoping headers."""
    settings = get_settings()
    if settings.api_key:
        provided = (x_api_key or "").strip() or (_extract_bearer_token(authorization) or "")
        if not provided or not secrets.compare_digest(provided, settings.api_key):
            raise HTTPException(
                status_code=401,
                detail="Invalid or missing API key.",
            )

    workspace_id = x_workspace_id.strip() or "default-workspace"
    actor_id = x_user_id.strip() or "anonymous-user"
    key_override = (x_gemini_api_key or "").strip() or None
    model_override = (x_gemini_model or "").strip() or None
    mode_override = (x_compute_mode or "").strip().lower() or None
    ollama_url_override = (x_ollama_url or "").strip().rstrip("/") or None
    ollama_model_override = (x_ollama_model or "").strip() or None
    return RequestContext(
        workspace_id=workspace_id,
        actor_id=actor_id,
        gemini_api_key_override=key_override,
        gemini_model_override=model_override,
        compute_mode_override=mode_override,
        ollama_url_override=ollama_url_override,
        ollama_model_override=ollama_model_override,
    )
