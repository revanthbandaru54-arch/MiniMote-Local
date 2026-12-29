"""Google Meet autonomous silent notetaker using Playwright + installed Edge/Chrome."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable

from app.config import get_app_data_dir, get_settings, load_desktop_settings
from app.logging_config import log_app_event
from app.services import hardware_service
from app.services.agent.base import AdapterState, MeetingPlatformAdapter


def _load_selectors() -> dict[str, Any]:
    candidates = [Path(__file__).resolve().parent / "meet_selectors.json"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass) / "app" / "services" / "agent" / "meet_selectors.json")
    for p in candidates:
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {}


def _resolve_browser_channel() -> str:
    pref = str(load_desktop_settings().get("agent_browser_channel") or "auto").lower()
    browsers = hardware_service.detect_installed_browsers()
    if pref == "msedge" and browsers.get("msedge"):
        return "msedge"
    if pref == "chrome" and browsers.get("chrome"):
        return "chrome"
    if browsers.get("msedge"):
        return "msedge"
    if browsers.get("chrome"):
        return "chrome"
    raise RuntimeError(
        "Neither Microsoft Edge nor Google Chrome was found on this system."
    )


def _agent_browser_profile_dir() -> Path:
    path = get_app_data_dir() / "agent_browser"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _build_webrtc_capture_js(chunk_ms: int) -> str:
    """In-browser WebRTC remote audio track mixer + MediaRecorder slicing opus webm chunks."""
    return f"""
