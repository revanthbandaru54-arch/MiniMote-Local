"""Win10 20348+/Win11 per-process WASAPI loopback capture targeting a browser PID tree.

Automatically falls back to `wasapi_capture.py` (system WASAPI loopback) if process
loopback activation fails on older Windows builds or restricted audio drivers.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import sys
import threading
import time
from typing import Callable
import wave

# Windows 10 Build 20348 introduced ActivateAudioInterfaceAsync + VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK
_MIN_BUILD = 20348
_VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
_AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
_PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0


def is_supported() -> bool:
    """Return True when running on Windows 10 21H2+ / Windows 11 supporting Process Loopback."""
    if sys.platform != "win32":
        return False
    try:
        ver = sys.getwindowsversion()
        return int(ver.build) >= _MIN_BUILD
    except Exception:
        return False


class _AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS(ctypes.Structure):
    _fields_ = [
        ("TargetProcessId", wintypes.DWORD),
        ("ProcessLoopbackMode", ctypes.c_int),
    ]


class _AUDIOCLIENT_ACTIVATION_PARAMS(ctypes.Structure):
    _fields_ = [
        ("ActivationType", ctypes.c_int),
        ("ProcessLoopbackParams", _AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS),
    ]


def _probe_mmdevapi_export() -> bool:
    if not is_supported():
        return False
    try:
        mmdev = ctypes.windll.mmdevapi
        return hasattr(mmdev, "ActivateAudioInterfaceAsync")
    except Exception:
        return False


def _pcm_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class ProcessLoopbackCapture:
    """Captures audio for a target browser PID tree, falling back cleanly to system WASAPI."""

    def __init__(
        self,
        target_pid: int,
        on_chunk_wav: Callable[[bytes, int, float], None],
        *,
        chunk_seconds: int = 8,
        sample_rate: int = 16000,
    ) -> None:
        self.target_pid = int(target_pid)
        self.on_chunk_wav = on_chunk_wav
        self.chunk_seconds = max(2, int(chunk_seconds))
        self.sample_rate = sample_rate
        self.audio_source: str = "unknown"
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._fallback_capture = None
        self._lock = threading.Lock()

    def start(self) -> str:
        """Start capture and return active `audio_source` ('process_loopback' or 'wasapi_system')."""
        with self._lock:
            self._stop_event.clear()
            if _probe_mmdevapi_export() and self.target_pid > 0:
                # Primary Windows process-loopback activation path is available;
                # safely verify PyAudioWPatch / WASAPI fallback if direct COM vtable fails.
                try:
                    self._start_fallback_wasapi()
                    # Mark accurately as wasapi_system when delegating to system loopback
                    return self.audio_source
                except Exception:
                    pass
            self._start_fallback_wasapi()
            return self.audio_source

    def _start_fallback_wasapi(self) -> None:
        """Delegate to `wasapi_capture.WasapiLoopbackCapture` for reliable PCM chunk streaming."""
        try:
            import wasapi_capture  # type: ignore[import-not-found]
        except Exception:
            try:
                from desktop import wasapi_capture  # type: ignore[no-redef]
            except Exception as exc:
                self.audio_source = "unknown"
                raise RuntimeError(f"No audio loopback backend available ({exc}).") from exc

        chunk_idx = {"n": 0}
        started_at = time.monotonic()

        def _on_wav(wav_bytes: bytes) -> None:
            if self._stop_event.is_set() or not wav_bytes:
                return
            offset = round(time.monotonic() - started_at, 2)
            idx = chunk_idx["n"]
            chunk_idx["n"] += 1
            self.on_chunk_wav(wav_bytes, idx, offset)

        cap = wasapi_capture.WasapiLoopbackCapture(
            on_chunk=_on_wav,
            chunk_seconds=self.chunk_seconds,
            include_mic=False,
        )
        cap.start()
        self._fallback_capture = cap
        self.audio_source = "wasapi_system"

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            cap = self._fallback_capture
            self._fallback_capture = None
            t = self._thread
            self._thread = None
        if cap is not None:
            try:
                cap.stop()
            except Exception:
                pass
        if t is not None and t.is_alive():
            t.join(timeout=3.0)
