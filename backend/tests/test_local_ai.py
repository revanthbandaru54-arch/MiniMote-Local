"""Tests for on-device local AI config, hardware tiering, model manager, runtime, and sync."""

from __future__ import annotations

import io
import json
from pathlib import Path
import time
import wave

import pytest

from app import config
from app.schemas import GeminiAnalysisOutput, TranscriptSegmentIn
from app.security import RequestContext
from app.services import ai_provider, hardware_service
from app.services.local_runtime import LocalRuntimeManager
from app.services.model_manager import ModelManager


def _make_wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 1600)
    return buf.getvalue()


def test_hardware_tier_recommendation() -> None:
    assert hardware_service.recommend_tier(0, 8192) == "lite"
    assert hardware_service.recommend_tier(4096, 16384) == "lite"
    assert hardware_service.recommend_tier(8151, 16384) == "balanced"
    assert hardware_service.recommend_tier(12288, 32768) == "high"
    assert hardware_service.recommend_tier(12288, 16384) == "balanced"


def test_parse_llama_devices_output() -> None:
    sample = """
Available devices:
  Vulkan0: NVIDIA GeForce RTX 5060 Laptop GPU (8151 MiB, 7700 MiB free)
  Vulkan1: AMD Radeon(TM) Graphics (512 MiB, 512 MiB free)
"""
    gpus = hardware_service.parse_llama_devices_output(sample)
    assert len(gpus) == 2
    assert gpus[0]["vendor"] == "nvidia"
    assert gpus[0]["vram_total_mb"] == 8151
    assert gpus[0]["backend"] == "vulkan"
    assert gpus[1]["vendor"] == "amd"


