"""Dual-channel Windows Mic ('You') + WASAPI Loopback ('Remote') live audio capture."""

from __future__ import annotations

from collections.abc import Callable
import io
import threading
import time
from typing import Any
import wave

import httpx


def _pcm_to_wav_bytes(
    pcm_int16_bytes: bytes,
    sample_rate: int = 16000,
    channels: int = 1,
) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_int16_bytes)
    return buf.getvalue()


def _resample_to_16k_mono(raw_bytes: bytes, src_rate: int, src_channels: int, target_rate: int = 16000) -> tuple[bytes, float]:
    """Convert int16 PCM buffer to 16 kHz mono int16 PCM bytes and return RMS energy (0..1)."""
    import numpy as np

    if not raw_bytes:
        return b"", 0.0
    samples = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32)
    if src_channels > 1:
        usable = (len(samples) // src_channels) * src_channels
        samples = samples[:usable].reshape(-1, src_channels).mean(axis=1)
    if len(samples) == 0:
        return b"", 0.0

    rms = float(np.sqrt(np.mean((samples / 32768.0) ** 2)))
    if src_rate != target_rate and len(samples) > 1:
        out_len = max(1, int(round(len(samples) * (target_rate / float(src_rate)))))
        src_x = np.linspace(0.0, 1.0, num=len(samples), endpoint=False)
        dst_x = np.linspace(0.0, 1.0, num=out_len, endpoint=False)
        samples = np.interp(dst_x, src_x, samples)

    clipped = np.clip(samples, -32768.0, 32767.0).astype(np.int16)
    return clipped.tobytes(), rms


class DesktopCaptureManager:
    """Manages toggleable live Mic + WASAPI Loopback recording & uploads labeled chunks."""

    def __init__(
        self,
        *,
        backend_url: str,
        chunk_seconds: int = 8,
        rms_threshold: float = 0.008,
        on_session_finished: Callable[[dict[str, Any] | None], None] | None = None,
        on_status_change: Callable[[bool], None] | None = None,
    ) -> None:
        self.backend_url = backend_url.rstrip("/")
        self.chunk_seconds = max(3, int(chunk_seconds))
        self.rms_threshold = rms_threshold
        self.on_session_finished = on_session_finished
        self.on_status_change = on_status_change

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._is_recording = False
        self._meeting_id: str | None = None
        self._started_at: float = 0.0
        self._capture_source: str = "mic_and_system"
        self._chunk_counter: int = 0
        self._recent_segments: list[dict[str, Any]] = []
        self._last_error: str | None = None

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            elapsed = int(time.monotonic() - self._started_at) if self._is_recording else 0
            return {
                "recording": self._is_recording,
                "meeting_id": self._meeting_id,
                "seconds": elapsed,
                "capture_source": self._capture_source,
                "recent_segments": list(self._recent_segments[-20:]),
                "last_error": self._last_error,
            }

    def start_session(
        self,
        *,
        title: str = "Desktop Live Meeting",
        capture_source: str | None = None,
    ) -> str:
        with self._lock:
            if self._is_recording and self._meeting_id:
                return self._meeting_id

        source = (capture_source or "mic_and_system").strip().lower()
        if source not in ("mic_and_system", "mic_only"):
            source = "mic_and_system"

        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                f"{self.backend_url}/api/v1/meetings",
                json={
                    "title": title.strip() or "Desktop Live Meeting",
                    "consent_confirmed": True,
                    "delete_audio_after_processing": True,
                },
            )
            resp.raise_for_status()
            meeting_id = str(resp.json()["id"])

        with self._lock:
            self._stop_event = threading.Event()
            self._meeting_id = meeting_id
            self._is_recording = True
            self._started_at = time.monotonic()
            self._capture_source = source
            self._chunk_counter = 0
            self._recent_segments = []
            self._last_error = None
            self._threads = []

            mic_thread = threading.Thread(
                target=self._capture_stream_worker,
                args=(meeting_id, "You", False),
                daemon=True,
                name="minimote-cap-mic",
            )
            self._threads.append(mic_thread)
            mic_thread.start()

            if source == "mic_and_system":
                loop_thread = threading.Thread(
                    target=self._capture_stream_worker,
                    args=(meeting_id, "Remote", True),
                    daemon=True,
                    name="minimote-cap-loopback",
                )
                self._threads.append(loop_thread)
                loop_thread.start()

        if self.on_status_change:
            try:
                self.on_status_change(True)
            except Exception:
                pass
        return meeting_id

    def _next_chunk_index(self) -> int:
        with self._lock:
            idx = self._chunk_counter
            self._chunk_counter += 1
            return idx

    def _record_error(self, message: str) -> None:
        with self._lock:
            self._last_error = message

    def _capture_stream_worker(self, meeting_id: str, speaker_label: str, loopback: bool) -> None:
        try:
            import pyaudiowpatch as pyaudio
        except ImportError:
            self._record_error("PyAudioWPatch not installed; desktop capture unavailable.")
            return

        p = pyaudio.PyAudio()
        stream = None
        try:
            if loopback:
                wasapi_info = p.get_host_api_info_by_type(pyaudio.paWASAPI)
                default_out = p.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
                device_info = None
                if not default_out.get("isLoopbackDevice", False):
                    for candidate in p.get_loopback_device_info_generator():
                        if default_out["name"] in candidate["name"]:
                            device_info = candidate
                            break
                else:
                    device_info = default_out
                if device_info is None:
                    self._record_error("No WASAPI loopback output device found.")
                    return
                src_rate = int(device_info["defaultSampleRate"])
                src_channels = max(1, int(device_info["maxInputChannels"]))
            else:
                device_info = p.get_default_input_device_info()
                src_rate = int(device_info["defaultSampleRate"])
                src_channels = max(1, min(2, int(device_info["maxInputChannels"])))

            frames_per_buffer = max(512, src_rate // 10)
            stream = p.open(
                format=pyaudio.paInt16,
                channels=src_channels,
                rate=src_rate,
                frames_per_buffer=frames_per_buffer,
                input=True,
                input_device_index=int(device_info["index"]),
            )

            buf = bytearray()
            bytes_per_chunk = src_rate * src_channels * 2 * self.chunk_seconds
            started = time.monotonic()

            while not self._stop_event.is_set():
                try:
                    data = stream.read(frames_per_buffer, exception_on_overflow=False)
                except Exception:
                    time.sleep(0.05)
                    continue
                buf.extend(data)
                if len(buf) >= bytes_per_chunk:
                    raw = bytes(buf)
                    buf.clear()
                    self._upload_if_speech(
                        meeting_id, speaker_label, raw, src_rate, src_channels, time.monotonic() - started
                    )

            # Flush trailing chunk if > 1.2s of audio remains
            if len(buf) >= int(src_rate * src_channels * 2 * 1.2):
                self._upload_if_speech(
                    meeting_id, speaker_label, bytes(buf), src_rate, src_channels, time.monotonic() - started
                )
        except Exception as exc:
            self._record_error(f"{speaker_label} capture error: {type(exc).__name__}: {exc}")
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            try:
                p.terminate()
            except Exception:
                pass

    def _upload_if_speech(
        self,
        meeting_id: str,
        speaker_label: str,
        raw_bytes: bytes,
        src_rate: int,
        src_channels: int,
        offset_sec: float,
    ) -> None:
        pcm_16k, rms = _resample_to_16k_mono(raw_bytes, src_rate, src_channels)
        if not pcm_16k or rms < self.rms_threshold:
            return
        wav_bytes = _pcm_to_wav_bytes(pcm_16k, sample_rate=16000, channels=1)
        idx = self._next_chunk_index()
        try:
            with httpx.Client(timeout=120.0) as client:
                resp = client.post(
                    f"{self.backend_url}/api/v1/meetings/{meeting_id}/stream/chunk",
                    files={"file": (f"chunk_{idx}.wav", wav_bytes, "audio/wav")},
                    data={
                        "chunk_index": str(idx),
                        "offset_sec": f"{max(0.0, offset_sec - self.chunk_seconds):.2f}",
                        "speaker_label": speaker_label,
                    },
                )
                if resp.status_code == 200:
                    segs = resp.json().get("new_segments") or []
                    if segs:
                        with self._lock:
                            self._recent_segments.extend(segs)
        except Exception as exc:
            self._record_error(f"Chunk upload failed: {type(exc).__name__}")

    def stop_session(self, *, auto_summarize: bool = True) -> dict[str, Any] | None:
        with self._lock:
            if not self._is_recording:
                return None
            meeting_id = self._meeting_id
            self._stop_event.set()
            threads = list(self._threads)
            self._threads = []
            self._is_recording = False

        for th in threads:
            th.join(timeout=12.0)

        result: dict[str, Any] = {"meeting_id": meeting_id, "summarized": False}
        if meeting_id and auto_summarize:
            try:
                with httpx.Client(timeout=180.0) as client:
                    resp = client.post(
                        f"{self.backend_url}/api/v1/meetings/{meeting_id}/summarize"
                    )
                    if resp.status_code == 200:
                        result["summarized"] = True
            except Exception as exc:
                self._record_error(f"Auto-summarize skipped: {type(exc).__name__}")

        with self._lock:
            self._meeting_id = None

        if self.on_status_change:
            try:
                self.on_status_change(False)
            except Exception:
                pass
        if self.on_session_finished:
            try:
                self.on_session_finished(result)
            except Exception:
                pass
        return result

    def toggle(self) -> str:
        if self._is_recording:
            self.stop_session(auto_summarize=True)
            return "stopped"
        from app.config import load_desktop_settings

        settings = load_desktop_settings()
        self.start_session(
            title="Live Desktop Session",
            capture_source=settings.get("capture_source", "mic_and_system"),
        )
        return "started"
