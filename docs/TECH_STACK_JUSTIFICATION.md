# Tech Stack & Library Justification

Every tool and library in **MiniMote** was chosen intentionally for reliability, maintainability, privacy safety, rapid hackathon iteration, and production upgradeability.

## Summary Matrix

| Layer | Chosen Tool / Library | Rejected Alternatives | Primary Justification |
| :--- | :--- | :--- | :--- |
| Runtime & Env | **Python 3.14 + `uv`** | `pip` + `venv`, Node.js/TypeScript | Native AI/ML ecosystem alignment (Whisper/pyannote compatibility); `uv` resolves and installs environments 10× faster and manages local Python versions cleanly on Windows. |
| Web Framework | **FastAPI** | Flask, Django REST Framework | Automatic OpenAPI/Swagger (`/docs`), native async file uploads, strict type-driven request validation, clean dependency injection for workspace scoping & DB sessions. |
| ASGI Server | **Uvicorn** | Gunicorn (Windows incompatible), Hypercorn | First-class FastAPI server, fast startup, reliable reload mode on Windows 11 and Linux. |
| Schema & Validation | **Pydantic v2** | Marshmallow, dataclasses, raw dicts | Rust-backed validation, native JSON Schema generation for Gemini `response_schema`, `@computed_field` for `owner_display` (`"Owner: not assigned"`) and `needs_user_input`. |
| ORM & Persistence | **SQLAlchemy 2.0 + SQLite (WAL)** | Raw `sqlite3`, MongoDB, required PostgreSQL | Zero-config local SQLite for instant hackathon setup while enforcing strict relational integrity (`FOREIGN KEY` cascade) and offering a 1-line `DATABASE_URL` swap to PostgreSQL. |
| Primary LLM SDK | **`google-genai` (`gemini-4-hydrogen`)** | Legacy `google-generativeai`, raw REST calls | Official current SDK supporting structured `response_schema`, `ThinkingConfig` (`high` vs `low` thinking levels), and inline `Part.from_bytes` audio (zero remote retention). |
| HTTP Client | **`httpx`** | `requests`, `urllib` | Modern sync/async HTTP client used both for optional Whisper/pyannote/webhook adapters and FastAPI's built-in `TestClient`. |
| Multipart Uploads | **`python-multipart`** | Custom stream parser | Standard Starlette/FastAPI requirement for safe streaming `UploadFile` handling with bounded chunk reads. |
| Env Config | **`python-dotenv`** | `pydantic-settings` (extra dep), hardcoded configs | Lightweight `.env` loader paired with dynamic `get_settings()` so pytest `monkeypatch.setenv` works cleanly without cache staleness. |
| Structured Logging | **Python stdlib `logging` + JSONL formatter** | `structlog`, `loguru`, plain text logs | Zero extra dependency; guarantees custom `PrivacyRedactingFilter` scrubs transcript text, quotes, temp paths, and API keys before emitting to stdout or `logs/*.jsonl`. |
| Downstream Exporters | **Zero-dep stdlib (`csv`, `json`, RFC-5545 `.ics`) + `httpx` webhook** | `icalendar`, Celery, third-party Notion SDK | Keeps footprint minimal, produces clean standards-compliant `.ics`/CSV/Markdown/JSON payloads immediately, and avoids credential lock-in before frontend/integration setup. |
| Global Shortcut Trigger | **Win32 `RegisterHotKey` via stdlib `ctypes` + PowerShell `.lnk` installer** | `keyboard`, `pynput`, Electron | Zero extra dependencies, no admin rights required, does not hook arbitrary typing, clean `WM_HOTKEY` dispatch with `MOD_NOREPEAT`. |
| Live Audio Chunking | **Stdlib `wave` + `io.BytesIO` + FastAPI WebSocket / HTTP chunking** | Writing rolling `.wav` files to disk, Electron MediaRecorder | Keeps client audio strictly in memory; supports both persistent full-duplex `WS /stream` and simple `POST /stream/chunk`; optional `sounddevice` + `numpy` lazy-loaded only for live mic capture. |
| Frontend Web Console | **Vite + React 19 + TypeScript + Custom CSS Tokens + `lucide-react`** | Next.js, Tailwind/MUI/Chakra SaaS kits | Zero-bloat SPA wired directly to FastAPI OpenAPI contracts; pure CSS tokens give exact control over Nothing-inspired 1px hairlines, dot-matrix micro-textures, signal-red restraint, and crisp light/dark switching. |
| Test Framework | **`pytest`** | `unittest` | Expressive fixtures (`tmp_path`, `monkeypatch`), clean offline mocking of LLM/ASR calls, crisp failure diffs. |
| Desktop Shell & Packaging | **PyWebView (Edge WebView2) + PyInstaller (`--onedir`) + Inno Setup 6** | Electron (~180 MB Chromium), Tauri (requires Rust + MSVC Build Tools), PyQt/QtWebEngine | Native lightweight Windows shell using built-in Edge WebView2, seamless bundling of FastAPI + React + native AI DLLs + Win32 hotkey/tray, per-user installer (`PrivilegesRequired=lowest`) with clean uninstall. |
| Desktop Build Python | **Isolated `desktop/.venv` (CPython `3.12.13` via `uv`)** | Upgrading/forcing Python 3.14 for native desktop wheels | Keeps `backend/.venv` (Python `3.14.6`) untouched while guaranteeing prebuilt Windows wheels for `pythonnet`, `pywebview`, `PyAudioWPatch`, and `PyInstaller`. |
| Embedded On-Device LLM | **`llama.cpp` Vulkan (`llama-server.exe`)** + optional Ollama / Gemini switch | Requiring Ollama, `llama-cpp-python` C++ compilation, CUDA-only ~400 MB bundle | Zero external apps required; universal Vulkan acceleration across NVIDIA RTX 50-series, AMD Radeon, and Intel GPUs with automatic CPU fallback and strict JSON schema grammar sampling (`--flash-attn on -ctk q8_0 -ctv q8_0 --ctx-size 16384`). |
| Embedded On-Device ASR | **Vulkan `whisper.cpp` (`whisper-cli.exe` + `ggml-vulkan.dll`) + static `ffmpeg 9.1`** | Official CPU OpenBLAS build (0% GPU), `faster-whisper` CUDA-only, Web Speech API (broken in WebView2) | Real GPU acceleration (`NV_coopmat2` tensor cores on RTX 5060 — ~2.5× faster than real time on `large-v3-turbo-q5_0` vs 22 min CPU on a 206 MB `.mp4`), pinned to discrete GPU via `GGML_VK_VISIBLE_DEVICES`. |
| Dual-Channel Call Capture | **`PyAudioWPatch` WASAPI Loopback (`Remote`) + Mic (`You`)** | Virtual audio cables (VB-Cable), cloud meeting bots | Zero extra drivers or meeting bots; captures Zoom/Teams/Meet speaker output and microphone simultaneously with RMS silence gating and deterministic `You` / `Remote` speaker tags. |
| Large Media Upload (512 MB) | **Streaming Multipart (`POST /api/transcribe/upload`, 1 MB chunks)** | Base64 JSON (`POST /api/transcribe`) | Avoids ~33% base64 bloat and multi-GB RAM spikes when processing 200–512 MB meeting recordings; deletes ephemeral temp files unconditionally in `finally`. |
| VRAM & Long-Context Management | **Lazy Load + 5-min Idle Watchdog + ≤ 6 GB Swap Guard + Chunked Map-Reduce** | Keeping both Whisper & LLM resident 24/7, truncating transcripts at 8K tokens | Keeps Zoom/Chrome responsive on 4–8 GB laptops, prevents HTTP 400/502 context-overflow errors on 500+ segment transcripts, and guarantees zero orphaned child processes on exit. |
| Autonomous Meeting Browser (v2.0) | **Playwright + Installed Microsoft Edge / Chrome (`channel="msedge"`)** | Deprecated Google Meet Media API v2 (shutdown Jan 2027), bundled Chromium (+200 MB) | Zero extra browser bloat, persistent isolated profile (`%LOCALAPPDATA%\MiniMote\agent_browser`), supports both 1-click sign-in and guest join while respecting lobbies/CAPTCHAs. |
| Live Call Audio Isolation (v2.0) | **In-Browser WebRTC Track Mixer + `whisper-server.exe` (Vulkan) + Process Loopback Fallback** | System-wide WASAPI alone (bleeds notifications/music), spawning `whisper-cli.exe` per 8s chunk | 100% isolated meeting audio even with muted speakers; persistent Vulkan `whisper-server.exe` eliminates per-chunk model reload overhead. |
| Secrets & Schema Migrations (v2.0) | **Windows DPAPI (`crypt32.dll`) Vault (`vault.bin`) + Idempotent Alembic** | Plaintext `settings.json` / `localStorage`, SQLCipher (C build toolchain required) | OS user-bound encryption for API keys, OAuth refresh tokens, `.ics` URLs, and passcodes with zero extra native deps; safe v1 → v2 SQLite upgrades preserving existing meetings. |
| Hybrid Multi-Provider Router (v2.0) | **Task-Granular Adapters (Local Vulkan / Ollama / Gemini / OpenAI / Groq / Cerebras)** | Hardcoded single vendor | Lets users optimize privacy, latency, and USD cost (30m/60m/120m estimates) independently for ASR vs LLM behind a hard Local-Only Privacy Lock & explicit `CloudConsentGrant` gate. |
| Calendar Sync & Scheduler (v2.0) | **SQLite-Backed Scheduler + `.ics` (`python-dateutil` RRULE) + Google OAuth2 PKCE** | Cloud cron backend, requiring Google Cloud Console setup for every user | Works offline-first on Windows with Win32 `SetThreadExecutionState` sleep guard and crash recovery; `.ics` requires zero OAuth setup. |

