from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

from dotenv import dotenv_values

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DOTENV_PATH = _REPO_ROOT / ".env"

_VALID_COMPUTE_MODES = {"local_embedded", "ollama", "gemini", "hybrid", "auto"}
_VALID_GPU_BACKENDS = {"auto", "vulkan", "cpu"}
_VALID_CAPTURE_SOURCES = {"mic_and_system", "mic_only"}
_VALID_COMPUTE_PROFILES = {"economy", "balanced", "performance", "privacy_first"}
_VALID_ASR_PROVIDERS = {"local_embedded", "gemini", "openai", "groq"}
_VALID_LLM_PROVIDERS = {"local_embedded", "ollama", "gemini", "openai", "groq", "cerebras"}
_VALID_BROWSER_CHANNELS = {"auto", "msedge", "chrome"}


def is_desktop_mode() -> bool:
    return os.environ.get("MINIMOTE_DESKTOP") == "1" or bool(
        getattr(sys, "frozen", False)
    )


def get_app_data_dir() -> Path:
    if is_desktop_mode():
        override = os.environ.get("MINIMOTE_DATA_DIR", "").strip()
        base = (
            Path(override)
            if override
            else Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "MiniMote"
        )
        base.mkdir(parents=True, exist_ok=True)
        return base
    return _REPO_ROOT


def get_bundled_bin_dir() -> Path:
    override = os.environ.get("MINIMOTE_BIN_DIR", "").strip()
    if override:
        return Path(override)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "bin"
        if candidate.exists():
            return candidate
    if getattr(sys, "frozen", False):
        exe_bin = Path(sys.executable).resolve().parent / "bin"
        if exe_bin.exists():
            return exe_bin
    return _REPO_ROOT / "desktop" / "bin"


def get_models_dir() -> Path:
    override = os.environ.get("MINIMOTE_MODELS_DIR", "").strip()
    base = Path(override) if override else get_app_data_dir() / "models"
    (base / "llm").mkdir(parents=True, exist_ok=True)
    (base / "whisper").mkdir(parents=True, exist_ok=True)
    return base


def _desktop_settings_path() -> Path:
    return get_app_data_dir() / "settings.json"


def _default_desktop_settings() -> dict[str, Any]:
    return {
        "compute_mode": "local_embedded" if is_desktop_mode() else "gemini",
        "compute_profile": "balanced",
        "privacy_lock_local_only": False,
        "asr_provider": "local_embedded" if is_desktop_mode() else "gemini",
        "llm_provider": "local_embedded" if is_desktop_mode() else "gemini",
        "asr_cloud_model": None,
        "llm_cloud_model": None,
        "active_llm_model_id": None,
        "active_whisper_model_id": None,
        "active_interactive_model_id": None,
        "gpu_backend": "auto",
        "idle_unload_seconds": 300,
        "vram_swap_threshold_mb": 6144,
        "ollama_base_url": "http://127.0.0.1:11434",
        "ollama_model": "qwen2.5:7b",
        "local_diarization_enabled": True,
        "capture_source": "mic_and_system",
        "start_with_windows": False,
        "agent_display_name": "MiniMote AI Assistant",
        "agent_disclosure_enabled": True,
        "agent_disclosure_message": "MiniMote AI Assistant has joined to take meeting notes (mic/cam off).",
        "agent_lobby_timeout_sec": 600,
        "agent_empty_leave_sec": 180,
        "agent_max_duration_min": 120,
        "agent_browser_channel": "auto",
    }


