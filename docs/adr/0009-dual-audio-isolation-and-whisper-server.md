# ADR-0009: Dual Audio Isolation & Persistent Vulkan `whisper-server.exe`

- **Status**: Accepted (2026-12-29)
- **Context**: System-wide WASAPI loopback captures notifications, music, and browser tabs alongside meeting audio. Additionally, spawning `whisper-cli.exe` per 8-second live chunk reloads model weights on every chunk, adding latency and GPU churn.
- **Decision**:
  1. Primary audio capture injects a WebRTC `MediaStreamTrack` mixer inside the Playwright Meet page, slicing opus `.webm` chunks every 8 seconds — 100% isolated from desktop audio and functional even when the user's speakers are muted.
  2. Automatic fallback uses `desktop/process_loopback.py` (Windows 10 Build 20348+ / Win11 Process Loopback check) delegating cleanly to `wasapi_capture.py` if WebRTC produces no audio after 20s.
  3. Retain **both** `whisper-cli.exe` (512 MB file batch uploads) and **`whisper-server.exe`** (persistent Vulkan loopback daemon for live chunks) from `jerryshell/whisper.cpp-windows-vulkan-bin`. On ≤10 GB VRAM GPUs, unload the 7B LLM during live calls and close the browser + unload `whisper-server.exe` BEFORE loading the 7B LLM for post-call summarization.
- **Consequences**: Low-latency real-time transcription with clean RTX 5060 VRAM separation (`GGML_VK_VISIBLE_DEVICES=1`) and zero audio bleed from other apps.