---

## Detailed Rationale & Trade-Offs

### 1. Python 3.14 + `uv`
- **Why**: Python is the canonical ecosystem for ASR (`faster-whisper`), diarization (`pyannote.audio`), and Gemini SDK integrations. On this Windows machine, `uv` avoids the broken Windows Store `python.exe` stub and creates reproducible virtual environments in milliseconds.
- **Trade-off**: Some bleeding-edge C-extension ML wheels lag on Python 3.14; therefore heavy optional ML deps (`faster-whisper`, `pyannote.audio`) are isolated behind HTTP provider interfaces rather than bundled into `backend/requirements.txt`.

### 2. FastAPI + Pydantic v2
- **Why**: Because there is **no frontend yet**, OpenAPI (`/docs`) serves as the live interactive contract for reviewers and future UI developers. Pydantic v2 enforces locked JSON contracts at API boundaries and feeds `response_schema` directly to Gemini.
- **Trade-off**: Requires explicit schema maintenance when fields evolve, which pays off by eliminating runtime shape drift.

### 3. SQLAlchemy 2.0 + SQLite (WAL mode)
- **Why**: Modeling immutable transcript revisions, speaker participants, summary versions, draft/confirmed tasks, task audit trails, and privacy compliance events requires genuine relational foreign keys and cascading deletes (especially for `DELETE /api/v1/meetings/{id}` purge semantics). SQLite with `WAL` mode gives zero-config local reliability while keeping `DATABASE_URL` portable to PostgreSQL.
- **Trade-off**: SQLite allows a single writer at a time—completely sufficient for hackathon/local API workloads; swapping to PostgreSQL handles multi-node production concurrency.