def _normalize_desktop_settings(raw: dict[str, Any]) -> dict[str, Any]:
    data = _default_desktop_settings()
    if not isinstance(raw, dict):
        return data

    mode = str(raw.get("compute_mode") or data["compute_mode"]).strip().lower()
    if mode in _VALID_COMPUTE_MODES:
        data["compute_mode"] = mode

    profile = str(raw.get("compute_profile") or data["compute_profile"]).strip().lower()
    if profile in _VALID_COMPUTE_PROFILES:
        data["compute_profile"] = profile

    if "privacy_lock_local_only" in raw:
        data["privacy_lock_local_only"] = bool(raw["privacy_lock_local_only"])

    asr_p = str(raw.get("asr_provider") or data["asr_provider"]).strip().lower()
    if asr_p in _VALID_ASR_PROVIDERS:
        data["asr_provider"] = asr_p

    llm_p = str(raw.get("llm_provider") or data["llm_provider"]).strip().lower()
    if llm_p in _VALID_LLM_PROVIDERS:
        data["llm_provider"] = llm_p

    for key in (
        "active_llm_model_id",
        "active_whisper_model_id",
        "active_interactive_model_id",
        "asr_cloud_model",
        "llm_cloud_model",
    ):
        if key in raw:
            val = raw[key]
            data[key] = str(val).strip() if val else None

    if "agent_display_name" in raw and raw["agent_display_name"]:
        data["agent_display_name"] = str(raw["agent_display_name"]).strip()[:120]

    if "agent_disclosure_enabled" in raw:
        data["agent_disclosure_enabled"] = bool(raw["agent_disclosure_enabled"])

    if "agent_disclosure_message" in raw:
        data["agent_disclosure_message"] = str(raw["agent_disclosure_message"] or "").strip()[:400]

    for key, lo, hi in (
        ("agent_lobby_timeout_sec", 30, 3600),
        ("agent_empty_leave_sec", 15, 1800),
        ("agent_max_duration_min", 5, 480),
    ):
        if key in raw:
            try:
                data[key] = max(lo, min(hi, int(raw[key])))
            except (TypeError, ValueError):
                pass

    ch = str(raw.get("agent_browser_channel") or data["agent_browser_channel"]).strip().lower()
    if ch in _VALID_BROWSER_CHANNELS:
        data["agent_browser_channel"] = ch

    gpu = str(raw.get("gpu_backend") or data["gpu_backend"]).strip().lower()
    if gpu in _VALID_GPU_BACKENDS:
        data["gpu_backend"] = gpu

    if "idle_unload_seconds" in raw:
        try:
            data["idle_unload_seconds"] = max(0, int(raw["idle_unload_seconds"]))
        except (TypeError, ValueError):
            pass

    if "vram_swap_threshold_mb" in raw:
        try:
            data["vram_swap_threshold_mb"] = max(0, int(raw["vram_swap_threshold_mb"]))
        except (TypeError, ValueError):
            pass

    if "ollama_base_url" in raw and raw["ollama_base_url"]:
        data["ollama_base_url"] = str(raw["ollama_base_url"]).strip().rstrip("/")

    if "ollama_model" in raw and raw["ollama_model"]:
        data["ollama_model"] = str(raw["ollama_model"]).strip()

    if "local_diarization_enabled" in raw:
        data["local_diarization_enabled"] = bool(raw["local_diarization_enabled"])

    cap = str(raw.get("capture_source") or data["capture_source"]).strip().lower()
    if cap in _VALID_CAPTURE_SOURCES:
        data["capture_source"] = cap

    if "start_with_windows" in raw:
        data["start_with_windows"] = bool(raw["start_with_windows"])

    return data


def load_desktop_settings() -> dict[str, Any]:
    path = _desktop_settings_path()
    if not path.is_file():
        return _default_desktop_settings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return _normalize_desktop_settings(raw)
    except Exception:
        return _default_desktop_settings()


def save_desktop_settings(patch: dict[str, Any]) -> dict[str, Any]:
    current = load_desktop_settings()
    merged = {**current, **(patch or {})}
    normalized = _normalize_desktop_settings(merged)
    target = _desktop_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix="settings_", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(normalized, fh, indent=2)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return normalized


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int) -> int:
    if value is None or value.strip() == "":
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


def _read_env(name: str, default: str = "") -> str:
    """Read os.environ first (so tests win), then live-read repo-root .env (never in frozen .exe)."""
    if name in os.environ:
        return os.environ[name]
    if not getattr(sys, "frozen", False) and _DOTENV_PATH.is_file():
        values = dotenv_values(_DOTENV_PATH)
        val = values.get(name)
        if val is not None:
            return val
    return default


_PLACEHOLDER_KEYS = {
    "",
    "your_gemini_api_key_here",
    "replace_me",
    "changeme",
    "your_api_key",
}


def is_gemini_configured(api_key: str | None) -> bool:
    if not api_key:
        return False
    return api_key.strip().lower() not in _PLACEHOLDER_KEYS


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    gemini_spare_api_key: str
    gemini_configured: bool
    gemini_model: str
    gemini_audio_model: str
    gemini_fallback_model: str
    gemini_thinking_extraction: str
    gemini_thinking_fast: str
    database_url: str
    api_key: str | None
    cors_origins: list[str]
    stt_provider: str
    whisper_api_url: str | None
    whisper_api_key: str | None
    hf_token: str | None
    pyannote_api_url: str | None
    pyannote_api_key: str | None
    delete_audio_after_processing: bool
    log_dir: str
    hotkey_combo: str
    live_chunk_seconds: int
    live_sample_rate: int
    backend_url: str


