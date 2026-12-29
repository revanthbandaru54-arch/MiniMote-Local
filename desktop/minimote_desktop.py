"""Standalone Windows Desktop App shell for MiniMote (PyWebView + Tray + Hotkey + Local AI)."""

from __future__ import annotations

import argparse
import ctypes
import os
from pathlib import Path
import socket
import sys
import threading
import time
from typing import Any

# Enable desktop mode BEFORE importing backend app modules so DB/logs/settings use %LOCALAPPDATA%\MiniMote
os.environ.setdefault("MINIMOTE_DESKTOP", "1")


def _ensure_stdio_streams() -> None:
    """In PyInstaller console=False builds sys.stdout/sys.stderr are None, which crashes uvicorn logging."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    stream = None
    try:
        override = os.environ.get("MINIMOTE_DATA_DIR", "").strip()
        data_dir = (
            Path(override)
            if override
            else Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "MiniMote"
        )
        log_dir = data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        stream = open(log_dir / "desktop.log", "a", encoding="utf-8", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


_ensure_stdio_streams()

# Ensure backend/ and desktop/ are importable when run from source
if not getattr(sys, "frozen", False):
    _ROOT = Path(__file__).resolve().parents[1]
    for _p in (str(_ROOT / "backend"), str(_ROOT / "desktop")):
        if _p not in sys.path:
            sys.path.insert(0, _p)

import httpx
import uvicorn

from app.config import (
    get_app_data_dir,
    get_models_dir,
    load_desktop_settings,
    save_desktop_settings,
)
from app.launcher.hotkey_daemon import run_win32_hotkey_loop
from app.main import app as fastapi_app
from app.services.agent.orchestrator import agent_orchestrator
from app.services.local_runtime import local_runtime
from app.services.scheduler_service import scheduler_service
from startup_registry import set_start_with_windows
from wasapi_capture import DesktopCaptureManager

_MUTEX_NAME = "Local\\MiniMoteDesktopSingleton"
_ERROR_ALREADY_EXISTS = 183


def _acquire_single_instance_mutex() -> Any | None:
    if sys.platform != "win32":
        return object()
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    if not handle:
        return None
    if kernel32.GetLastError() == _ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return handle


def _pick_port(preferred: int = 8765) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return int(s.getsockname()[1])
        except OSError:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])


def _get_asset_path(filename: str) -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "assets" / filename
        if candidate.is_file():
            return candidate
    if getattr(sys, "frozen", False):
        candidate = Path(sys.executable).resolve().parent / "assets" / filename
        if candidate.is_file():
            return candidate
    return Path(__file__).resolve().parent / "assets" / filename


class DesktopBridge:
    """JS-to-Python bridge exposed as `window.pywebview.api` inside WebView2."""

    def __init__(self, get_window, show_window) -> None:
        self._get_window = get_window
        self._show_window = show_window

    def pick_model_file(self, kind: str = "llm") -> str | None:
        win = self._get_window()
        if win is None:
            return None
        import webview

        file_types = (
            ("GGUF Model Files (*.gguf)", "All files (*.*)")
            if kind == "llm"
            else ("Whisper GGML Model Files (*.bin)", "All files (*.*)")
        )
        result = win.create_file_dialog(
            webview.OPEN_DIALOG,
            allow_multiple=False,
            file_types=file_types,
        )
        if result and len(result) > 0:
            return str(result[0])
        return None

    def open_models_folder(self) -> bool:
        folder = get_models_dir()
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(folder))  # type: ignore[attr-defined]
        return True

    def set_start_with_windows(self, enabled: bool) -> bool:
        ok = set_start_with_windows(bool(enabled), sys.executable if getattr(sys, "frozen", False) else None)
        save_desktop_settings({"start_with_windows": bool(enabled)})
        return ok

    def show_window(self) -> bool:
        self._show_window()
        return True


def _make_tray_image(recording: bool = False):
    from PIL import Image, ImageDraw

    png = _get_asset_path("minimote_tray.png")
    if png.is_file():
        img = Image.open(png).convert("RGBA").resize((64, 64))
    else:
        img = Image.new("RGBA", (64, 64), (42, 28, 20, 255))
    if recording:
        draw = ImageDraw.Draw(img)
        draw.ellipse((42, 4, 60, 22), fill=(220, 50, 47, 255), outline=(255, 255, 255, 255), width=2)
    return img


def main() -> int:
    parser = argparse.ArgumentParser(description="MiniMote Desktop Application")
    parser.add_argument("--minimized", action="store_true", help="Start minimized to system tray")
    parser.add_argument("--headless-smoke", action="store_true", help="Boot server briefly without GUI (smoke test)")
    args = parser.parse_args()

    mutex = None
    if not args.headless_smoke:
        mutex = _acquire_single_instance_mutex()
        if mutex is None:
            # Already running
            return 0

    port = _pick_port(0 if args.headless_smoke else 8765)
    base_url = f"http://127.0.0.1:{port}"
    quit_requested = threading.Event()
    window_ref: list[Any] = [None]
    tray_ref: list[Any] = [None]

    def _notify_ui_sync() -> None:
        win = window_ref[0]
        if win is not None:
            try:
                win.evaluate_js(
                    "window.dispatchEvent(new CustomEvent('minimote-meetings-changed'));"
                )
            except Exception:
                pass

    def _update_tray_icon(is_recording: bool) -> None:
        icon = tray_ref[0]
        if icon is not None:
            try:
                icon.icon = _make_tray_image(recording=is_recording)
                icon.title = "MiniMote — Recording Live..." if is_recording else "MiniMote"
            except Exception:
                pass

    capture_mgr = DesktopCaptureManager(
        backend_url=base_url,
        chunk_seconds=8,
        on_session_finished=lambda _res: _notify_ui_sync(),
        on_status_change=_update_tray_icon,
    )
    fastapi_app.state.desktop_capture = capture_mgr
    fastapi_app.state.set_start_with_windows = lambda enabled: set_start_with_windows(
        bool(enabled), sys.executable if getattr(sys, "frozen", False) else None
    )

    # Start embedded uvicorn server (log_config=None avoids TTY/isatty issues in GUI builds)
    uvi_config = uvicorn.Config(
        fastapi_app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
        log_config=None,
        use_colors=False,
    )
    uvi_server = uvicorn.Server(uvi_config)
    server_thread = threading.Thread(
        target=uvi_server.run,
        daemon=True,
        name="minimote-uvicorn",
    )
    server_thread.start()

    # Wait until local FastAPI server is ready
    ready = False
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base_url}/health", timeout=1.0)
            if r.status_code == 200:
                ready = True
                break
        except Exception:
            time.sleep(0.15)
    if not ready:
        uvi_server.should_exit = True
        local_runtime.shutdown_all()
        return 1

    if args.headless_smoke:
        # Used by automated packaging verification
        print(f"READY {base_url}", flush=True)
        time.sleep(2.0)
        capture_mgr.stop_session(auto_summarize=False)
        agent_orchestrator.shutdown_all()
        scheduler_service.stop()
        local_runtime.shutdown_all()
        uvi_server.should_exit = True
        server_thread.join(timeout=5.0)
        return 0

    import pystray
    import webview

    def _show_window() -> None:
        win = window_ref[0]
        if win is not None:
            try:
                win.show()
                win.restore()
            except Exception:
                pass

    def _quit_app() -> None:
        if quit_requested.is_set():
            return
        quit_requested.set()
        try:
            capture_mgr.stop_session(auto_summarize=False)
        except Exception:
            pass
        try:
            agent_orchestrator.shutdown_all()
        except Exception:
            pass
        try:
            scheduler_service.stop()
        except Exception:
            pass
        try:
            local_runtime.shutdown_all()
        except Exception:
            pass
        uvi_server.should_exit = True
        icon = tray_ref[0]
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass
        win = window_ref[0]
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def _hotkey_worker() -> None:
        try:
            run_win32_hotkey_loop(
                "ctrl+shift+m",
                on_trigger=lambda: threading.Thread(target=capture_mgr.toggle, daemon=True).start(),
                printer=lambda _msg: None,
            )
        except Exception:
            pass

    hotkey_thread = threading.Thread(target=_hotkey_worker, daemon=True, name="minimote-hotkey")
    hotkey_thread.start()

    def _toggle_capture_source() -> None:
        cur = load_desktop_settings().get("capture_source", "mic_and_system")
        nxt = "mic_only" if cur == "mic_and_system" else "mic_and_system"
        save_desktop_settings({"capture_source": nxt})
        _notify_ui_sync()

    def _toggle_compute_mode() -> None:
        cur = load_desktop_settings().get("compute_mode", "local_embedded")
        nxt = "gemini" if cur == "local_embedded" else "local_embedded"
        save_desktop_settings({"compute_mode": nxt})
        if nxt == "gemini":
            local_runtime.unload_all()
        _notify_ui_sync()

    tray_menu = pystray.Menu(
        pystray.MenuItem("Open MiniMote", lambda _i, _m: _show_window(), default=True),
        pystray.MenuItem(
            "Start / Stop Live Capture (Ctrl+Shift+M)",
            lambda _i, _m: threading.Thread(target=capture_mgr.toggle, daemon=True).start(),
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(
            "Switch Capture (Mic+System / Mic Only)",
            lambda _i, _m: _toggle_capture_source(),
        ),
        pystray.MenuItem(
            "Switch Mode (On-Device / Cloud Gemini)",
            lambda _i, _m: _toggle_compute_mode(),
        ),
        pystray.MenuItem(
            "Unload Local AI VRAM",
            lambda _i, _m: local_runtime.unload_all(),
        ),
        pystray.MenuItem(
            "Open Models Folder",
            lambda _i, _m: os.startfile(str(get_models_dir())) if sys.platform == "win32" else None,  # type: ignore[attr-defined]
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit MiniMote", lambda _i, _m: _quit_app()),
    )
    tray_icon = pystray.Icon("MiniMote", _make_tray_image(False), "MiniMote", tray_menu)
    tray_ref[0] = tray_icon
    threading.Thread(target=tray_icon.run, daemon=True, name="minimote-tray").start()

    bridge = DesktopBridge(get_window=lambda: window_ref[0], show_window=_show_window)
    webview_storage = get_app_data_dir() / "webview"
    webview_storage.mkdir(parents=True, exist_ok=True)

    win = webview.create_window(
        title="MiniMote",
        url=f"{base_url}/?autostart=1",
        js_api=bridge,
        width=1280,
        height=840,
        min_size=(960, 640),
        background_color="#F4EFE6",
        hidden=args.minimized,
    )
    window_ref[0] = win

    def _on_closing():
        if quit_requested.is_set():
            return True
        # Minimize to system tray on window close
        try:
            win.hide()
        except Exception:
            pass
        return False

    win.events.closing += _on_closing

    try:
        webview.start(
            gui="edgechromium",
            storage_path=str(webview_storage),
            debug=False,
        )
    finally:
        _quit_app()
        server_thread.join(timeout=4.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