### 4. `google-genai` + `gemini-4-hydrogen` (with Thinking Levels)
- **Why**: `gemini-4-hydrogen` excels at multilingual/code-mixed comprehension (Telugu + English / Tenglish) and careful reasoning under strict anti-hallucination rules. Separating thinking levels lets the system allocate deep reasoning (`high`) to extraction/grounding and low latency (`low`) to fast classification/triage.
- **Rejected**: Legacy `google-generativeai` SDK (deprecated), unguided free-text prompting (prone to hallucinated tasks/owners).
- **Trade-off**: Higher thinking levels add latency on extraction; mitigated via configurable `GEMINI_THINKING_EXTRACTION` env var and exponential-backoff retries.

### 5. Privacy-Redacted Stdlib JSONL Logging
- **Why**: Meeting transcripts are highly confidential. Standard access/debug loggers routinely dump request payloads or tracebacks containing raw transcript snippets or temp audio filenames. Our custom `PrivacyRedactingFilter` strips sensitive keys and `minimote_audio_*` paths at the logging layer before anything reaches disk (`logs/app.jsonl`, `logs/audit.jsonl`) or stdout.
- **Trade-off**: Debugging a specific hallucination requires inspecting database records or reproducing with sample fixtures rather than grepping raw logs—an intentional privacy-by-design trade-off.

