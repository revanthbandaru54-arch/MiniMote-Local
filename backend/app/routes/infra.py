"""Infrastructure API: hardware assessment, recommendation engine, hybrid routing, vault, consent."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import load_desktop_settings, save_desktop_settings
from app.database import get_db
from app.logging_config import log_audit_event
from app.models import CloudConsentGrant, PrivacyAuditEvent
from app.security import RequestContext, get_request_context
from app.services import (
    cloud_providers,
    hardware_service,
    recommendation_engine,
    resource_monitor,
)
from app.services.local_runtime import local_runtime
from app.services.model_manager import model_manager
from app.services.secret_vault import secret_vault

router = APIRouter(prefix="/api/infra", tags=["infrastructure"])


class ProfileApplyRequest(BaseModel):
    compute_profile: Literal["economy", "balanced", "performance", "privacy_first"] | None = None
    apply_recommended: bool = False
    compute_mode: Literal["local_embedded", "ollama", "gemini", "hybrid", "auto"] | None = None
    asr_provider: Literal["local_embedded", "gemini", "openai", "groq"] | None = None
    llm_provider: Literal["local_embedded", "ollama", "gemini", "openai", "groq", "cerebras"] | None = None
    asr_cloud_model: str | None = None
    llm_cloud_model: str | None = None
    privacy_lock_local_only: bool | None = None


class ConsentGrantRequest(BaseModel):
    provider_id: Literal["gemini", "openai", "groq", "cerebras"]
    data_scope: Literal["transcript_only", "audio_and_transcript"] = "transcript_only"
    meeting_id: str | None = None
    acknowledged_training_policy: bool = False


class ProviderKeyRequest(BaseModel):
    api_key: str = Field(..., min_length=1)


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


@router.get("/hardware")
def get_hardware_assessment(refresh: bool = Query(default=False)) -> dict[str, Any]:
    hw = hardware_service.detect_hardware(force_refresh=refresh)
    tier = recommendation_engine.classify_hardware_tier(hw)
    models = model_manager.list_models()
    model_fits = {
        m["id"]: recommendation_engine.evaluate_model_fit(hw, m)
        for m in models
    }
    return {
        "hardware": hw,
        "tier": tier,
        "model_fits": model_fits,
        "settings": load_desktop_settings(),
        "vault": secret_vault.vault_info(),
    }


@router.get("/recommend")
def get_recommendation(
    profile: str = Query(default="balanced"),
) -> dict[str, Any]:
    hw = hardware_service.detect_hardware()
    models = model_manager.list_models()
    return recommendation_engine.recommend_configuration(hw, profile=profile, installed_models=models)


@router.post("/profile")
def apply_profile(
    payload: ProfileApplyRequest,
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    if payload.compute_profile:
        patch["compute_profile"] = payload.compute_profile
        if payload.apply_recommended:
            hw = hardware_service.detect_hardware()
            rec = recommendation_engine.recommend_configuration(hw, profile=payload.compute_profile)
            patch["compute_mode"] = rec["recommended_mode"]
            patch["asr_provider"] = rec["asr_provider"]
            patch["llm_provider"] = rec["llm_provider"]
            if payload.compute_profile == "privacy_first":
                patch["privacy_lock_local_only"] = True

    if payload.compute_mode is not None:
        patch["compute_mode"] = payload.compute_mode
    if payload.asr_provider is not None:
        patch["asr_provider"] = payload.asr_provider
    if payload.llm_provider is not None:
        patch["llm_provider"] = payload.llm_provider
    if payload.asr_cloud_model is not None:
        patch["asr_cloud_model"] = payload.asr_cloud_model or None
    if payload.llm_cloud_model is not None:
        patch["llm_cloud_model"] = payload.llm_cloud_model or None
    if payload.privacy_lock_local_only is not None:
        patch["privacy_lock_local_only"] = payload.privacy_lock_local_only
        if payload.privacy_lock_local_only:
            patch["compute_mode"] = "local_embedded"
            patch["asr_provider"] = "local_embedded"
            patch["llm_provider"] = "local_embedded"

    updated = save_desktop_settings(patch)
    log_audit_event(
        "infra_profile_updated",
        workspace_id=ctx.workspace_id,
        actor_id=ctx.actor_id,
        metadata={
            "compute_mode": updated["compute_mode"],
            "compute_profile": updated["compute_profile"],
            "asr_provider": updated["asr_provider"],
            "llm_provider": updated["llm_provider"],
            "privacy_lock_local_only": updated["privacy_lock_local_only"],
        },
    )
    return {"settings": updated}


@router.get("/resources")
def get_live_resources() -> dict[str, Any]:
    return {
        "resources": resource_monitor.get_snapshot(),
        "runtime": local_runtime.get_status(),
    }


@router.get("/consent")
def list_consent_grants(
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    rows = (
        db.execute(
            select(CloudConsentGrant)
            .where(
                CloudConsentGrant.workspace_id == ctx.workspace_id,
                CloudConsentGrant.revoked_at.is_(None),
            )
            .order_by(CloudConsentGrant.created_at.desc())
        )
        .scalars()
        .all()
    )
    return {
        "grants": [
            {
                "id": g.id,
                "provider_id": g.provider_id,
                "data_scope": g.data_scope,
                "meeting_id": g.meeting_id,
                "granted_by": g.granted_by,
                "acknowledged_training_policy": g.acknowledged_training_policy,
                "created_at": g.created_at.isoformat() if g.created_at else None,
            }
            for g in rows
        ],
        "policies": {
            pid: {
                "name": meta["name"],
                "free_tier_available": meta["free_tier_available"],
                "training_warning": meta["training_warning"],
            }
            for pid, meta in cloud_providers.PROVIDER_CATALOG.items()
        },
    }


@router.post("/consent")
def grant_cloud_consent(
    payload: ConsentGrantRequest,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    grant = CloudConsentGrant(
        id=_new_id("cg"),
        workspace_id=ctx.workspace_id,
        provider_id=payload.provider_id,
        data_scope=payload.data_scope,
        meeting_id=payload.meeting_id,
        granted_by=ctx.actor_id,
        acknowledged_training_policy=payload.acknowledged_training_policy,
    )
    db.add(grant)
    db.add(
        PrivacyAuditEvent(
            id=_new_id("prv"),
            meeting_id=payload.meeting_id or "workspace-standing",
            workspace_id=ctx.workspace_id,
            event_type="cloud_consent_granted",
            actor_id=ctx.actor_id,
            metadata_json=f'{{"provider_id":"{payload.provider_id}","data_scope":"{payload.data_scope}"}}',
        )
    )
    db.commit()
    db.refresh(grant)
    return {
        "id": grant.id,
        "provider_id": grant.provider_id,
        "data_scope": grant.data_scope,
        "meeting_id": grant.meeting_id,
        "granted_by": grant.granted_by,
        "acknowledged_training_policy": grant.acknowledged_training_policy,
        "created_at": grant.created_at.isoformat() if grant.created_at else None,
    }


@router.delete("/consent/{grant_id}")
def revoke_cloud_consent(
    grant_id: str,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    grant = db.execute(
        select(CloudConsentGrant).where(
            CloudConsentGrant.id == grant_id,
            CloudConsentGrant.workspace_id == ctx.workspace_id,
        )
    ).scalar_one_or_none()
    if grant is None:
        raise HTTPException(status_code=404, detail="Consent grant not found.")
    grant.revoked_at = datetime.now(timezone.utc)
    db.commit()
    log_audit_event(
        "cloud_consent_revoked",
        workspace_id=ctx.workspace_id,
        actor_id=ctx.actor_id,
        metadata={"grant_id": grant.id, "provider_id": grant.provider_id},
    )
    return {"id": grant.id, "revoked": True}


@router.get("/providers")
def list_providers(
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    grants = (
        db.execute(
            select(CloudConsentGrant).where(
                CloudConsentGrant.workspace_id == ctx.workspace_id,
                CloudConsentGrant.revoked_at.is_(None),
                CloudConsentGrant.meeting_id.is_(None),
            )
        )
        .scalars()
        .all()
    )
    consented_map: dict[str, list[str]] = {}
    for g in grants:
        consented_map.setdefault(g.provider_id, []).append(g.data_scope)

    providers = []
    for p in cloud_providers.list_providers_status():
        providers.append({**p, "standing_consent_scopes": consented_map.get(p["id"], [])})
    return {
        "providers": providers,
        "vault": secret_vault.vault_info(),
        "privacy_lock_local_only": bool(load_desktop_settings().get("privacy_lock_local_only")),
    }


@router.put("/providers/{provider}/key")
def save_provider_key(
    provider: str,
    payload: ProviderKeyRequest,
    ctx: RequestContext = Depends(get_request_context),
) -> dict[str, Any]:
    try:
        cloud_providers.set_provider_api_key(provider, payload.api_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    meta = cloud_providers.PROVIDER_CATALOG[provider]
    masked = secret_vault.get_masked(meta["vault_key"])
    log_audit_event(
        "cloud_provider_key_saved",
        workspace_id=ctx.workspace_id,
        actor_id=ctx.actor_id,
        metadata={"provider": provider, "dpapi_protected": secret_vault.is_dpapi_protected()},
    )
    return {"provider": provider, "stored": True, "masked_key": masked}


@router.delete("/providers/{provider}/key")
def remove_provider_key(provider: str) -> dict[str, Any]:
    try:
        deleted = cloud_providers.delete_provider_api_key(provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"provider": provider, "deleted": deleted}


@router.post("/providers/{provider}/test")
def test_provider(provider: str) -> dict[str, Any]:
    return cloud_providers.test_provider_connection(provider)


@router.get("/cost-estimate")
def get_cost_estimate(
    duration_min: int = Query(default=60, ge=1, le=600),
    llm_provider: str = Query(default="openai"),
    asr_provider: str = Query(default="groq"),
) -> dict[str, Any]:
    return {
        "selected": recommendation_engine.estimate_meeting_costs(
            duration_min, llm_provider=llm_provider, asr_provider=asr_provider
        ),
        "durations": {
            "30m": recommendation_engine.estimate_meeting_costs(
                30, llm_provider=llm_provider, asr_provider=asr_provider
            ),
            "60m": recommendation_engine.estimate_meeting_costs(
                60, llm_provider=llm_provider, asr_provider=asr_provider
            ),
            "120m": recommendation_engine.estimate_meeting_costs(
                120, llm_provider=llm_provider, asr_provider=asr_provider
            ),
        },
    }