def test_desktop_config_and_settings_persistence(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MINIMOTE_DESKTOP", "1")
    monkeypatch.setenv("MINIMOTE_DATA_DIR", str(tmp_path / "app_data"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("LOG_DIR", raising=False)

    assert config.is_desktop_mode() is True
    assert config.get_app_data_dir() == tmp_path / "app_data"
    assert "app_data" in config.get_settings().database_url

    saved = config.save_desktop_settings(
        {"compute_mode": "ollama", "idle_unload_seconds": 120, "gpu_backend": "cpu"}
    )
    assert saved["compute_mode"] == "ollama"
    assert saved["idle_unload_seconds"] == 120
    assert saved["gpu_backend"] == "cpu"

    loaded = config.load_desktop_settings()
    assert loaded["compute_mode"] == "ollama"
    assert loaded["idle_unload_seconds"] == 120
    assert loaded["gpu_backend"] == "cpu"


def test_model_manager_import_activate_delete(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MINIMOTE_DESKTOP", "1")
    monkeypatch.setenv("MINIMOTE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MINIMOTE_MODELS_DIR", str(tmp_path / "models"))

    fake_gguf = tmp_path / "my-custom.gguf"
    fake_gguf.write_bytes(b"GGUF" + b"\x00" * 100)

    mm = ModelManager()
    imported = mm.import_local_model(str(fake_gguf), "llm", copy=True)
    assert imported["kind"] == "llm"
    assert Path(imported["file_path"]).is_file()

    resolved = mm.resolve_active_model_path("llm")
    assert resolved is not None
    assert resolved[0] == imported["model_id"]

    # Reject wrong extension
    with pytest.raises(ValueError):
        mm.import_local_model(str(fake_gguf), "whisper", copy=True)

    models = mm.list_models()
    custom = [m for m in models if m["id"] == imported["model_id"]]
    assert len(custom) == 1 and custom[0]["installed"] is True and custom[0]["active"] is True

    deleted = mm.delete_model(imported["model_id"])
    assert deleted["deleted"] is True
    assert mm.resolve_active_model_path("llm") is None


def test_ai_provider_local_embedded_json_fence_recovery(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MINIMOTE_DESKTOP", "1")
    monkeypatch.setenv("MINIMOTE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MINIMOTE_MODELS_DIR", str(tmp_path / "models"))
    config.save_desktop_settings({"compute_mode": "local_embedded"})

    fake_llm = tmp_path / "models" / "llm" / "fake.gguf"
    fake_llm.parent.mkdir(parents=True, exist_ok=True)
    fake_llm.write_bytes(b"GGUF" * 10)

    monkeypatch.setattr(
        ai_provider.model_manager,
        "resolve_active_model_path",
        lambda kind: ("test-llm", fake_llm) if kind == "llm" else None,
    )

    fenced = """Sure, here is the JSON:
```json
{
  "executive_summary": "Team reviewed release milestone.",
  "decisions": ["Ship v1.0 on Friday."],
  "tasks_required": true,
  "no_tasks_reason": null,
  "tasks": [
    {
      "title": "Finalize installer",
      "owner": "Revanth",
      "deadline": "Friday",
      "deadline_confidence": "explicit",
      "source_segment_ids": ["seg-1"],
      "evidence_quote": "I will finalize installer by Friday."
    }
  ]
}
```"""
    monkeypatch.setattr(
        ai_provider.local_runtime,
        "chat_completion",
        lambda *args, **kwargs: fenced,
    )

    segs = [
        TranscriptSegmentIn(
            segment_id="seg-1",
            speaker_label="Revanth",
            text="I will finalize installer by Friday.",
        )
    ]
    out, meta = ai_provider.analyze_transcript(segs)
    assert isinstance(out, GeminiAnalysisOutput)
    assert out.tasks_required is True
    assert out.tasks[0].owner == "Revanth"
    assert meta["model_name"] == "local:test-llm"


def test_ai_provider_ollama_routing(monkeypatch) -> None:
    monkeypatch.setattr(
        ai_provider,
        "_call_ollama_chat",
        lambda *args, **kwargs: json.dumps(
            {
                "executive_summary": "Ollama summary.",
                "decisions": [],
                "tasks_required": False,
                "no_tasks_reason": "Purely informational.",
                "tasks": [],
            }
        ),
    )
    ctx = RequestContext(
        workspace_id="ws-1",
        actor_id="user-1",
        compute_mode_override="ollama",
        ollama_model_override="qwen2.5:7b",
    )
    segs = [TranscriptSegmentIn(segment_id="seg-1", speaker_label="A", text="Status update only.")]
    out, meta = ai_provider.analyze_transcript(segs, ctx=ctx)
    assert out.tasks_required is False
    assert meta["model_name"] == "ollama:qwen2.5:7b"


def test_local_runtime_unload_and_status() -> None:
    rt = LocalRuntimeManager()

    class DummyProc:
        def __init__(self) -> None:
            self.terminated = False

        def poll(self):
            return 0 if self.terminated else None

        def terminate(self) -> None:
            self.terminated = True

        def wait(self, timeout=None) -> int:
            return 0

    dummy = DummyProc()
    rt._llama_proc = dummy  # type: ignore[assignment]
    rt._llama_model_path = "C:/models/test.gguf"
    rt._llama_device = "vulkan"
    rt._llama_last_used = time.monotonic()

    st = rt.get_status()
    assert st["llama_loaded"] is True
    assert st["llama_device"] == "vulkan"

    res = rt.unload_all()
    assert res["unloaded"] is True
    assert dummy.terminated is True
    assert rt.get_status()["llama_loaded"] is False


def test_local_api_status_and_meetings_sync(client, monkeypatch) -> None:
    res = client.get("/api/local/status")
    assert res.status_code == 200
    body = res.json()
    assert "hardware" in body
    assert "recommendedTier" in body
    assert "settings" in body
    assert "runtime" in body

    # Create a meeting and confirm /api/meetings/sync returns frontend-compatible MeetingRecord
    create = client.post(
        "/api/v1/meetings",
        json={"title": "Sync Test Meeting", "consent_confirmed": True},
    )
    assert create.status_code in (200, 201)
    mtg_id = create.json()["id"]

    ing = client.post(
        f"/api/v1/meetings/{mtg_id}/transcript",
        json={
            "segments": [
                {"segment_id": "seg-1", "speaker_label": "You", "text": "Hello team."},
                {"segment_id": "seg-2", "speaker_label": "Remote", "text": "Hi Revanth."},
            ]
        },
    )
    assert ing.status_code == 200

    sync = client.get("/api/meetings/sync")
    assert sync.status_code == 200
    meetings = sync.json()["meetings"]
    match = [m for m in meetings if m["id"] == mtg_id]
    assert len(match) == 1
    assert match[0]["title"] == "Sync Test Meeting"
    assert len(match[0]["transcript"]) == 2
    assert match[0]["transcript"][0]["speaker"] == "You"
    assert match[0]["transcript"][1]["speaker"] == "Remote"


def test_live_stream_chunk_applies_speaker_hint(client, monkeypatch) -> None:
    from app.services import gemini_service

    def fake_asr(audio_path, mime_type, **_kwargs):
        return [
            TranscriptSegmentIn(
                segment_id="seg-1", speaker_label="Speaker 1", text="Testing loopback audio."
            )
        ]

    monkeypatch.setattr(gemini_service, "transcribe_and_diarize_audio", fake_asr)

    create = client.post(
        "/api/v1/meetings",
        json={"title": "WASAPI Dual Channel", "consent_confirmed": True},
    )
    mtg_id = create.json()["id"]

    res = client.post(
        f"/api/v1/meetings/{mtg_id}/stream/chunk",
        files={"file": ("chunk_0.wav", _make_wav_bytes(), "audio/wav")},
        data={"chunk_index": "0", "offset_sec": "0.0", "speaker_label": "Remote"},
    )
    assert res.status_code == 200
    segs = res.json()["new_segments"]
    assert len(segs) == 1
    assert segs[0]["speaker_label"] == "Remote"


def test_512mb_media_caps_and_streaming_upload(client, monkeypatch) -> None:
    from app.routes import meetmind_compat
    from app.services import gemini_service, meeting_service

    expected_512_mb = 512 * 1024 * 1024
    assert meeting_service.MAX_AUDIO_BYTES == expected_512_mb
    assert meetmind_compat.MAX_MEDIA_BYTES == expected_512_mb
    assert meetmind_compat.MAX_BASE64_MEDIA_BYTES == expected_512_mb

    def fake_asr(audio_path, mime_type, **_kwargs):
        return [
            TranscriptSegmentIn(
                segment_id="seg-1", speaker_label="Speaker 1", text="Uploaded via streaming form."
            )
        ]

    monkeypatch.setattr(gemini_service, "transcribe_and_diarize_audio", fake_asr)

    # Missing consent -> 400
    no_consent = client.post(
        "/api/transcribe/upload",
        files={"file": ("meeting.wav", _make_wav_bytes(), "audio/wav")},
        data={"language": "en-te", "consentConfirmed": "false"},
    )
    assert no_consent.status_code == 400
    assert no_consent.json()["audioDeleted"] is True

    # Valid streaming upload -> 200
    ok = client.post(
        "/api/transcribe/upload",
        files={"file": ("meeting.wav", _make_wav_bytes(), "audio/wav")},
        data={"language": "en-te", "consentConfirmed": "true", "autoDelete": "true"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["audioDeleted"] is True
    assert "Uploaded via streaming form." in body["transcript"]

    # Enforce overflow cap -> 413
    monkeypatch.setattr(meetmind_compat, "MAX_MEDIA_BYTES", 1024)
    too_big = client.post(
        "/api/transcribe/upload",
        files={"file": ("large.wav", b"0" * 2048, "audio/wav")},
        data={"language": "en", "consentConfirmed": "true"},
    )
    assert too_big.status_code == 413
    assert "512 MB" in too_big.json()["error"]
    assert too_big.json()["audioDeleted"] is True


def test_vulkan_env_pins_discrete_gpu_index() -> None:
    from app.services.local_runtime import _vulkan_env

    env_gpu = _vulkan_env(True, preferred_device_id="Vulkan1")
    assert env_gpu.get("GGML_VK_VISIBLE_DEVICES") == "1"

    env_cpu = _vulkan_env(False, preferred_device_id="Vulkan1")
    assert env_cpu.get("GGML_VK_VISIBLE_DEVICES") != "1" or "GGML_VK_VISIBLE_DEVICES" not in env_cpu


def test_ai_provider_chunked_long_transcript(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MINIMOTE_DESKTOP", "1")
    monkeypatch.setenv("MINIMOTE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MINIMOTE_MODELS_DIR", str(tmp_path / "models"))
    config.save_desktop_settings({"compute_mode": "local_embedded"})

    fake_llm = tmp_path / "models" / "llm" / "fake.gguf"
    fake_llm.parent.mkdir(parents=True, exist_ok=True)
    fake_llm.write_bytes(b"GGUF" * 10)
    monkeypatch.setattr(
        ai_provider.model_manager,
        "resolve_active_model_path",
        lambda kind: ("test-llm", fake_llm) if kind == "llm" else None,
    )

    calls: list[dict] = []

    def fake_chat(_model_path, messages, **kwargs):
        calls.append({"messages": messages, "schema": kwargs.get("json_schema")})
        if kwargs.get("json_schema") is None:
            return "Consolidated 5-line executive summary."
        idx = len(calls)
        return json.dumps(
            {
                "executive_summary": f"Part {idx} summary.",
                "decisions": ["Ship v1.0 Friday.", f"Unique decision {idx}."],
                "tasks_required": True,
                "no_tasks_reason": None,
                "tasks": [
                    {
                        "title": f"Task {idx}",
                        "owner": "Revanth",
                        "deadline": "Friday",
                        "deadline_confidence": "explicit",
                        "source_segment_ids": [f"seg-{idx}"],
                        "evidence_quote": "evidence",
                    }
                ],
            }
        )

    monkeypatch.setattr(ai_provider.local_runtime, "chat_completion", fake_chat)

    # 400 segments * ~110 chars = ~44,000 chars (> 28,000 threshold -> chunked!)
    long_segs = [
        TranscriptSegmentIn(
            segment_id=f"seg-{i}",
            speaker_label="Speaker 1" if i % 2 else "Speaker 2",
            text="Let us review the deployment checklist and finalize the API schema milestones cleanly. " + str(i),
        )
        for i in range(1, 401)
    ]
    out, meta = ai_provider.analyze_transcript(long_segs)
    # Expect >=2 chunk JSON calls + 1 consolidation summary call
    assert len(calls) >= 3
    assert out.executive_summary == "Consolidated 5-line executive summary."
    assert out.tasks_required is True
    assert len(out.tasks) >= 2
    # Deduplicated decision appears once
    assert out.decisions.count("Ship v1.0 Friday.") == 1
    assert meta["model_name"] == "local:test-llm"