### 6. PyWebView (Edge WebView2) + PyInstaller (`--onedir`) + Inno Setup 6
- **Why**: Ships the existing React 19 SPA and FastAPI backend as a native Windows desktop app (`MiniMote-Setup.exe`, **134.34 MB**) using the Edge WebView2 runtime already present on Windows 10/11—no bundled Chromium bloat and no Rust/MSVC toolchain prerequisite.
- **Trade-off**: PyInstaller `console=False` sets `sys.stdout`/`sys.stderr` to `None`, so `minimote_desktop.py` explicitly initializes file-backed stdio streams before booting `uvicorn` (`log_config=None`). Also unsigned installers show a one-time SmartScreen prompt until Authenticode-signed.

### 7. Universal Vulkan `llama.cpp` + `whisper.cpp` (with Discrete GPU Pinning)
- **Why**: Vulkan runs natively on NVIDIA RTX 50-series (including `NV_coopmat2` tensor cores on RTX 5060), AMD Radeon, and Intel GPUs without distributing a ~400 MB CUDA Toolkit. Because dual-GPU laptops enumerate iGPUs as `Vulkan0` and discrete GPUs as `Vulkan1`, `hardware_service.py` ranks discrete GPUs first and `local_runtime.py` passes `--device Vulkan<N>` (`llama-server`) and `GGML_VK_VISIBLE_DEVICES=<N>` (`whisper-cli`).
- **Rejected**: Official `ggml-org/whisper.cpp` Windows zips (ship OpenBLAS CPU only, taking 22.2 min on a 206 MB `.mp4`); requiring Ollama (adds external setup friction for end users).
- **Trade-off**: Community-built Windows Vulkan Whisper binaries (`jerryshell/whisper.cpp-windows-vulkan-bin`) are used because upstream lacks a prebuilt Vulkan Windows zip; `fetch_binaries.ps1` falls back automatically to official BLAS/CPU if unavailable.

### 8. 512 MB Streaming Uploads, 16K Flash-Attn Context & Chunked Summarization
- **Why**: Base64-encoding a 206–512 MB `.mp4` over JSON exhausts RAM, and a 543-segment transcript overflows an 8,192-token window (HTTP 400 -> 502). Streaming 1 MB multipart chunks (`POST /api/transcribe/upload`) keeps memory flat; `--ctx-size 16384 --flash-attn on -ctk q8_0 -ctv q8_0` handles medium meetings at **90% RTX 5060 GPU utilization**, and map-reduce chunking (`> 28,000` chars) handles arbitrarily long meetings cleanly.
- **Trade-off**: Chunked analysis makes multiple sequential LLM passes on hour-long transcripts (~61.7s cold-start on 550 segments on RTX 5060), keeping extraction grounded and VRAM bounded below 8 GB.
