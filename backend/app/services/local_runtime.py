"""Embedded llama.cpp & whisper.cpp process manager with GPU fallback & VRAM watchdog."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

import httpx

from app.config import get_bundled_bin_dir, load_desktop_settings
from app.logging_config import log_app_event
from app.schemas import TranscriptSegmentIn
from app.services import hardware_service

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _normalize_whisper_lang(language_hint: str | None) -> str:
    raw = (language_hint or "").strip().lower()
    if not raw or raw in ("en-te", "auto", "tenglish", "mixed"):
        return "auto"
    if raw.startswith("te"):
        return "te"
    if raw.startswith("en"):
        return "en"
    if len(raw) == 2 and raw.isalpha():
        return raw
    return "auto"


def _vulkan_env(use_gpu: bool, preferred_device_id: str | None = None) -> dict[str, str]:
    """Return subprocess environment pinning Vulkan device index so dual-GPU laptops use the discrete GPU."""
    env = dict(os.environ)
    if not use_gpu:
        return env
    dev_id = preferred_device_id
    if dev_id is None:
        dev_id = hardware_service.detect_hardware().get("preferred_device_id")
    if dev_id:
        m = re.match(r"^Vulkan(\d+)$", str(dev_id).strip(), re.IGNORECASE)
        if m:
            env["GGML_VK_VISIBLE_DEVICES"] = m.group(1)
    return env


class LocalRuntimeManager:
    """Lazy-loads embedded llama-server and executes whisper.cpp with idle VRAM unload."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._llama_proc: subprocess.Popen[bytes] | None = None
        self._llama_port: int | None = None
        self._llama_model_path: str | None = None
        self._llama_device: str = "idle"
        self._llama_last_used: float = 0.0
        self._whisper_running: bool = False
        self._whisper_device: str = "idle"
        self._whisper_last_used: float = 0.0
        self._whisper_srv_proc: subprocess.Popen[bytes] | None = None
        self._whisper_srv_port: int | None = None
        self._whisper_srv_model_path: str | None = None
        self._whisper_srv_device: str = "idle"
        self._whisper_srv_last_used: float = 0.0
        self._watchdog_started: bool = False
        self._shutdown_event = threading.Event()

    def get_binaries(self) -> dict[str, Path | None]:
        bin_dir = get_bundled_bin_dir()
        llama = bin_dir / "llama" / "llama-server.exe"
        whisper_candidates = [
            bin_dir / "whisper" / "whisper-cli.exe",
            bin_dir / "whisper" / "main.exe",
        ]
        whisper = next((p for p in whisper_candidates if p.is_file()), None)
        whisper_server_path = bin_dir / "whisper" / "whisper-server.exe"
        whisper_server = whisper_server_path if whisper_server_path.is_file() else None

        ffmpeg_bundled = bin_dir / "ffmpeg" / "ffmpeg.exe"
        if ffmpeg_bundled.is_file():
            ffmpeg: Path | None = ffmpeg_bundled
        else:
            found_ff = shutil.which("ffmpeg")
            ffmpeg = Path(found_ff) if found_ff else None

        return {
            "llama_server": llama if llama.is_file() else None,
            "whisper_cli": whisper,
            "whisper_server": whisper_server,
            "ffmpeg": ffmpeg,
        }

    def _start_watchdog_if_needed(self) -> None:
        if self._watchdog_started:
            return
        self._watchdog_started = True
        self._shutdown_event.clear()
        thread = threading.Thread(
            target=self._watchdog_loop,
            daemon=True,
            name="minimote-vram-watchdog",
        )
        thread.start()

    def _watchdog_loop(self) -> None:
        while not self._shutdown_event.wait(15.0):
            try:
                settings = load_desktop_settings()
                idle_limit = int(settings.get("idle_unload_seconds") or 0)
                if idle_limit <= 0:
                    continue
                with self._lock:
                    if (
                        self._llama_proc is not None
                        and self._llama_proc.poll() is None
                        and (time.monotonic() - self._llama_last_used) >= idle_limit
                    ):
                        log_app_event(
                            "local_runtime_idle_unload",
                            metadata={"engine": "llama_server", "idle_limit": idle_limit},
                        )
                        self._stop_llama_locked()
                    if (
                        self._whisper_srv_proc is not None
                        and self._whisper_srv_proc.poll() is None
                        and (time.monotonic() - self._whisper_srv_last_used) >= idle_limit
                    ):
                        log_app_event(
                            "local_runtime_idle_unload",
                            metadata={"engine": "whisper_server", "idle_limit": idle_limit},
                        )
                        self._stop_whisper_server_locked()
            except Exception:
                pass

    def _should_use_gpu(self) -> bool:
        settings = load_desktop_settings()
        pref = settings.get("gpu_backend", "auto")
        if pref == "cpu":
            return False
        hw = hardware_service.detect_hardware()
        if pref == "vulkan":
            return True
        return bool(hw.get("vulkan_available") or hw.get("has_gpu"))

    def _needs_vram_swap(self) -> bool:
        settings = load_desktop_settings()
        threshold = int(settings.get("vram_swap_threshold_mb") or 6144)
        hw = hardware_service.detect_hardware()
        vram_mb = int(hw.get("max_vram_mb") or 0)
        return self._should_use_gpu() and 0 < vram_mb <= threshold

    def _stop_llama_locked(self) -> None:
        proc = self._llama_proc
        self._llama_proc = None
        self._llama_port = None
        self._llama_model_path = None
        self._llama_device = "idle"
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
        except Exception:
            pass

    def _stop_whisper_server_locked(self) -> None:
        proc = self._whisper_srv_proc
        self._whisper_srv_proc = None
        self._whisper_srv_port = None
        self._whisper_srv_model_path = None
        self._whisper_srv_device = "idle"
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
        except Exception:
            pass

    def _wait_whisper_server_health(
        self, proc: subprocess.Popen[bytes], port: int, timeout_s: float = 45.0
    ) -> bool:
        deadline = time.monotonic() + timeout_s
        with httpx.Client(timeout=1.5) as client:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    return False
                for path in ("/health", "/"):
                    try:
                        resp = client.get(f"http://127.0.0.1:{port}{path}")
                        if resp.status_code < 500:
                            return True
                    except Exception:
                        pass
                # Fallback TCP readiness check in case server rejects GET
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                        return proc.poll() is None
                except OSError:
                    pass
                time.sleep(0.35)
        return False

    def ensure_whisper_server(
        self,
        model_path: Path,
        *,
        language_hint: str | None = None,
        unload_llm: bool = True,
    ) -> int:
        """Ensure persistent Vulkan whisper-server.exe is running; return loopback port."""
        self._start_watchdog_if_needed()
        resolved = str(model_path.resolve())
        with self._lock:
            if (
                self._whisper_srv_proc is not None
                and self._whisper_srv_proc.poll() is None
                and self._whisper_srv_port is not None
                and self._whisper_srv_model_path == resolved
            ):
                self._whisper_srv_last_used = time.monotonic()
                return self._whisper_srv_port

            bins = self.get_binaries()
            srv_bin = bins.get("whisper_server")
            if srv_bin is None:
                raise RuntimeError("Embedded whisper-server.exe not found in desktop/bin/whisper/.")
            if not model_path.is_file():
                raise RuntimeError(f"Local Whisper model file not found: {model_path}")

            # Policy: keep 7B LLM unloaded while live call whisper-server runs on <=10 GB VRAM GPUs
            hw = hardware_service.detect_hardware()
            vram_mb = int(hw.get("max_vram_mb") or 0)
            if unload_llm or self._needs_vram_swap() or (0 < vram_mb <= 10240):
                if self._llama_proc is not None and self._llama_proc.poll() is None:
                    log_app_event(
                        "local_runtime_vram_swap",
                        metadata={"unloaded": "llama_server", "for": "whisper_server"},
                    )
                    self._stop_llama_locked()

            self._stop_whisper_server_locked()

            gpu_capable = (
                (srv_bin.parent / "ggml-vulkan.dll").is_file()
                or (srv_bin.parent / "ggml-cuda.dll").is_file()
            )
            prefer_gpu = self._should_use_gpu() and gpu_capable
            lang = _normalize_whisper_lang(language_hint)
            threads = str(max(4, min(16, (os_cpu_count_safe() // 2) or 4)))
            attempts = [(prefer_gpu, "vulkan" if prefer_gpu else "cpu")]
            if prefer_gpu:
                attempts.append((False, "cpu_fallback"))

            last_err = ""
            for use_gpu, label in attempts:
                port = _pick_free_port()
                cmd = [
                    str(srv_bin),
                    "-m",
                    str(model_path),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "-t",
                    threads,
                    "-l",
                    lang,
                ]
                if not use_gpu:
                    cmd.append("-ng")
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(srv_bin.parent),
                    env=_vulkan_env(use_gpu),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    creationflags=_CREATE_NO_WINDOW,
                )
                if self._wait_whisper_server_health(proc, port):
                    self._whisper_srv_proc = proc
                    self._whisper_srv_port = port
                    self._whisper_srv_model_path = resolved
                    self._whisper_srv_device = label
                    self._whisper_srv_last_used = time.monotonic()
                    log_app_event(
                        "whisper_server_started",
                        metadata={"port": port, "device": label, "model": model_path.name},
                    )
                    return port
                err_bytes = b""
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=3.0)
                    if proc.stderr is not None:
                        err_bytes = proc.stderr.read() or b""
                except Exception:
                    pass
                last_err = err_bytes.decode("utf-8", errors="replace").strip()[-300:]
            raise RuntimeError(f"Failed to start whisper-server ({last_err or 'unknown error'}).")

    def transcribe_chunk_fast(
        self,
        model_path: Path,
        audio_path: Path,
        *,
        language_hint: str | None = None,
    ) -> list[TranscriptSegmentIn]:
        """Fast live-chunk transcription via persistent whisper-server.exe with whisper-cli fallback."""
        bins = self.get_binaries()
        if bins.get("whisper_server") is None:
            return self.transcribe_audio_local(model_path, audio_path, language_hint=language_hint)

        temp_dir = Path(tempfile.mkdtemp(prefix="minimote_wchunk_"))
        wav_path = temp_dir / "chunk_16k.wav"
        try:
            self._transcode_to_wav16k(audio_path, wav_path, bins["ffmpeg"])
            port = self.ensure_whisper_server(model_path, language_hint=language_hint)
            with self._lock:
                self._whisper_running = True
            with wav_path.open("rb") as fh:
                files = {"file": ("chunk.wav", fh, "audio/wav")}
                data = {"response_format": "verbose_json", "temperature": "0.0"}
                with httpx.Client(timeout=120.0) as client:
                    resp = client.post(
                        f"http://127.0.0.1:{port}/inference",
                        files=files,
                        data=data,
                    )
                    resp.raise_for_status()
                    body = resp.json()
            with self._lock:
                self._whisper_srv_last_used = time.monotonic()
                self._whisper_device = self._whisper_srv_device
                self._whisper_last_used = time.monotonic()
            return self._parse_whisper_server_response(body)
        except Exception as exc:
            log_app_event(
                "whisper_server_chunk_fallback",
                level=30,
                metadata={"error": f"{type(exc).__name__}: {exc}"},
            )
            return self.transcribe_audio_local(model_path, audio_path, language_hint=language_hint)
        finally:
            with self._lock:
                self._whisper_running = False
            shutil.rmtree(temp_dir, ignore_errors=True)

    @staticmethod
    def _parse_whisper_server_response(body: dict[str, Any]) -> list[TranscriptSegmentIn]:
        segments: list[TranscriptSegmentIn] = []
        raw_segs = body.get("segments") or []
        if raw_segs:
            for idx, item in enumerate(raw_segs, start=1):
                txt = str(item.get("text") or "").strip()
                if not txt or txt in ("[BLANK_AUDIO]", "[SILENCE]", "(blank audio)"):
                    continue
                start_sec = round(float(item["start"]), 2) if item.get("start") is not None else None
                end_sec = round(float(item["end"]), 2) if item.get("end") is not None else None
                segments.append(
                    TranscriptSegmentIn(
                        segment_id=f"seg-{idx}",
                        speaker_label="Speaker 1",
                        start_sec=start_sec,
                        end_sec=end_sec,
                        text=txt,
                    )
                )
            return segments
        # Fallback if server returned plain json `{"text": "..."}`
        txt = str(body.get("text") or "").strip()
        if txt and txt not in ("[BLANK_AUDIO]", "[SILENCE]", "(blank audio)"):
            segments.append(
                TranscriptSegmentIn(
                    segment_id="seg-1",
                    speaker_label="Speaker 1",
                    start_sec=0.0,
                    text=txt,
                )
            )
        return segments

    def _spawn_llama_locked(
        self,
        llama_bin: Path,
        model_path: Path,
        *,
        use_gpu: bool,
    ) -> tuple[subprocess.Popen[bytes], int]:
        port = _pick_free_port()
        ngl = "99" if use_gpu else "0"
        cmd = [
            str(llama_bin),
            "--model",
            str(model_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--ctx-size",
            "16384",
            "--n-gpu-layers",
            ngl,
            "--parallel",
            "1",
        ]
        if use_gpu:
            cmd.extend(["--flash-attn", "on", "-ctk", "q8_0", "-ctv", "q8_0"])
            hw = hardware_service.detect_hardware()
            pref_dev = hw.get("preferred_device_id")
            if pref_dev:
                cmd.extend(["--device", str(pref_dev)])
        # Avoid leaking console window on Windows GUI app
        proc = subprocess.Popen(
            cmd,
            cwd=str(llama_bin.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=_CREATE_NO_WINDOW,
        )
        return proc, port

    def _wait_llama_health(self, proc: subprocess.Popen[bytes], port: int, timeout_s: float = 90.0) -> bool:
        deadline = time.monotonic() + timeout_s
        url = f"http://127.0.0.1:{port}/health"
        with httpx.Client(timeout=2.0) as client:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    return False
                try:
                    resp = client.get(url)
                    if resp.status_code == 200:
                        return True
                except Exception:
                    pass
                time.sleep(0.35)
        return False

    def ensure_llama_server(self, model_path: Path) -> int:
        """Ensure llama-server is running with `model_path`; return loopback port."""
        self._start_watchdog_if_needed()
        resolved = str(model_path.resolve())
        with self._lock:
            if (
                self._llama_proc is not None
                and self._llama_proc.poll() is None
                and self._llama_port is not None
                and self._llama_model_path == resolved
            ):
                self._llama_last_used = time.monotonic()
                return self._llama_port

            bins = self.get_binaries()
            llama_bin = bins["llama_server"]
            if llama_bin is None:
                raise RuntimeError(
                    "Embedded llama-server.exe not found in desktop/bin/llama/. "
                    "Run fetch_binaries.ps1 or switch to Ollama / Cloud Gemini."
                )

            if not model_path.is_file():
                raise RuntimeError(f"Local LLM model file not found: {model_path}")

            self._stop_llama_locked()

            prefer_gpu = self._should_use_gpu()
            attempts = [(prefer_gpu, "vulkan" if prefer_gpu else "cpu")]
            if prefer_gpu:
                attempts.append((False, "cpu_fallback"))

            last_err = ""
            for use_gpu, label in attempts:
                proc, port = self._spawn_llama_locked(
                    llama_bin, model_path, use_gpu=use_gpu
                )
                if self._wait_llama_health(proc, port):
                    self._llama_proc = proc
                    self._llama_port = port
                    self._llama_model_path = resolved
                    self._llama_device = label
                    self._llama_last_used = time.monotonic()
                    log_app_event(
                        "llama_server_started",
                        metadata={
                            "port": port,
                            "device": label,
                            "model": model_path.name,
                        },
                    )
                    return port
                # Clean up failed attempt
                err_bytes = b""
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=3.0)
                    if proc.stderr is not None:
                        err_bytes = proc.stderr.read() or b""
                except Exception:
                    pass
                last_err = err_bytes.decode("utf-8", errors="replace").strip()[-300:]
                log_app_event(
                    "llama_server_start_attempt_failed",
                    level=30,
                    metadata={"device": label, "detail": last_err[:160]},
                )

            raise RuntimeError(
                f"Failed to start local llama-server ({last_err or 'unknown error'})."
            )

    def chat_completion(
        self,
        model_path: Path,
        messages: list[dict[str, str]],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.1,
        max_tokens: int = 2048,
        timeout_s: float = 180.0,
    ) -> str:
        port = self.ensure_llama_server(model_path)
        payload: dict[str, Any] = {
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if json_schema is not None:
            payload["response_format"] = {
                "type": "json_object",
                "schema": json_schema,
            }

        with httpx.Client(timeout=timeout_s) as client:
            resp = client.post(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                json=payload,
            )
            if resp.status_code >= 400 and json_schema is not None:
                # Older llama.cpp builds may reject `schema` inside response_format; retry plain json_object
                payload["response_format"] = {"type": "json_object"}
                resp = client.post(
                    f"http://127.0.0.1:{port}/v1/chat/completions",
                    json=payload,
                )
            if resp.status_code >= 400:
                body_snippet = (resp.text or "")[:300]
                log_app_event(
                    "llama_chat_http_error",
                    level=40,
                    metadata={"status_code": resp.status_code, "detail": body_snippet},
                )
            resp.raise_for_status()
            data = resp.json()

        with self._lock:
            self._llama_last_used = time.monotonic()

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("Local LLM returned an empty completion.")
        return str((choices[0].get("message") or {}).get("content") or "").strip()

    def _transcode_to_wav16k(self, input_path: Path, out_wav: Path, ffmpeg_bin: Path | None) -> Path:
        if ffmpeg_bin is None:
            if input_path.suffix.lower() == ".wav":
                shutil.copy2(input_path, out_wav)
                return out_wav
            raise RuntimeError(
                "ffmpeg.exe not found to convert audio format. "
                "Upload a 16kHz WAV or run fetch_binaries.ps1."
            )
        proc = subprocess.run(
            [
                str(ffmpeg_bin),
                "-y",
                "-i",
                str(input_path),
                "-ar",
                "16000",
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(out_wav),
            ],
            capture_output=True,
            text=True,
            timeout=600.0,
            creationflags=_CREATE_NO_WINDOW,
        )
        if proc.returncode != 0 or not out_wav.is_file():
            raise RuntimeError(
                f"Audio conversion failed: {(proc.stderr or '')[-250:].strip()}"
            )
        return out_wav

    def transcribe_audio_local(
        self,
        model_path: Path,
        audio_path: Path,
        *,
        language_hint: str | None = None,
    ) -> list[TranscriptSegmentIn]:
        """Run whisper-cli.exe on an ephemeral 16 kHz mono WAV and parse timestamped segments."""
        bins = self.get_binaries()
        whisper_bin = bins["whisper_cli"]
        if whisper_bin is None:
            raise RuntimeError(
                "Embedded whisper-cli.exe not found in desktop/bin/whisper/. "
                "Run fetch_binaries.ps1 or switch to Cloud Gemini."
            )
        if not model_path.is_file():
            raise RuntimeError(f"Local Whisper model not found: {model_path}")

        # Swap out llama-server on low-VRAM GPUs before GPU whisper run
        if self._needs_vram_swap():
            with self._lock:
                if self._llama_proc is not None and self._llama_proc.poll() is None:
                    log_app_event(
                        "local_runtime_vram_swap",
                        metadata={"unloaded": "llama_server", "for": "whisper_cli"},
                    )
                    self._stop_llama_locked()

        temp_dir = Path(tempfile.mkdtemp(prefix="minimote_whisper_"))
        wav_path = temp_dir / "input_16k.wav"
        out_prefix = temp_dir / "transcript"
        json_path = Path(f"{out_prefix}.json")
        lang = _normalize_whisper_lang(language_hint)
        threads = str(max(4, min(16, (os_cpu_count_safe() // 2) or 4)))

        whisper_gpu_capable = (
            (whisper_bin.parent / "ggml-vulkan.dll").is_file()
            or (whisper_bin.parent / "ggml-cuda.dll").is_file()
        )
        prefer_gpu = self._should_use_gpu() and whisper_gpu_capable
        attempts = [(prefer_gpu, "vulkan" if (prefer_gpu and (whisper_bin.parent / "ggml-vulkan.dll").is_file()) else ("gpu" if prefer_gpu else "cpu"))]
        if prefer_gpu:
            attempts.append((False, "cpu_fallback"))

        try:
            self._transcode_to_wav16k(audio_path, wav_path, bins["ffmpeg"])

            with self._lock:
                self._whisper_running = True

            last_err = ""
            for use_gpu, label in attempts:
                json_path.unlink(missing_ok=True)
                cmd = [
                    str(whisper_bin),
                    "-m",
                    str(model_path),
                    "-f",
                    str(wav_path),
                    "-l",
                    lang,
                    "-t",
                    threads,
                    "-oj",
                    "-of",
                    str(out_prefix),
                    "-np",
                ]
                if not use_gpu:
                    cmd.append("-ng")

                proc = subprocess.run(
                    cmd,
                    cwd=str(whisper_bin.parent),
                    env=_vulkan_env(use_gpu),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=1800.0,
                    creationflags=_CREATE_NO_WINDOW,
                )
                if proc.returncode == 0 and json_path.is_file():
                    with self._lock:
                        self._whisper_device = label
                        self._whisper_last_used = time.monotonic()
                    return self._parse_whisper_json(json_path)

                last_err = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-300:]
                log_app_event(
                    "whisper_cli_attempt_failed",
                    level=30,
                    metadata={"device": label, "detail": last_err[:160]},
                )

            raise RuntimeError(
                f"Local Whisper transcription failed ({last_err or 'unknown error'})."
            )
        finally:
            with self._lock:
                self._whisper_running = False
            shutil.rmtree(temp_dir, ignore_errors=True)

    @staticmethod
    def _parse_whisper_json(json_path: Path) -> list[TranscriptSegmentIn]:
        data = json.loads(json_path.read_text(encoding="utf-8", errors="replace"))
        items = data.get("transcription") or []
        segments: list[TranscriptSegmentIn] = []
        for idx, item in enumerate(items, start=1):
            text = str(item.get("text") or "").strip()
            if not text or text in ("[BLANK_AUDIO]", "[SILENCE]", "(blank audio)"):
                continue
            offsets = item.get("offsets") or {}
            start_ms = offsets.get("from")
            end_ms = offsets.get("to")
            start_sec = round(float(start_ms) / 1000.0, 2) if start_ms is not None else None
            end_sec = round(float(end_ms) / 1000.0, 2) if end_ms is not None else None
            segments.append(
                TranscriptSegmentIn(
                    segment_id=f"seg-{idx}",
                    speaker_label="Speaker 1",
                    start_sec=start_sec,
                    end_sec=end_sec,
                    text=text,
                )
            )
        return segments

    def unload_whisper_server(self) -> bool:
        with self._lock:
            was = self._whisper_srv_proc is not None and self._whisper_srv_proc.poll() is None
            self._stop_whisper_server_locked()
            return was

    def unload_all(self) -> dict[str, Any]:
        with self._lock:
            was_llama = self._llama_proc is not None and self._llama_proc.poll() is None
            was_whisper = self._whisper_srv_proc is not None and self._whisper_srv_proc.poll() is None
            self._stop_llama_locked()
            self._stop_whisper_server_locked()
            self._whisper_device = "idle"
        return {
            "unloaded": bool(was_llama or was_whisper),
            "llama_loaded": False,
            "whisper_server_loaded": False,
        }

    def shutdown_all(self) -> None:
        self._shutdown_event.set()
        self.unload_all()

    def get_status(self) -> dict[str, Any]:
        bins = self.get_binaries()
        settings = load_desktop_settings()
        idle_limit = int(settings.get("idle_unload_seconds") or 0)
        whisper_bin = bins["whisper_cli"]
        whisper_srv_bin = bins.get("whisper_server")
        whisper_gpu_capable = bool(
            (whisper_bin or whisper_srv_bin)
            and (
                (((whisper_bin or whisper_srv_bin).parent) / "ggml-vulkan.dll").is_file()  # type: ignore[union-attr]
                or (((whisper_bin or whisper_srv_bin).parent) / "ggml-cuda.dll").is_file()  # type: ignore[union-attr]
            )
        )
        with self._lock:
            llama_alive = self._llama_proc is not None and self._llama_proc.poll() is None
            wsrv_alive = self._whisper_srv_proc is not None and self._whisper_srv_proc.poll() is None
            idle_sec = int(time.monotonic() - self._llama_last_used) if llama_alive else 0
            return {
                "binaries": {
                    "llama_server": bins["llama_server"] is not None,
                    "whisper_cli": whisper_bin is not None,
                    "whisper_server": whisper_srv_bin is not None,
                    "ffmpeg": bins["ffmpeg"] is not None,
                },
                "whisper_gpu_capable": whisper_gpu_capable,
                "llama_loaded": llama_alive,
                "llama_model": Path(self._llama_model_path).name if (llama_alive and self._llama_model_path) else None,
                "llama_device": self._llama_device if llama_alive else "idle",
                "llama_idle_seconds": idle_sec,
                "whisper_server_loaded": wsrv_alive,
                "whisper_server_model": Path(self._whisper_srv_model_path).name if (wsrv_alive and self._whisper_srv_model_path) else None,
                "whisper_server_device": self._whisper_srv_device if wsrv_alive else "idle",
                "idle_unload_seconds": idle_limit,
                "whisper_running": self._whisper_running,
                "whisper_device": self._whisper_device,
            }


def os_cpu_count_safe() -> int:
    import os

    return os.cpu_count() or 4


local_runtime = LocalRuntimeManager()