(() => {{
  if (window.__minimoteCaptureInstalled) return;
  window.__minimoteCaptureInstalled = true;
  const CHUNK_MS = {int(chunk_ms)};
  const trackIds = new Set();
  let audioCtx = null;
  let dest = null;
  let recorder = null;
  let chunkIndex = 0;
  let startedAt = Date.now();
  let recordingActive = false;

  function ensurePipeline() {{
    if (!audioCtx) {{
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return false;
      audioCtx = new AC();
      dest = audioCtx.createMediaStreamDestination();
    }}
    if (audioCtx.state === 'suspended') {{
      audioCtx.resume().catch(() => {{}});
    }}
    return true;
  }}

  function startRecorder() {{
    if (recordingActive || !dest || typeof MediaRecorder === 'undefined') return;
    recordingActive = true;
    startedAt = Date.now();
    const mime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
      ? 'audio/webm;codecs=opus'
      : 'audio/webm';
    function recordSlice() {{
      if (!window.__minimoteShouldRecord) return;
      try {{
        recorder = new MediaRecorder(dest.stream, {{ mimeType: mime }});
        const chunks = [];
        recorder.ondataavailable = (ev) => {{
          if (ev.data && ev.data.size > 0) chunks.push(ev.data);
        }};
        recorder.onstop = () => {{
          if (chunks.length > 0 && typeof window.__minimoteAudioChunk === 'function') {{
            const blob = new Blob(chunks, {{ type: mime }});
            const reader = new FileReader();
            const idx = chunkIndex++;
            const off = Math.max(0, (Date.now() - startedAt - CHUNK_MS) / 1000);
            reader.onloadend = () => {{
              try {{
                const res = String(reader.result || '');
                const b64 = res.includes(',') ? res.split(',')[1] : res;
                if (b64) window.__minimoteAudioChunk(b64, '.webm', idx, off);
              }} catch (_e) {{}}
            }};
            reader.readAsDataURL(blob);
          }}
          if (window.__minimoteShouldRecord) {{
            setTimeout(recordSlice, 20);
          }}
        }};
        recorder.start();
        setTimeout(() => {{
          if (recorder && recorder.state === 'recording') {{
            recorder.stop();
          }}
        }}, CHUNK_MS);
      }} catch (_e) {{
        recordingActive = false;
      }}
    }}
    window.__minimoteShouldRecord = true;
    recordSlice();
  }}

  function attachTrack(track) {{
    if (!track || track.kind !== 'audio' || trackIds.has(track.id)) return;
    if (!ensurePipeline()) return;
    trackIds.add(track.id);
    try {{
      const src = audioCtx.createMediaStreamSource(new MediaStream([track]));
      src.connect(dest);
      startRecorder();
    }} catch (_e) {{}}
  }}

  const OrigPC = window.RTCPeerConnection;
  if (OrigPC) {{
    const origAdd = OrigPC.prototype.addEventListener;
    OrigPC.prototype.addEventListener = function(type, listener, options) {{
      if (type === 'track') {{
        this.__mmTrackHooked = true;
      }}
      return origAdd.call(this, type, listener, options);
    }};
    const wrapPC = function(...args) {{
      const pc = new OrigPC(...args);
      pc.addEventListener('track', (ev) => {{
        if (ev && ev.track) attachTrack(ev.track);
      }});
      return pc;
    }};
    wrapPC.prototype = OrigPC.prototype;
    Object.setPrototypeOf(wrapPC, OrigPC);
    window.RTCPeerConnection = wrapPC;
  }}

  setInterval(() => {{
    document.querySelectorAll('audio, video').forEach((el) => {{
      const s = el.srcObject;
      if (s && typeof s.getAudioTracks === 'function') {{
        s.getAudioTracks().forEach(attachTrack);
      }}
    }});
  }}, 2000);

  window.__minimoteStopCapture = () => {{
    window.__minimoteShouldRecord = false;
    try {{
      if (recorder && recorder.state === 'recording') recorder.stop();
    }} catch (_e) {{}}
  }};
}})();
"""


_SIGNIN_LOCK = threading.Lock()
_SIGNIN_ACTIVE = False


def launch_signin_browser_async() -> dict[str, Any]:
    """Launch a visible isolated Edge/Chrome window so the user can sign in once to Google."""
    global _SIGNIN_ACTIVE
    channel = _resolve_browser_channel()
    profile_dir = _agent_browser_profile_dir()

    with _SIGNIN_LOCK:
        if _SIGNIN_ACTIVE:
            return {
                "launched": False,
                "already_open": True,
                "channel": channel,
                "profile_dir": str(profile_dir),
            }
        _SIGNIN_ACTIVE = True

    def _run_signin() -> None:
        global _SIGNIN_ACTIVE
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                ctx = pw.chromium.launch_persistent_context(
                    user_data_dir=str(profile_dir),
                    channel=channel,
                    headless=False,
                    args=["--no-first-run", "--disable-blink-features=AutomationControlled"],
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(
                    "https://accounts.google.com/ServiceLogin?continue=https://meet.google.com",
                    wait_until="domcontentloaded",
                )
                # Stay open until user closes browser window (or 15-min safety timeout)
                deadline = time.monotonic() + 900.0
                while time.monotonic() < deadline and len(ctx.pages) > 0:
                    time.sleep(1.0)
                try:
                    ctx.close()
                except Exception:
                    pass
        except Exception as exc:
            log_app_event(
                "agent_signin_browser_error",
                level=30,
                metadata={"error": f"{type(exc).__name__}: {exc}"},
            )
        finally:
            with _SIGNIN_LOCK:
                _SIGNIN_ACTIVE = False

    threading.Thread(target=_run_signin, daemon=True, name="minimote-agent-signin").start()
    return {
        "launched": True,
        "already_open": False,
        "channel": channel,
        "profile_dir": str(profile_dir),
    }


class GoogleMeetAdapter(MeetingPlatformAdapter):
    """Mode A silent notetaker adapter for Google Meet using Playwright + installed browser."""

    platform = "google_meet"

    def __init__(self) -> None:
        self._selectors = _load_selectors()
        self._leave_requested = threading.Event()
        self._context: Any = None
        self._pw: Any = None
        self._fallback_loopback: Any = None
        self._chunks_received = 0
        self._audio_source = "browser_webrtc"

    def leave(self) -> None:
        self._leave_requested.set()

    def cleanup(self) -> None:
        if self._fallback_loopback is not None:
            try:
                self._fallback_loopback.stop()
            except Exception:
                pass
            self._fallback_loopback = None
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
            self._context = None
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None

    def _page_text_lower(self, page: Any) -> str:
        try:
            return str(page.inner_text("body", timeout=2000) or "").lower()
        except Exception:
            return ""

    def _mute_mic_and_cam(self, page: Any) -> None:
        for group_key in ("mic_buttons", "cam_buttons"):
            for sel in self._selectors.get(group_key, []):
                try:
                    btn = page.locator(sel).first
                    if btn.is_visible(timeout=1200):
                        aria = str(btn.get_attribute("aria-label") or "").lower()
                        if "turn off" in aria:
                            btn.click(timeout=1500)
                        break
                except Exception:
                    continue

    def _fill_guest_name_if_present(self, page: Any, display_name: str) -> None:
        for sel in self._selectors.get("guest_name_inputs", []):
            try:
                inp = page.locator(sel).first
                if inp.is_visible(timeout=1200):
                    inp.fill(display_name, timeout=1500)
                    return
            except Exception:
                continue

    def _click_first_visible(self, page: Any, selectors: list[str], timeout_ms: int = 1500) -> bool:
        for sel in selectors:
            try:
                el = page.locator(sel).first
                if el.is_visible(timeout=timeout_ms):
                    el.click(timeout=timeout_ms)
                    return True
            except Exception:
                continue
        return False

    def _detect_participant_count(self, page: Any) -> int:
        try:
            nodes = page.locator("[data-participant-id]")
            count = nodes.count()
            if count > 0:
                return int(count)
        except Exception:
            pass
        for sel in self._selectors.get("participant_count_selectors", []):
            try:
                txt = str(page.locator(sel).first.inner_text(timeout=500) or "").strip()
                if txt.isdigit():
                    return int(txt)
            except Exception:
                continue
        return 0

    def _send_chat_disclosure(self, page: Any, message: str) -> None:
        try:
            if not self._click_first_visible(page, self._selectors.get("chat_toggle_buttons", []), 1500):
                return
            for sel in self._selectors.get("chat_inputs", []):
                inp = page.locator(sel).first
                if inp.is_visible(timeout=1500):
                    inp.fill(message, timeout=1500)
                    inp.press("Enter")
                    break
        except Exception:
            pass

    def _maybe_start_loopback_fallback(
        self,
        on_audio_chunk: Callable[[bytes, str, int, float], None],
    ) -> None:
        if self._fallback_loopback is not None:
            return
        try:
            try:
                from process_loopback import ProcessLoopbackCapture  # type: ignore[import-not-found]
            except Exception:
                from desktop.process_loopback import ProcessLoopbackCapture

            chunk_sec = int(get_settings().live_chunk_seconds or 8)

            def _on_wav(wav_bytes: bytes, idx: int, off: float) -> None:
                self._chunks_received += 1
                on_audio_chunk(wav_bytes, ".wav", idx, off)

            cap = ProcessLoopbackCapture(
                target_pid=0,
                on_chunk_wav=_on_wav,
                chunk_seconds=chunk_sec,
            )
            self._audio_source = cap.start()
            self._fallback_loopback = cap
            log_app_event("agent_audio_fallback_started", metadata={"audio_source": self._audio_source})
        except Exception as exc:
            log_app_event(
                "agent_audio_fallback_failed",
                level=30,
                metadata={"error": f"{type(exc).__name__}: {exc}"},
            )

    def join(
        self,
        meeting_url: str,
        *,
        display_name: str,
        disclosure_message: str | None,
        on_audio_chunk: Callable[[bytes, str, int, float], None],
        on_state: Callable[[AdapterState], None],
        stop_check: Callable[[], bool],
        lobby_timeout_sec: int = 600,
        empty_leave_sec: int = 180,
        max_duration_min: int = 120,
        headless: bool = False,
    ) -> AdapterState:
        self._leave_requested.clear()
        self._chunks_received = 0
        self._audio_source = "browser_webrtc"
        chunk_ms = max(3000, int(get_settings().live_chunk_seconds or 8) * 1000)

        on_state(AdapterState(state="launching", audio_source=self._audio_source))
        try:
            from playwright.sync_api import sync_playwright

            channel = _resolve_browser_channel()
            profile_dir = _agent_browser_profile_dir()
            self._pw = sync_playwright().start()
            self._context = self._pw.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                channel=channel,
                headless=headless,
                args=[
                    "--no-first-run",
                    "--use-fake-ui-for-media-stream",
                    "--use-fake-device-for-media-stream",
                    "--disable-blink-features=AutomationControlled",
                    "--mute-audio",
                ],
                permissions=[],
            )
            self._context.add_init_script(_build_webrtc_capture_js(chunk_ms))
            page = self._context.pages[0] if self._context.pages else self._context.new_page()

            def _handle_chunk(b64_data: str, ext: str, idx: int, offset_sec: float) -> None:
                try:
                    raw = base64.b64decode(b64_data)
                    if raw:
                        self._chunks_received += 1
                        on_audio_chunk(raw, ext or ".webm", int(idx), float(offset_sec))
                except Exception:
                    pass

            page.expose_function("__minimoteAudioChunk", _handle_chunk)
            on_state(AdapterState(state="joining", audio_source=self._audio_source))
            page.goto(meeting_url, wait_until="domcontentloaded", timeout=45000)
            time.sleep(3.5)

            body_text = self._page_text_lower(page)
            if any(h in body_text for h in self._selectors.get("captcha_or_block_hints", [])):
                return AdapterState(
                    state="failed",
                    audio_source=self._audio_source,
                    error_detail="Google Meet requires sign-in or blocked guest access. Click 'Sign In to Meeting Browser' first.",
                )

            self._fill_guest_name_if_present(page, display_name)
            self._mute_mic_and_cam(page)
            self._click_first_visible(page, self._selectors.get("join_buttons", []), 3000)

            # Wait through lobby or confirm entry
            in_meeting = False
            lobby_deadline = time.monotonic() + max(30, int(lobby_timeout_sec))
            on_state(AdapterState(state="in_lobby", audio_source=self._audio_source))

            while time.monotonic() < lobby_deadline:
                if self._leave_requested.is_set() or stop_check():
                    return AdapterState(state="ended", leave_reason="user_requested", audio_source=self._audio_source)

                has_leave = any(
                    self._is_visible(page, sel) for sel in self._selectors.get("leave_buttons", [])
                )
                if has_leave:
                    in_meeting = True
                    break

                txt = self._page_text_lower(page)
                if any(h in txt for h in self._selectors.get("captcha_or_block_hints", [])):
                    return AdapterState(
                        state="failed",
                        audio_source=self._audio_source,
                        error_detail="Meeting access blocked or sign-in required. Use 'Sign In to Meeting Browser'.",
                    )
                if any(h in txt for h in ("denied your request", "can't join this call")):
                    return AdapterState(
                        state="failed",
                        audio_source=self._audio_source,
                        error_detail="Host denied entry to the meeting.",
                    )
                time.sleep(2.0)

            if not in_meeting:
                return AdapterState(
                    state="ended",
                    leave_reason="lobby_timeout",
                    audio_source=self._audio_source,
                    error_detail="Host did not admit MiniMote before the lobby timeout.",
                )

            # Inside meeting -> mute double-check, optional disclosure, record
            self._mute_mic_and_cam(page)
            if disclosure_message and disclosure_message.strip():
                self._send_chat_disclosure(page, disclosure_message.strip())

            entered_at = time.monotonic()
            max_deadline = entered_at + max(5, int(max_duration_min)) * 60.0
            empty_since: float | None = None
            last_pcount = max(1, self._detect_participant_count(page))
            on_state(
                AdapterState(
                    state="recording",
                    participant_count=last_pcount,
                    audio_source=self._audio_source,
                )
            )

            while time.monotonic() < max_deadline:
                if self._leave_requested.is_set() or stop_check():
                    self._click_first_visible(page, self._selectors.get("leave_buttons", []), 1500)
                    return AdapterState(
                        state="ended",
                        participant_count=last_pcount,
                        leave_reason="user_requested",
                        audio_source=self._audio_source,
                    )

                txt = self._page_text_lower(page)
                if any(h in txt for h in self._selectors.get("ended_text_hints", [])):
                    return AdapterState(
                        state="ended",
                        participant_count=last_pcount,
                        leave_reason="meeting_ended",
                        audio_source=self._audio_source,
                    )

                # Fallback to process/system loopback if WebRTC produces no audio after 20s
                if self._chunks_received == 0 and (time.monotonic() - entered_at) >= 20.0:
                    self._maybe_start_loopback_fallback(on_audio_chunk)

                pcount = self._detect_participant_count(page)
                if pcount > 0:
                    last_pcount = pcount
                    if pcount <= 1:
                        if empty_since is None:
                            empty_since = time.monotonic()
                        elif (time.monotonic() - empty_since) >= max(15, int(empty_leave_sec)):
                            self._click_first_visible(page, self._selectors.get("leave_buttons", []), 1500)
                            return AdapterState(
                                state="ended",
                                participant_count=pcount,
                                leave_reason="empty_room_auto_leave",
                                audio_source=self._audio_source,
                            )
                    else:
                        empty_since = None

                on_state(
                    AdapterState(
                        state="recording",
                        participant_count=last_pcount,
                        audio_source=self._audio_source,
                    )
                )
                time.sleep(2.5)

            self._click_first_visible(page, self._selectors.get("leave_buttons", []), 1500)
            return AdapterState(
                state="ended",
                participant_count=last_pcount,
                leave_reason="max_duration_reached",
                audio_source=self._audio_source,
            )
        except Exception as exc:
            return AdapterState(
                state="failed",
                audio_source=self._audio_source,
                error_detail=f"{type(exc).__name__}: {exc}"[:500],
            )
        finally:
            self.cleanup()

    @staticmethod
    def _is_visible(page: Any, selector: str) -> bool:
        try:
            return bool(page.locator(selector).first.is_visible(timeout=500))
        except Exception:
            return False