def get_settings() -> Settings:
    """Read settings dynamically from env vars + live .env so changes apply immediately."""
    model = _read_env("GEMINI_MODEL", "gemini-3.5-flash").strip() or "gemini-3.5-flash"
    audio_model = _read_env("GEMINI_AUDIO_MODEL", "").strip() or model
    fallback_model = (
        _read_env("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite").strip()
        or "gemini-3.5-flash-lite"
    )

    raw_origins = _read_env("CORS_ORIGINS", "*").strip()
    if not raw_origins or raw_origins == "*":
        cors_origins = ["*"]
    else:
        cors_origins = [o.strip() for o in raw_origins.split(",") if o.strip()]

    is_vercel = bool(os.environ.get("VERCEL"))
    if is_vercel:
        default_db_url = "sqlite:////tmp/minimote.db"
        default_log_dir = "/tmp/minimote_logs"
        db_url = _read_env("DATABASE_URL", default_db_url).strip() or default_db_url
        log_dir = _read_env("LOG_DIR", default_log_dir).strip() or default_log_dir
    elif is_desktop_mode():
        data_dir = get_app_data_dir()
        db_file = (data_dir / "minimote.db").as_posix()
        default_db_url = f"sqlite:///{db_file}"
        default_log_dir = str(data_dir / "logs")
        # In desktop mode only explicit process env overrides %LOCALAPPDATA%\MiniMote (never repo-root .env)
        db_url = os.environ.get("DATABASE_URL", "").strip() or default_db_url
        log_dir = os.environ.get("LOG_DIR", "").strip() or default_log_dir
    else:
        default_db_url = "sqlite:///./minimote.db"
        default_log_dir = "./logs"
        db_url = _read_env("DATABASE_URL", default_db_url).strip() or default_db_url
        log_dir = _read_env("LOG_DIR", default_log_dir).strip() or default_log_dir

    gemini_key = _read_env("GEMINI_API_KEY", "").strip()
    gemini_spare_key = _read_env("GEMINI_SPARE_API_KEY", "").strip()
    return Settings(
        gemini_api_key=gemini_key,
        gemini_spare_api_key=gemini_spare_key,
        gemini_configured=(
            is_gemini_configured(gemini_key) or is_gemini_configured(gemini_spare_key)
        ),
        gemini_model=model,
        gemini_audio_model=audio_model,
        gemini_fallback_model=fallback_model,
        gemini_thinking_extraction=(
            _read_env("GEMINI_THINKING_EXTRACTION", "medium").strip().lower() or "medium"
        ),
        gemini_thinking_fast=(
            _read_env("GEMINI_THINKING_FAST", "low").strip().lower() or "low"
        ),
        database_url=db_url,
        api_key=_read_env("API_KEY", "").strip() or None,
        cors_origins=cors_origins,
        stt_provider=(_read_env("STT_PROVIDER", "gemini").strip().lower() or "gemini"),
        whisper_api_url=_read_env("WHISPER_API_URL", "").strip() or None,
        whisper_api_key=_read_env("WHISPER_API_KEY", "").strip() or None,
        hf_token=_read_env("HF_TOKEN", "").strip() or None,
        pyannote_api_url=_read_env("PYANNOTE_API_URL", "").strip() or None,
        pyannote_api_key=_read_env("PYANNOTE_API_KEY", "").strip() or None,
        delete_audio_after_processing=_parse_bool(
            _read_env("DELETE_AUDIO_AFTER_PROCESSING"), True
        ),
        log_dir=log_dir,
        hotkey_combo=(
            _read_env("HOTKEY_COMBO", "ctrl+shift+m").strip().lower() or "ctrl+shift+m"
        ),
        live_chunk_seconds=max(1, _parse_int(_read_env("LIVE_CHUNK_SECONDS"), 8)),
        live_sample_rate=max(8000, _parse_int(_read_env("LIVE_SAMPLE_RATE"), 16000)),
        backend_url=(
            _read_env("BACKEND_URL", "http://127.0.0.1:8000").strip().rstrip("/")
            or "http://127.0.0.1:8000"
        ),
    )
