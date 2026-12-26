# ADR 0007: Standalone Windows Desktop App & Embedded Vulkan Local AI

- **Status**: Accepted
- **Date**: 2026-12-26

## Context
MiniMote originally operated as a browser-launched web app relying on the Google Gemini Cloud API (`gemini-3.5-flash` / `gemini-3.5-flash-lite`). Users needed a standalone Windows `.exe` installer that processes recordings and live calls **on-device using local CPU/GPU compute** without requiring external apps such as Ollama, while preserving full compatibility with the existing FastAPI backend, Vercel deployment, and 34-test suite.

## Decision
1. **Desktop Shell & Packaging**: Wrap the built React 19 SPA and embedded FastAPI server in **PyWebView (Edge WebView2)** packaged via **PyInstaller (`--onedir`)** inside an isolated **Python `3.12` venv** (`desktop/.venv`), distributed as a thin **Inno Setup 6** installer (`MiniMote-Setup.exe`, **134.34 MB**). Include system tray (`pystray`), Win32 single-instance mutex, `Ctrl+Shift+M` global hotkey, optional `HKCU\...\Run` auto-start, and dual-channel **WASAPI Loopback + Microphone** capture (`PyAudioWPatch`).
2. **Embedded Universal GPU Inference (No Ollama Required)**: Bundle **Vulkan `llama.cpp` (`llama-server.exe`)**, **Vulkan `whisper.cpp` (`whisper-cli.exe` + `ggml-vulkan.dll`)**, and static **`ffmpeg 9.1`**. Pin discrete GPUs over iGPUs (`--device Vulkan<N>` / `GGML_VK_VISIBLE_DEVICES=<N>`), fall back automatically to CPU on device errors, and keep **Ollama** and **Cloud Gemini** switchable via `ai_provider.py` and `ComputeSettingsModal.tsx`.
3. **Thin Installer + Hardware-Tiered Model Manager**: Detect GPU VRAM & RAM on first launch, recommend `lite` / `balanced` / `high` tiers with strong English + Telugu/Tenglish coverage, and download GGUF/ggml weights into `%LOCALAPPDATA%\MiniMote\models\` with automatic exponential-backoff retries, HTTP `Range` resume, and offline `.gguf`/`.bin` import.
4. **VRAM Hygiene, 512 MB Streaming & Long-Transcript Resilience**: Lazy-load engines on demand, auto-unload idle models after 5 minutes, swap engines on ≤ 6 GB GPUs, stream uploads up to **512 MB** via `POST /api/transcribe/upload` (1 MB chunks), run `llama-server` with `--ctx-size 16384 --flash-attn on -ctk q8_0 -ctv q8_0`, and automatically map-reduce chunk transcripts > 28,000 chars.

## Alternatives Considered
- **Requiring Ollama**: Rejected as primary engine because users wanted a self-contained `.exe` with zero external installations (kept as an optional provider in Settings).
- **Electron / Tauri**: Electron inflates installer size with bundled Chromium; Tauri requires installing Rust + MSVC Build Tools. PyWebView reuses built-in Windows Edge WebView2 cleanly.
- **CUDA-Only Runtime**: Adds ~400 MB+ to the installer and excludes AMD/Intel GPUs. Vulkan runs across NVIDIA (including RTX 5060 `NV_coopmat2`), AMD, and Intel with ~35–50 MB of binaries.
- **Official CPU-Only `whisper.cpp` Windows Zip**: Benchmarked at ~22.2 min on a 206 MB `.mp4` (0% GPU); replaced with Vulkan `whisper-cli.exe` + `ggml-vulkan.dll`.

## Consequences
- 100% private on-device transcription and grounded analysis on any Windows 10/11 PC with zero external apps.
- Dual-mode additive design keeps web/Vercel deployment and all 34 pre-existing backend tests intact (now **46/46 passing**).
- PyInstaller `console=False` requires explicit stdio initialization (`_ensure_stdio_streams()`) and `log_config=None` for `uvicorn`.
- Unsigned installer triggers a one-time Defender SmartScreen prompt on other machines until code-signed.
