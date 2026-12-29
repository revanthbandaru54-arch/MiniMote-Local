"""Curated local model catalog and resumable streaming download manager."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import threading
import time
from typing import Any, Literal

import httpx

from app.config import get_models_dir, load_desktop_settings, save_desktop_settings
from app.logging_config import log_app_event

ModelKind = Literal["llm", "whisper"]

MODEL_CATALOG: list[dict[str, Any]] = [
    # ---- LLM Models (GGUF) ----
    {
        "id": "gemma-3-4b-it-q4",
        "name": "Gemma 3 4B Instruct (Q4_K_M)",
        "kind": "llm",
        "tier": "lite",
        "filename": "google_gemma-3-4b-it-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/google_gemma-3-4b-it-GGUF/resolve/main/google_gemma-3-4b-it-Q4_K_M.gguf",
        "size_bytes": 2489758112,
        "recommended_vram_mb": 3500,
        "recommended_ram_mb": 8000,
        "params_b": 4.0,
        "quant": "Q4_K_M",
        "layers": 34,
        "kv_heads": 4,
        "head_dim": 256,
        "tenglish_score": 4,
        "license": "Gemma Terms",
        "languages": "English + Telugu/Tenglish",
        "description": "Strong multilingual summarization & extraction that fits 4 GB GPUs or fast CPUs.",
    },
    {
        "id": "qwen2.5-3b-instruct-q4",
        "name": "Qwen 2.5 3B Instruct (Q4_K_M)",
        "kind": "llm",
        "tier": "lite",
        "filename": "Qwen2.5-3B-Instruct-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/Qwen2.5-3B-Instruct-GGUF/resolve/main/Qwen2.5-3B-Instruct-Q4_K_M.gguf",
        "size_bytes": 1929903264,
        "recommended_vram_mb": 2800,
        "recommended_ram_mb": 8000,
        "params_b": 3.0,
        "quant": "Q4_K_M",
        "layers": 36,
        "kv_heads": 2,
        "head_dim": 128,
        "tenglish_score": 3,
        "license": "Qwen Research",
        "languages": "English + Multilingual",
        "description": "Ultra-lightweight and fast on CPU-only laptops with tight JSON adherence.",
    },
    {
        "id": "qwen2.5-7b-instruct-q4",
        "name": "Qwen 2.5 7B Instruct (Q4_K_M)",
        "kind": "llm",
        "tier": "balanced",
        "filename": "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        "size_bytes": 4683074240,
        "recommended_vram_mb": 6500,
        "recommended_ram_mb": 12000,
        "params_b": 7.6,
        "quant": "Q4_K_M",
        "layers": 28,
        "kv_heads": 4,
        "head_dim": 128,
        "tenglish_score": 4,
        "license": "Apache-2.0",
        "languages": "English + Telugu/Tenglish",
        "description": "Recommended for 8 GB GPUs (RTX 5060/4060). High JSON schema accuracy & extraction quality.",
    },
    {
        "id": "gemma-3-12b-it-q4",
        "name": "Gemma 3 12B Instruct (Q4_K_M)",
        "kind": "llm",
        "tier": "high",
        "filename": "google_gemma-3-12b-it-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/google_gemma-3-12b-it-GGUF/resolve/main/google_gemma-3-12b-it-Q4_K_M.gguf",
        "size_bytes": 7300575264,
        "recommended_vram_mb": 11500,
        "recommended_ram_mb": 24000,
        "params_b": 12.0,
        "quant": "Q4_K_M",
        "layers": 48,
        "kv_heads": 8,
        "head_dim": 256,
        "tenglish_score": 5,
        "license": "Gemma Terms",
        "languages": "English + Telugu/Tenglish",
        "description": "Top on-device reasoning & Tenglish comprehension for 12+ GB VRAM GPUs.",
    },
    # ---- Whisper Speech-to-Text Models (ggml) ----
    {
        "id": "whisper-small-q5",
        "name": "Whisper Small (Q5_1)",
        "kind": "whisper",
        "tier": "lite",
        "filename": "ggml-small-q5_1.bin",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin",
        "size_bytes": 190085487,
        "recommended_vram_mb": 0,
        "recommended_ram_mb": 4000,
        "params_b": 0.24,
        "quant": "Q5_1",
        "tenglish_score": 3,
        "license": "MIT",
        "languages": "Multilingual (99 languages)",
        "description": "Fast CPU/GPU transcription ideal for everyday laptops and low-memory systems.",
    },
    {
        "id": "whisper-large-v3-turbo-q5",
        "name": "Whisper Large-v3-Turbo (Q5_0)",
        "kind": "whisper",
        "tier": "balanced",
        "filename": "ggml-large-v3-turbo-q5_0.bin",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin",
        "size_bytes": 574041195,
        "recommended_vram_mb": 2500,
        "recommended_ram_mb": 8000,
        "params_b": 0.81,
        "quant": "Q5_0",
        "tenglish_score": 5,
        "license": "MIT",
        "languages": "Indian English + Telugu/Tenglish",
        "description": "Recommended balanced ASR model: near Large-v3 accuracy at much higher speed.",
    },
    {
        "id": "whisper-large-v3-turbo-q8",
        "name": "Whisper Large-v3-Turbo (Q8_0)",
        "kind": "whisper",
        "tier": "high",
        "filename": "ggml-large-v3-turbo-q8_0.bin",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q8_0.bin",
        "size_bytes": 874188075,
        "recommended_vram_mb": 4000,
        "recommended_ram_mb": 12000,
        "params_b": 0.81,
        "quant": "Q8_0",
        "tenglish_score": 5,
        "license": "MIT",
        "languages": "Indian English + Telugu/Tenglish",
        "description": "Highest local transcription fidelity for noisy calls and code-mixed speech.",
    },
]

_CATALOG_BY_ID: dict[str, dict[str, Any]] = {m["id"]: m for m in MODEL_CATALOG}

_RECOMMENDED_PACKS: dict[str, dict[str, str]] = {
    "lite": {
        "llm": "gemma-3-4b-it-q4",
        "whisper": "whisper-small-q5",
    },
    "balanced": {
        "llm": "qwen2.5-7b-instruct-q4",
        "whisper": "whisper-large-v3-turbo-q5",
    },
    "high": {
        "llm": "gemma-3-12b-it-q4",
        "whisper": "whisper-large-v3-turbo-q8",
    },
}


def get_recommended_pack(tier: str) -> dict[str, str]:
    return dict(_RECOMMENDED_PACKS.get(tier, _RECOMMENDED_PACKS["lite"]))


def _safe_filename(name: str) -> str:
    return Path(name).name.replace("..", "_")


class ModelManager:
    """Manages catalog lookup, resumable HTTP downloads, activation, and offline imports."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._downloads: dict[str, dict[str, Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}

    def _model_path(self, kind: ModelKind, filename: str) -> Path:
        return get_models_dir() / kind / _safe_filename(filename)

    def _custom_id(self, kind: ModelKind, filename: str) -> str:
        stem = Path(filename).stem
        return f"custom:{kind}:{stem}"

    def _resolve_model_entry(self, model_id: str) -> tuple[ModelKind, Path, dict[str, Any] | None]:
        if model_id in _CATALOG_BY_ID:
            entry = _CATALOG_BY_ID[model_id]
            return entry["kind"], self._model_path(entry["kind"], entry["filename"]), entry
        if model_id.startswith("custom:"):
            parts = model_id.split(":", 2)
            if len(parts) == 3 and parts[1] in ("llm", "whisper"):
                kind: ModelKind = parts[1]  # type: ignore[assignment]
                ext = ".gguf" if kind == "llm" else ".bin"
                folder = get_models_dir() / kind
                for p in folder.glob(f"*{ext}"):
                    if self._custom_id(kind, p.name) == model_id:
                        return kind, p, None
        raise KeyError(f"Unknown model id: {model_id}")

    def list_models(self) -> list[dict[str, Any]]:
        settings = load_desktop_settings()
        active_llm = settings.get("active_llm_model_id")
        active_whisper = settings.get("active_whisper_model_id")
        known_files: dict[str, set[str]] = {"llm": set(), "whisper": set()}
        results: list[dict[str, Any]] = []

        with self._lock:
            dl_snapshot = {k: dict(v) for k, v in self._downloads.items()}

        for entry in MODEL_CATALOG:
            kind: ModelKind = entry["kind"]
            filename = entry["filename"]
            known_files[kind].add(filename.lower())
            path = self._model_path(kind, filename)
            part_path = path.with_suffix(path.suffix + ".part")
            installed = path.is_file() and path.stat().st_size > 0
            size_on_disk = path.stat().st_size if installed else (part_path.stat().st_size if part_path.is_file() else 0)
            is_active = (entry["id"] == active_llm) if kind == "llm" else (entry["id"] == active_whisper)
            results.append(
                {
                    **entry,
                    "custom": False,
                    "installed": installed,
                    "active": bool(installed and is_active),
                    "file_path": str(path) if installed else None,
                    "size_on_disk": size_on_disk,
                    "has_partial": bool(not installed and part_path.is_file() and part_path.stat().st_size > 0),
                    "download": dl_snapshot.get(entry["id"]),
                }
            )

        # Include any user-imported local files
        for kind in ("llm", "whisper"):
            ext = ".gguf" if kind == "llm" else ".bin"
            folder = get_models_dir() / kind
            if not folder.is_dir():
                continue
            for p in sorted(folder.glob(f"*{ext}")):
                if p.name.lower() in known_files[kind]:
                    continue
                cid = self._custom_id(kind, p.name)
                is_active = (cid == active_llm) if kind == "llm" else (cid == active_whisper)
                results.append(
                    {
                        "id": cid,
                        "name": f"{p.stem} (Imported)",
                        "kind": kind,
                        "tier": "custom",
                        "filename": p.name,
                        "url": None,
                        "size_bytes": p.stat().st_size,
                        "recommended_vram_mb": 0,
                        "recommended_ram_mb": 0,
                        "languages": "Local Import",
                        "description": f"User-imported {ext.upper()} model file.",
                        "custom": True,
                        "installed": True,
                        "active": is_active,
                        "file_path": str(p),
                        "size_on_disk": p.stat().st_size,
                        "has_partial": False,
                        "download": None,
                    }
                )
        return results

    def resolve_active_model_path(self, kind: ModelKind) -> tuple[str, Path] | None:
        models = [m for m in self.list_models() if m["kind"] == kind and m["installed"]]
        if not models:
            return None
        for m in models:
            if m["active"] and m["file_path"]:
                return m["id"], Path(m["file_path"])
        # Auto-pick first installed model if active unset/missing
        first = models[0]
        if first["file_path"]:
            return first["id"], Path(first["file_path"])
        return None

    def get_model_params_b(self, model_id: str | None) -> float:
        if not model_id:
            return 7.0
        entry = _CATALOG_BY_ID.get(model_id)
        if entry and entry.get("params_b"):
            return float(entry["params_b"])
        low = model_id.lower()
        for size_tok, val in (("70b", 70.0), ("32b", 32.0), ("14b", 14.0), ("12b", 12.0), ("8b", 8.0), ("7b", 7.0), ("4b", 4.0), ("3b", 3.0), ("2b", 2.0)):
            if size_tok in low:
                return val
        return 7.0

    def activate_model(self, model_id: str) -> dict[str, Any]:
        kind, path, _entry = self._resolve_model_entry(model_id)
        if not path.is_file():
            raise FileNotFoundError(f"Model '{model_id}' is not installed yet.")
        key = "active_llm_model_id" if kind == "llm" else "active_whisper_model_id"
        updated = save_desktop_settings({key: model_id})
        log_app_event(
            "local_model_activated",
            metadata={"model_id": model_id, "kind": kind},
        )
        return {"model_id": model_id, "kind": kind, "file_path": str(path), "settings": updated}

    def start_download(self, model_id: str) -> dict[str, Any]:
        kind, dest_path, entry = self._resolve_model_entry(model_id)
        if entry is None or not entry.get("url"):
            raise ValueError(f"Model '{model_id}' has no download URL.")

        if dest_path.is_file() and dest_path.stat().st_size > 0:
            self._auto_activate_if_empty(kind, model_id)
            return {
                "model_id": model_id,
                "status": "completed",
                "bytes_downloaded": dest_path.stat().st_size,
                "total_bytes": dest_path.stat().st_size,
                "percent": 100.0,
                "speed_mbps": 0.0,
                "error": None,
            }

        with self._lock:
            existing_thread = self._threads.get(model_id)
            if existing_thread is not None and existing_thread.is_alive():
                return dict(self._downloads[model_id])

            cancel_event = threading.Event()
            part_path = dest_path.with_suffix(dest_path.suffix + ".part")
            initial_bytes = part_path.stat().st_size if part_path.is_file() else 0
            total_bytes = int(entry.get("size_bytes") or 0)
            state: dict[str, Any] = {
                "model_id": model_id,
                "status": "downloading",
                "bytes_downloaded": initial_bytes,
                "total_bytes": total_bytes,
                "percent": round((initial_bytes / total_bytes) * 100.0, 1) if total_bytes else 0.0,
                "speed_mbps": 0.0,
                "error": None,
            }
            self._cancel_events[model_id] = cancel_event
            self._downloads[model_id] = state

            worker = threading.Thread(
                target=self._download_worker,
                args=(model_id, kind, entry["url"], dest_path, total_bytes, cancel_event),
                daemon=True,
                name=f"minimote-dl-{model_id}",
            )
            self._threads[model_id] = worker
            worker.start()
            return dict(state)

    def _auto_activate_if_empty(self, kind: ModelKind, model_id: str) -> None:
        settings = load_desktop_settings()
        key = "active_llm_model_id" if kind == "llm" else "active_whisper_model_id"
        if not settings.get(key):
            save_desktop_settings({key: model_id})

    def _download_worker(
        self,
        model_id: str,
        kind: ModelKind,
        url: str,
        dest_path: Path,
        expected_total: int,
        cancel_event: threading.Event,
    ) -> None:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        part_path = dest_path.with_suffix(dest_path.suffix + ".part")
        backoff_delays = (2.0, 4.0, 8.0, 12.0, 15.0)
        max_attempts = len(backoff_delays) + 1
        transient_errors = (
            httpx.RemoteProtocolError,
            httpx.ReadTimeout,
            httpx.ConnectError,
            httpx.ReadError,
        )
        started_at = time.monotonic()
        bytes_this_run = 0

        for attempt in range(1, max_attempts + 1):
            existing_bytes = part_path.stat().st_size if part_path.is_file() else 0
            headers: dict[str, str] = {"User-Agent": "MiniMote-Desktop/1.0"}
            if existing_bytes > 0:
                headers["Range"] = f"bytes={existing_bytes}-"
            downloaded = existing_bytes
            total_bytes = expected_total

            try:
                timeout = httpx.Timeout(connect=20.0, read=60.0, write=30.0, pool=20.0)
                with httpx.Client(follow_redirects=True, timeout=timeout) as client:
                    with client.stream("GET", url, headers=headers) as resp:
                        if resp.status_code == 416 and existing_bytes > 0:
                            if expected_total and existing_bytes >= expected_total:
                                os.replace(part_path, dest_path)
                                self._finish_download(model_id, kind, existing_bytes)
                                return
                            part_path.unlink(missing_ok=True)
                            downloaded = 0
                            existing_bytes = 0
                            raise RuntimeError("Partial file mismatch; retry download.")

                        resp.raise_for_status()
                        if resp.status_code == 206:
                            content_range = resp.headers.get("Content-Range", "")
                            if "/" in content_range:
                                total_str = content_range.rsplit("/", 1)[-1].strip()
                                if total_str.isdigit():
                                    total_bytes = int(total_str)
                            mode = "ab"
                        else:
                            downloaded = 0
                            mode = "wb"
                            cl = resp.headers.get("Content-Length", "")
                            if cl.isdigit():
                                total_bytes = int(cl)

                        with self._lock:
                            self._downloads[model_id]["total_bytes"] = total_bytes

                        with part_path.open(mode) as out_file:
                            last_ui_update = time.monotonic()
                            for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                                if cancel_event.is_set():
                                    with self._lock:
                                        self._downloads[model_id]["status"] = "cancelled"
                                        self._downloads[model_id]["speed_mbps"] = 0.0
                                    return
                                if not chunk:
                                    continue
                                out_file.write(chunk)
                                downloaded += len(chunk)
                                bytes_this_run += len(chunk)

                                now = time.monotonic()
                                if now - last_ui_update >= 0.25:
                                    elapsed = max(0.001, now - started_at)
                                    speed_mbps = (bytes_this_run / (1024 * 1024)) / elapsed
                                    pct = (downloaded / total_bytes) * 100.0 if total_bytes else 0.0
                                    with self._lock:
                                        self._downloads[model_id].update(
                                            {
                                                "bytes_downloaded": downloaded,
                                                "total_bytes": total_bytes,
                                                "percent": round(min(99.9, pct), 1),
                                                "speed_mbps": round(speed_mbps, 2),
                                            }
                                        )
                                    last_ui_update = now

                if cancel_event.is_set():
                    with self._lock:
                        self._downloads[model_id]["status"] = "cancelled"
                    return

                os.replace(part_path, dest_path)
                self._finish_download(model_id, kind, downloaded)
                return
            except transient_errors as exc:
                if attempt < max_attempts and not cancel_event.is_set():
                    delay = backoff_delays[attempt - 1]
                    log_app_event(
                        "local_model_download_retry",
                        level=30,
                        metadata={
                            "model_id": model_id,
                            "attempt": attempt,
                            "delay_s": delay,
                            "error_type": type(exc).__name__,
                        },
                    )
                    if cancel_event.wait(delay):
                        with self._lock:
                            self._downloads[model_id]["status"] = "cancelled"
                        return
                    continue
                log_app_event(
                    "local_model_download_failed",
                    level=40,
                    metadata={"model_id": model_id, "error_type": type(exc).__name__},
                )
                with self._lock:
                    if model_id in self._downloads:
                        self._downloads[model_id].update(
                            {
                                "status": "error",
                                "speed_mbps": 0.0,
                                "error": f"Download failed ({type(exc).__name__}): {exc}",
                            }
                        )
                return
            except Exception as exc:
                log_app_event(
                    "local_model_download_failed",
                    level=40,
                    metadata={"model_id": model_id, "error_type": type(exc).__name__},
                )
                with self._lock:
                    if model_id in self._downloads:
                        self._downloads[model_id].update(
                            {
                                "status": "error",
                                "speed_mbps": 0.0,
                                "error": f"Download failed ({type(exc).__name__}): {exc}",
                            }
                        )
                return

    def _finish_download(self, model_id: str, kind: ModelKind, total_bytes: int) -> None:
        self._auto_activate_if_empty(kind, model_id)
        with self._lock:
            if model_id in self._downloads:
                self._downloads[model_id].update(
                    {
                        "status": "completed",
                        "bytes_downloaded": total_bytes,
                        "total_bytes": total_bytes,
                        "percent": 100.0,
                        "speed_mbps": 0.0,
                        "error": None,
                    }
                )
        log_app_event(
            "local_model_download_completed",
            metadata={"model_id": model_id, "kind": kind, "bytes": total_bytes},
        )

    def cancel_download(self, model_id: str) -> dict[str, Any]:
        with self._lock:
            ev = self._cancel_events.get(model_id)
            if ev is not None:
                ev.set()
            if model_id in self._downloads:
                self._downloads[model_id]["status"] = "cancelled"
                self._downloads[model_id]["speed_mbps"] = 0.0
                return dict(self._downloads[model_id])
        return {"model_id": model_id, "status": "idle"}

    def delete_model(self, model_id: str) -> dict[str, Any]:
        kind, path, _entry = self._resolve_model_entry(model_id)
        self.cancel_download(model_id)
        thread = self._threads.get(model_id)
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)

        deleted = False
        if path.is_file():
            path.unlink()
            deleted = True
        part_path = path.with_suffix(path.suffix + ".part")
        if part_path.is_file():
            part_path.unlink()
            deleted = True

        settings = load_desktop_settings()
        key = "active_llm_model_id" if kind == "llm" else "active_whisper_model_id"
        if settings.get(key) == model_id:
            save_desktop_settings({key: None})

        with self._lock:
            self._downloads.pop(model_id, None)
            self._cancel_events.pop(model_id, None)

        return {"model_id": model_id, "deleted": deleted}

    def import_local_model(
        self,
        source_path: str,
        kind: ModelKind,
        *,
        copy: bool = True,
    ) -> dict[str, Any]:
        src = Path(source_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"File not found: {src}")

        expected_ext = ".gguf" if kind == "llm" else ".bin"
        if src.suffix.lower() != expected_ext:
            raise ValueError(
                f"Expected a {expected_ext} file for {kind} model, got '{src.suffix}'."
            )

        dest_dir = get_models_dir() / kind
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / _safe_filename(src.name)

        if src != dest:
            if copy:
                shutil.copy2(src, dest)
            else:
                shutil.move(str(src), str(dest))

        # Match catalog id if filename matches, else custom id
        matched_id: str | None = None
        for entry in MODEL_CATALOG:
            if entry["kind"] == kind and entry["filename"].lower() == dest.name.lower():
                matched_id = entry["id"]
                break
        model_id = matched_id or self._custom_id(kind, dest.name)

        key = "active_llm_model_id" if kind == "llm" else "active_whisper_model_id"
        save_desktop_settings({key: model_id})
        log_app_event(
            "local_model_imported",
            metadata={"model_id": model_id, "kind": kind, "size": dest.stat().st_size},
        )
        return {
            "model_id": model_id,
            "kind": kind,
            "file_path": str(dest),
            "size_bytes": dest.stat().st_size,
        }


model_manager = ModelManager()
