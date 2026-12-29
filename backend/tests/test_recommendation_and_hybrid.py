"""Stage 2 tests: hardware tiering, recommendation engine, privacy lock, consent gate, hybrid routing."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
import pytest

from app.config import save_desktop_settings
from app.database import dispose_engines, init_db
from app.main import app
from app.schemas import TranscriptSegmentIn
from app.security import RequestContext
from app.services import ai_provider, cloud_providers, recommendation_engine
from app.services.hardware_service import estimate_model_vram_mb
from app.services.model_manager import MODEL_CATALOG


def _setup_isolated_desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("MINIMOTE_DESKTOP", "1")
    monkeypatch.setenv("MINIMOTE_DATA_DIR", str(tmp_path))
    db_url = f"sqlite:///{(tmp_path / 'test_v2.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    init_db(db_url)
    return db_url


def test_hardware_tiers_and_vram_formula():
    vram_est = estimate_model_vram_mb(4466.0, layers=28, kv_heads=4, head_dim=128, ctx_len=8192, kv_bytes=1)
    assert vram_est > 4900 and vram_est < 6000

    assert recommendation_engine.classify_hardware_tier({"max_vram_mb": 0, "ram_total_mb": 8192, "has_gpu": False})["tier_number"] == 1
    assert recommendation_engine.classify_hardware_tier({"max_vram_mb": 0, "ram_total_mb": 16384, "has_gpu": False})["tier_number"] == 2
    assert recommendation_engine.classify_hardware_tier({"max_vram_mb": 4096, "ram_total_mb": 16384, "has_gpu": True, "gpu_vendor": "amd"})["tier_number"] == 3
    assert recommendation_engine.classify_hardware_tier({"max_vram_mb": 8151, "ram_total_mb": 15577, "has_gpu": True, "gpu_vendor": "nvidia"})["tier_number"] == 4
    assert recommendation_engine.classify_hardware_tier({"max_vram_mb": 12288, "ram_total_mb": 32768, "has_gpu": True, "gpu_vendor": "nvidia"})["tier_number"] == 5
    assert recommendation_engine.classify_hardware_tier({"max_vram_mb": 24576, "ram_total_mb": 65536, "has_gpu": True, "gpu_vendor": "nvidia"})["tier_number"] == 6


def test_recommendation_profiles_and_model_fit():
    rtx5060 = {"max_vram_mb": 7899, "ram_total_mb": 15577, "has_gpu": True, "gpu_vendor": "nvidia", "disk_free_gb": 50.0, "gpus": [{"name": "iGPU"}, {"name": "RTX 5060"}], "preferred_device_id": "Vulkan1"}
    bal = recommendation_engine.recommend_configuration(rtx5060, "balanced")
    assert bal["recommended_mode"] == "local_embedded"
    assert bal["recommended_llm_model_id"] == "qwen2.5-7b-instruct-q4"
    assert bal["cost_estimates"]["60m"]["total_usd"] == 0.0

    perf = recommendation_engine.recommend_configuration(rtx5060, "performance")
    assert perf["recommended_mode"] == "hybrid"
    assert perf["cost_estimates"]["60m"]["total_usd"] > 0.0

    priv = recommendation_engine.recommend_configuration(rtx5060, "privacy_first")
    assert priv["asr_provider"] == "local_embedded"
    assert priv["llm_provider"] == "local_embedded"

    qwen7b = next(m for m in MODEL_CATALOG if m["id"] == "qwen2.5-7b-instruct-q4")
    fit = recommendation_engine.evaluate_model_fit(rtx5060, qwen7b, ctx_len=8192)
    assert fit["fit_status"] == "OPTIMAL_GPU"


def test_privacy_lock_blocks_all_cloud_providers(tmp_path, monkeypatch):
    _setup_isolated_desktop(tmp_path, monkeypatch)
    save_desktop_settings({
        "compute_mode": "hybrid",
        "asr_provider": "groq",
        "llm_provider": "openai",
        "privacy_lock_local_only": True,
    })

    called = {"cloud": False}
    monkeypatch.setattr(
        cloud_providers,
        "chat_completion_cloud",
        lambda *a, **k: called.update(cloud=True) or ("{}", {}),
    )
    segs = [TranscriptSegmentIn(segment_id="s1", speaker_label="A", text="Let us ship Friday.")]
    with pytest.raises(ai_provider.PrivacyLockError):
        ai_provider.analyze_transcript(segs, ctx=RequestContext(workspace_id="ws-1", actor_id="u1"))
    assert called["cloud"] is False
    dispose_engines()


def test_infra_routes_vault_and_consent_gating(tmp_path, monkeypatch):
    _setup_isolated_desktop(tmp_path, monkeypatch)
    client = TestClient(app)

    # Save API key via DPAPI vault & verify masked only
    r = client.put("/api/infra/providers/openai/key", json={"api_key": "sk-proj-testkey9999"})
    assert r.status_code == 200
    assert r.json()["masked_key"] == "sk-p...9999"

    r = client.get("/api/infra/providers")
    assert r.status_code == 200
    openai_p = next(p for p in r.json()["providers"] if p["id"] == "openai")
    assert openai_p["configured"] is True
    assert "sk-proj-testkey9999" not in json.dumps(r.json())

    # Apply hybrid profile using openai LLM
    r = client.post("/api/infra/profile", json={
        "compute_mode": "hybrid",
        "asr_provider": "local_embedded",
        "llm_provider": "openai",
        "privacy_lock_local_only": False,
    })
    assert r.status_code == 200

    # Without consent grant -> blocked
    from app.database import _SESSIONMAKERS
    from app.config import get_settings
    db = _SESSIONMAKERS[get_settings().database_url]()
    segs = [TranscriptSegmentIn(segment_id="s1", speaker_label="A", text="Please send the report by Monday.")]
    ctx = RequestContext(workspace_id="default-workspace", actor_id="u1")

    with pytest.raises(ai_provider.CloudConsentRequiredError):
        ai_provider.analyze_transcript(segs, ctx=ctx, db=db)

    # Grant standing consent
    gr = client.post("/api/infra/consent", json={
        "provider_id": "openai",
        "data_scope": "transcript_only",
        "acknowledged_training_policy": True,
    })
    assert gr.status_code == 200
    grant_id = gr.json()["id"]

    # Mock OpenAI completion and verify it succeeds
    fake_payload = json.dumps({
        "executive_summary": "Send the report by Monday.",
        "decisions": [],
        "tasks_required": True,
        "no_tasks_reason": None,
        "tasks": [{
            "title": "Send the report",
            "owner": None,
            "deadline": "Monday",
            "deadline_confidence": "explicit",
            "source_segment_ids": ["s1"],
            "evidence_quote": "Please send the report by Monday.",
        }],
    })
    monkeypatch.setattr(
        cloud_providers,
        "chat_completion_cloud",
        lambda *a, **k: (fake_payload, {"model_name": "openai:gpt-4o-mini", "token_usage": {"total_tokens": 120}}),
    )
    out, meta = ai_provider.analyze_transcript(segs, ctx=ctx, db=db)
    assert out.executive_summary == "Send the report by Monday."
    assert meta["model_name"] == "openai:gpt-4o-mini"

    # Revoke consent -> blocked again
    rv = client.delete(f"/api/infra/consent/{grant_id}")
    assert rv.status_code == 200
    with pytest.raises(ai_provider.CloudConsentRequiredError):
        ai_provider.analyze_transcript(segs, ctx=ctx, db=db)

    # Delete key
    dk = client.delete("/api/infra/providers/openai/key")
    assert dk.status_code == 200 and dk.json()["deleted"] is True

    db.close()
    dispose_engines()
