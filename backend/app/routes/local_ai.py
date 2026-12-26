"""Local AI, hardware detection, model manager, and desktop capture API routes."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.config import (
    get_models_dir,
    is_desktop_mode,
    load_desktop_settings,
    save_desktop_settings,
)
from app.services import ai_provider, hardware_service
from app.services.local_runtime import local_runtime
from app.services.model_manager import get_recommended_pack, model_manager

router = APIRouter(prefix="/api/local", tags=["local-ai"])


class LocalSettingsPatch(BaseModel):
    compute_mode: Literal["local_embedded", "ollama", "gemini", "auto"] | None = None
    active_llm_model_id: str | None = None
    active_whisper_model_id: str | None = None
    gpu_backend: Literal["auto", "vulkan", "cpu"] | None = None
    idle_unload_seconds: int | None = Field(default=None, ge=0, le=86400)
    vram_swap_threshold_mb: int | None = Field(default=None, ge=0, le=131072)
    ollama_base_url: str | None = None
    ollama_model: str | None = None
    local_diarization_enabled: bool | None = None
    capture_source: Literal["mic_and_system", "mic_only"] | None = None
    start_with_windows: bool | None = None


class ModelImportRequest(BaseModel):
    source_path: str = Field(..., min_length=1)
    kind: Literal["llm", "whisper"]
    copy_file: bool = True


class OllamaProbeRequest(BaseModel):
    base_url: str | None = None


class CaptureStartRequest(BaseModel):
    title: str = "Desktop Live Meeting"
    capture_source: Literal["mic_and_system", "mic_only"] | None = None


@router.get("/status")
def get_local_status(request: Request, refresh_hw: bool = False) -> dict[str, Any]:
    hw = hardware_service.detect_hardware(force_refresh=refresh_hw)
    settings = load_desktop_settings()
    runtime = local_runtime.get_status()
    active_llm = model_manager.resolve_active_model_path("llm")
    active_whisper = model_manager.resolve_active_model_path("whisper")
    llm_ready = ai_provider.is_local_llm_ready()
    whisper_ready = ai_provider.is_local_whisper_ready()
    tier = hw["recommended_tier"]
    capture_mgr = getattr(request.app.state, "desktop_capture", None)

    return {
        "desktopMode": is_desktop_mode(),
        "modelsDir": str(get_models_dir()),
        "hardware": hw,
        "recommendedTier": tier,
        "recommendedPack": get_recommended_pack(tier),
        "settings": settings,
        "runtime": runtime,
        "localReady": bool(llm_ready and whisper_ready),
        "llmReady": llm_ready,
        "whisperReady": whisper_ready,
        "activeLlmModel": active_llm[0] if active_llm else None,
        "activeWhisperModel": active_whisper[0] if active_whisper else None,
        "captureAvailable": capture_mgr is not None,
    }


@router.put("/settings")
def update_local_settings(payload: LocalSettingsPatch, request: Request) -> dict[str, Any]:
    patch = payload.model_dump(exclude_unset=True)
    if "start_with_windows" in patch:
        startup_cb = getattr(request.app.state, "set_start_with_windows", None)
        if callable(startup_cb):
            try:
                startup_cb(bool(patch["start_with_windows"]))
            except Exception as exc:
                raise HTTPException(
                    status_code=500, detail=f"Failed to update Windows startup entry: {exc}"
                ) from exc
    updated = save_desktop_settings(patch)
    # If user explicitly switched compute mode away from local_embedded, optionally free VRAM
    if patch.get("compute_mode") == "gemini" or patch.get("gpu_backend") is not None:
        local_runtime.unload_all()
    return {"settings": updated}


@router.get("/models")
def list_local_models() -> dict[str, Any]:
    hw = hardware_service.detect_hardware()
    tier = hw["recommended_tier"]
    return {
        "recommendedTier": tier,
        "recommendedPack": get_recommended_pack(tier),
        "modelsDir": str(get_models_dir()),
        "models": model_manager.list_models(),
    }


@router.post("/models/{model_id}/download")
def download_model(model_id: str) -> dict[str, Any]:
    try:
        return model_manager.start_download(model_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/models/{model_id}/cancel")
def cancel_model_download(model_id: str) -> dict[str, Any]:
    return model_manager.cancel_download(model_id)


@router.delete("/models/{model_id}")
def delete_local_model(model_id: str) -> dict[str, Any]:
    try:
        local_runtime.unload_all()
        return model_manager.delete_model(model_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/models/import")
def import_local_model(payload: ModelImportRequest) -> dict[str, Any]:
    try:
        return model_manager.import_local_model(
            payload.source_path, payload.kind, copy=payload.copy_file
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/models/{model_id}/activate")
def activate_local_model(model_id: str) -> dict[str, Any]:
    try:
        result = model_manager.activate_model(model_id)
        if result["kind"] == "llm":
            local_runtime.unload_all()
        return result
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/runtime/unload")
def unload_runtime() -> dict[str, Any]:
    return local_runtime.unload_all()


@router.post("/ollama/probe")
def probe_ollama_endpoint(payload: OllamaProbeRequest) -> dict[str, Any]:
    return ai_provider.probe_ollama(payload.base_url)


@router.get("/capture/status")
def capture_status(request: Request) -> dict[str, Any]:
    capture_mgr = getattr(request.app.state, "desktop_capture", None)
    if capture_mgr is None:
        return {
            "available": False,
            "recording": False,
            "meeting_id": None,
            "seconds": 0,
            "capture_source": load_desktop_settings().get("capture_source", "mic_and_system"),
            "recent_segments": [],
        }
    return {"available": True, **capture_mgr.get_status()}


@router.post("/capture/start")
def capture_start(payload: CaptureStartRequest, request: Request) -> dict[str, Any]:
    capture_mgr = getattr(request.app.state, "desktop_capture", None)
    if capture_mgr is None:
        raise HTTPException(
            status_code=501,
            detail="Dual-channel WASAPI desktop capture is available in the Windows Desktop app only.",
        )
    if payload.capture_source:
        save_desktop_settings({"capture_source": payload.capture_source})
    try:
        meeting_id = capture_mgr.start_session(
            title=payload.title,
            capture_source=payload.capture_source,
        )
        return {"started": True, "meeting_id": meeting_id, **capture_mgr.get_status()}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/capture/stop")
def capture_stop(request: Request, auto_summarize: bool = False) -> dict[str, Any]:
    capture_mgr = getattr(request.app.state, "desktop_capture", None)
    if capture_mgr is None:
        raise HTTPException(
            status_code=501,
            detail="Dual-channel WASAPI desktop capture is available in the Windows Desktop app only.",
        )
    result = capture_mgr.stop_session(auto_summarize=auto_summarize)
    return {"stopped": True, "result": result}
