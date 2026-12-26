from fastapi import APIRouter

from app.config import get_settings, is_desktop_mode
from app.services import ai_provider, hardware_service
from app.services.model_manager import model_manager

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, object]:
    settings = get_settings()
    compute_mode = ai_provider.resolve_compute_mode()
    llm_ready = ai_provider.is_local_llm_ready()
    whisper_ready = ai_provider.is_local_whisper_ready()
    active_llm = model_manager.resolve_active_model_path("llm")
    active_whisper = model_manager.resolve_active_model_path("whisper")
    hw = hardware_service.detect_hardware() if is_desktop_mode() else None
    return {
        "status": "ok",
        "model": settings.gemini_model,
        "live_streaming": True,
        "gemini_configured": settings.gemini_configured,
        "desktop_mode": is_desktop_mode(),
        "compute_mode": compute_mode,
        "local_ready": bool(llm_ready and whisper_ready),
        "llm_ready": llm_ready,
        "whisper_ready": whisper_ready,
        "active_llm_model": active_llm[0] if active_llm else None,
        "active_whisper_model": active_whisper[0] if active_whisper else None,
        "gpu_summary": hw["gpu_summary"] if hw else None,
    }
