"""Stage 4 tests: whisper-server binary detection, fast chunk inference, fallback, and unload."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from app.services import local_runtime as lr_mod


def test_get_binaries_detects_whisper_server(tmp_path, monkeypatch):
    (tmp_path / "whisper").mkdir(parents=True)
    (tmp_path / "whisper" / "whisper-cli.exe").write_bytes(b"cli")
    (tmp_path / "whisper" / "whisper-server.exe").write_bytes(b"srv")
    (tmp_path / "whisper" / "ggml-vulkan.dll").write_bytes(b"vk")
    (tmp_path / "llama").mkdir(parents=True)
    (tmp_path / "llama" / "llama-server.exe").write_bytes(b"llama")
    monkeypatch.setenv("MINIMOTE_BIN_DIR", str(tmp_path))

    mgr = lr_mod.LocalRuntimeManager()
    bins = mgr.get_binaries()
    assert bins["whisper_cli"] is not None
    assert bins["whisper_server"] is not None
    assert bins["llama_server"] is not None

    status = mgr.get_status()
    assert status["binaries"]["whisper_server"] is True
    assert status["whisper_gpu_capable"] is True
    assert status["whisper_server_loaded"] is False


def test_parse_whisper_server_response_verbose_and_plain():
    verbose = {
        "segments": [
            {"start": 0.0, "end": 2.5, "text": "Hello everyone."},
            {"start": 2.5, "end": 3.0, "text": "[BLANK_AUDIO]"},
            {"start": 3.0, "end": 5.2, "text": "Let's start the review."},
        ]
    }
    segs = lr_mod.LocalRuntimeManager._parse_whisper_server_response(verbose)
    assert len(segs) == 2
    assert segs[0].text == "Hello everyone."
    assert segs[1].start_sec == 3.0

    plain = {"text": "Single line output."}
    segs2 = lr_mod.LocalRuntimeManager._parse_whisper_server_response(plain)
    assert len(segs2) == 1
    assert segs2[0].text == "Single line output."


def test_transcribe_chunk_fast_falls_back_to_cli_when_server_missing(tmp_path, monkeypatch):
    (tmp_path / "whisper").mkdir(parents=True)
    (tmp_path / "whisper" / "whisper-cli.exe").write_bytes(b"cli")
    monkeypatch.setenv("MINIMOTE_BIN_DIR", str(tmp_path))

    mgr = lr_mod.LocalRuntimeManager()
    called = {"cli": False}

    def fake_cli(model_path, audio_path, language_hint=None):
        called["cli"] = True
        return []

    monkeypatch.setattr(mgr, "transcribe_audio_local", fake_cli)
    dummy_model = tmp_path / "m.bin"
    dummy_model.write_bytes(b"m")
    dummy_audio = tmp_path / "a.wav"
    dummy_audio.write_bytes(b"a")

    mgr.transcribe_chunk_fast(dummy_model, dummy_audio)
    assert called["cli"] is True


def test_unload_all_stops_both_llama_and_whisper_server():
    mgr = lr_mod.LocalRuntimeManager()
    mock_llama = MagicMock()
    mock_llama.poll.return_value = None
    mock_wsrv = MagicMock()
    mock_wsrv.poll.return_value = None

    mgr._llama_proc = mock_llama
    mgr._whisper_srv_proc = mock_wsrv

    res = mgr.unload_all()
    assert res["unloaded"] is True
    assert res["llama_loaded"] is False
    assert res["whisper_server_loaded"] is False
    mock_llama.terminate.assert_called_once()
    mock_wsrv.terminate.assert_called_once()
