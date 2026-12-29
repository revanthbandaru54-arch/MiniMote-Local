"""Stage 6 tests: adaptive 2-pass vs 1-pass extended 12-category grounded intelligence."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import save_desktop_settings
from app.database import dispose_engines, init_db
from app.main import app
from app.schemas import CitedItem, ExtendedIntelligenceOutput, TranscriptSegmentIn
from app.security import RequestContext
from app.services import ai_provider, grounding


def _setup_db(tmp_path, monkeypatch):
    monkeypatch.setenv("MINIMOTE_DESKTOP", "1")
    monkeypatch.setenv("MINIMOTE_DATA_DIR", str(tmp_path))
    db_url = f"sqlite:///{(tmp_path / 'intel.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    init_db(db_url)
    return db_url


def test_adaptive_pass_routing_local_vs_cloud(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch)
    save_desktop_settings({
        "compute_mode": "hybrid",
        "asr_provider": "local_embedded",
        "llm_provider": "openai",
    })
    assert ai_provider.should_use_two_pass_extraction(RequestContext(workspace_id="w", actor_id="u")) is False

    save_desktop_settings({
        "compute_mode": "local_embedded",
        "active_llm_model_id": "qwen2.5-7b-instruct-q4",
    })
    assert ai_provider.should_use_two_pass_extraction(RequestContext(workspace_id="w", actor_id="u")) is True

    save_desktop_settings({
        "compute_mode": "ollama",
        "ollama_model": "qwen2.5:14b",
    })
    assert ai_provider.should_use_two_pass_extraction(RequestContext(workspace_id="w", actor_id="u")) is False
    dispose_engines()


def test_verify_extended_intelligence_downgrades_fabricated_citations():
    segs = [
        TranscriptSegmentIn(segment_id="seg-1", speaker_label="Alice", text="There is a risk of delay in QA."),
        TranscriptSegmentIn(segment_id="seg-2", speaker_label="Bob", text="What about the staging database?"),
    ]
    raw = ExtendedIntelligenceOutput(
        risks_and_blockers=[
            CitedItem(text="QA delay risk", source_segment_ids=["seg-1"], evidence_quote="risk of delay in QA", confidence="medium"),
            CitedItem(text="Invented risk", source_segment_ids=["seg-999"], evidence_quote="hallucinated", confidence="high"),
        ],
        unanswered_questions=[
            CitedItem(text="Staging DB status?", source_segment_ids=["seg-2"], evidence_quote="staging database", confidence="medium"),
        ],
    )
    verified = grounding.verify_extended_intelligence(raw, segs)
    assert verified.risks_and_blockers[0].confidence == "high"
    assert verified.risks_and_blockers[0].source_segment_ids == ["seg-1"]
    assert verified.risks_and_blockers[1].confidence == "low"
    assert verified.risks_and_blockers[1].source_segment_ids == []
    assert verified.unanswered_questions[0].confidence == "high"


def test_extended_intelligence_persisted_and_synced(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch)
    client = TestClient(app)

    cr = client.post("/api/v1/meetings", json={"title": "Q4 Review", "consent_confirmed": True})
    assert cr.status_code == 200
    mid = cr.json()["id"]

    tr = client.post(
        f"/api/v1/meetings/{mid}/transcript",
        json={
            "segments": [
                {"segment_id": "seg-1", "speaker_label": "Alice", "text": "There is a blocker on API deployment today."},
                {"segment_id": "seg-2", "speaker_label": "Bob", "text": "Can we move the launch to Friday?"},
                {"segment_id": "seg-3", "speaker_label": "Alice", "text": "Yes, Bob please send the updated schedule by Thursday."},
            ]
        },
    )
    assert tr.status_code == 200

    sr = client.post(f"/api/v1/meetings/{mid}/summarize", json={"offline_demo": True})
    assert sr.status_code == 200
    summary = sr.json()["summary"]
    assert summary["intelligence"] is not None
    assert len(summary["intelligence"]["participant_contributions"]) == 2
    assert len(summary["intelligence"]["risks_and_blockers"]) >= 1
    assert len(summary["intelligence"]["unanswered_questions"]) >= 1

    # Verify round-trip via GET /api/meetings/sync
    sync_r = client.get("/api/meetings/sync")
    assert sync_r.status_code == 200
    mtg = next(m for m in sync_r.json()["meetings"] if m["id"] == mid)
    assert "detailedSummary" in mtg
    assert "participantContributions" in mtg
    assert "pendingDiscussions" in mtg
    assert "followUpRecommendations" in mtg
    assert len(mtg["participantContributions"]) == 2
    assert len(mtg["unresolvedQuestions"]) >= 1
    dispose_engines()
