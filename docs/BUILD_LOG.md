# MiniMote Build Log

Chronological engineering log documenting setup, design milestones, library justifications, and verification runs.

## 2026-12-22 — Architecture Alignment & Scaffold
- Reviewed `masterpmt.md` (`IGNITE 2026 — Problem Statement 10`, backend-only web application, `gemini-4-hydrogen`).
- Confirmed design decisions with user via structured interview:
  - Runtime: Python 3.14 + FastAPI + Pydantic v2 + `google-genai` (managed with `uv`).
  - Persistence: SQLAlchemy 2.0 ORM over zero-config SQLite (`WAL` + `FOREIGN KEY` pragmas), portable to PostgreSQL via `DATABASE_URL`.
  - Access control: Header-based workspace/user scoping (`X-Workspace-Id`, `X-User-Id`) + optional `API_KEY` / Bearer auth.
  - Audio ASR & diarization: Pluggable provider interface defaulting to Gemini inline audio (`Part.from_bytes`, zero remote retention), with optional Whisper/pyannote HTTP adapters and immediate `finally` deletion.
  - Ambiguity & auditability: `owner=None` (`owner_display="Owner: not assigned"`), `deadline=None`, `needs_owner_input` / `needs_deadline_input`, immutable `ai_draft_snapshot_json`, and `task_audit_events`.
  - Revisioning: Immutable `transcript_revisions` and `summary_versions`; re-summarization preserves confirmed tasks and supersedes unconfirmed draft tasks.
  - Downstream exporters: `todo_json`, `markdown`, `csv`, `ical`, and `webhook` (dry-run supported).
- Created root config (`.gitignore`, `.env.example`, `README.md`), documentation suite (`docs/ARCHITECTURE.md`, `docs/TECH_STACK_JUSTIFICATION.md`, `docs/adr/0001..0004`), and sample fixtures (`samples/tenglish_meeting.json`, `samples/ambiguous_meeting.json`, `samples/ami_corpus_sample.txt`).

## 2026-12-22 — Global Shortcut Trigger & Live Meeting Streaming Added
- Added dual-mode transcription support per follow-up request:
  - **Live meeting mode**: `backend/app/services/live_stream_service.py`, `backend/app/routes/stream.py` (`WS /api/v1/meetings/{id}/stream` + `POST /api/v1/meetings/{id}/stream/chunk`), ephemeral chunk cleanup in `finally`, sequential segment accumulation into immutable `TranscriptRevision` (`source_type="live_stream"`).
  - **Recorded meeting mode**: `POST /api/v1/meetings/{id}/audio` and CLI `python -m app.launcher.cli record`.
  - **Global shortcut trigger**: `backend/app/launcher/hotkey_daemon.py` (Win32 `RegisterHotKey` via stdlib `ctypes`, zero extra deps), `backend/app/launcher/audio_capture.py` (in-memory WAV chunking via stdlib `wave` + optional `sounddevice`), `backend/app/launcher/cli.py`, and `scripts/install_shortcut.ps1`.
- Documented rationale in `docs/adr/0005-win32-hotkey-and-live-streaming.md` and updated `docs/ARCHITECTURE.md`, `docs/TECH_STACK_JUSTIFICATION.md`, and `README.md`.

## 2026-12-22 — Environment & Verification Results
- **Virtual environment**: `backend/.venv` (CPython `3.14.6` via `uv 0.11.23`).
- **Key installed versions** (46 packages total):
  - `fastapi==0.168.4`
  - `uvicorn==0.58.0`
  - `pydantic==2.14.4`
  - `sqlalchemy==2.1.10`
  - `google-genai==3.12.0`
  - `httpx==0.29.0`
  - `pytest==9.2.0`
  - `python-dotenv==1.2.4`
  - `python-multipart==0.0.37`
- **SDK symbol check (`google-genai==3.12.0`)**:
  - `genai.Client`: `True`
  - `types.GenerateContentConfig.thinking_config`: present
  - `types.ThinkingConfig` fields: `['include_thoughts', 'thinking_budget', 'thinking_level']`
  - `types.ThinkingLevel` enum: `['THINKING_LEVEL_UNSPECIFIED', 'MINIMAL', 'LOW', 'MEDIUM', 'HIGH', 'XHIGH']`
  - `types.Part.from_bytes`: `True`
- **Offline pytest suite**: **`19 passed in 2.85s`** across 5 modules:
  - `test_ingestion_and_revisions.py` (4 passed)
  - `test_live_stream_and_launcher.py` (4 passed)
  - `test_privacy_and_audio.py` (4 passed)
  - `test_summarization_and_grounding.py` (5 passed)
  - `test_task_review_and_exports.py` (2 passed)
- **Live Uvicorn smoke check**:
  - `GET /health` -> `200 OK` (`{"status":"ok","model":"gemini-4-hydrogen","live_streaming":true}`)
  - `GET /openapi.json` -> `200 OK` (**19 HTTP routes** registered + `WS /api/v1/meetings/{meeting_id}/stream`)
  - Verified structured JSONL startup/request logs emitted without PII or raw bodies.

## 2026-12-22 — Nothing-Inspired Industrial Frontend & Backend Contract Sync
- **Backend enhancements**:
  - Added `.ogg` (`audio/ogg`) support to `ALLOWED_AUDIO_MIME` in `meeting_service.py` and `live_stream_service.py`.
  - Added `GET /api/v1/meetings/{meeting_id}/privacy-audit` returning non-PII `PrivacyAuditEventOut` rows (retained after meeting purge).
  - Updated `test_privacy_and_audio.py` with `test_ogg_upload_and_privacy_audit_endpoint`.
- **Frontend console (`frontend/`)**:
  - Built Vite + React 19 + TypeScript (strict) SPA with custom Nothing-inspired industrial CSS tokens (`tokens.css`, `global.css`), light mode default (`#F7F7F7`/`#FFFFFF`) + toggleable dark mode (`#0A0A0A`/`#141414`), 1px hairlines, subtle dot-matrix textures, LED status dots, tabular `JetBrains Mono`, and restrained signal red (`#D71921`/`#E11D2A`).
  - Wired typed API client (`src/api/client.ts`) across all 20 REST endpoints + 3 ingestion modes (Transcript with `en+te` hint & sample presets, Audio Upload with purge status, Live Mic `MediaRecorder` streaming 8s chunks + `Ctrl+Shift+M` shortcut), Pre-Summary Transcript Editor (revisions + global speaker rename + evidence jump highlight), Grounded Summary & Draft Task Verification Console (conditional gate, ambiguity flags, immutable AI draft audit diff modal, 5 export adapters), and Privacy & Audit Drawer.
  - Added `docs/FRONTEND_DESIGN_SYSTEM.md`, `docs/adr/0006-nothing-industrial-frontend-architecture.md`, and updated `docs/TECH_STACK_JUSTIFICATION.md` & `README.md`.
- **Full-Stack Verification Results**:
  - Frontend build (`npm.cmd run build` — `tsc --noEmit && vite build`): **0 errors**, built in **5.02s** (`index.html` 1.43 kB, CSS 13.04 kB, JS 278.61 kB).
  - Backend `pytest`: **`20 passed in 2.98s`** (all 5 modules including `.ogg` and `/privacy-audit`).
  - Full-stack smoke check:
    - Backend `/health` -> `{"status":"ok","model":"gemini-4-hydrogen","live_streaming":true}`
    - Backend `/openapi.json` -> `HAS_PRIVACY_AUDIT_ROUTE: True`
    - Frontend preview (`http://127.0.0.1:4173/`) -> `HTTP 200`, `1428` bytes, `id="root"` present.

## 2026-12-22 — Single-URL Browser App, Zero-Key Live Speech, & Error Diagnosis Fix
- **Root causes diagnosed from `backend/logs/app.jsonl`**:
  1. `.env` still held placeholder `GEMINI_API_KEY=your_gemini_api_key_here`, causing Google `ClientError` (`HTTP 502` on live chunks).
  2. FastAPI (`:8000`) did not serve `frontend/dist`, requiring two terminals (`:8000` + `:5173`), and the shortcut launched a console daemon rather than opening the browser.
- **Fixes implemented**:
  - `backend/app/main.py`: explicitly loads repo-root `.env` and serves `frontend/dist` directly at `http://127.0.0.1:8000/` (SPA fallback + `/assets` mount).
  - `backend/app/config.py`, `security.py`, `routes/health.py`, `gemini_service.py`: detects placeholder keys (`gemini_configured: false`), returns clear `HTTP 503` guidance instead of opaque `502`, supports safe `X-Gemini-Api-Key` / `X-Gemini-Model` overrides (redacted from logs), and adds explicit `offline_demo=true` heuristic grounded extraction (`offline-heuristic-demo`).
  - `frontend/src/components/SettingsModal.tsx` & `HeaderBar.tsx`: in-browser `API CONFIG` modal (`sessionStorage` key/model override + Offline Demo toggle).
  - `frontend/src/components/ConsentIngestionPanel.tsx` & `App.tsx`: added **Browser Speech API** default live engine (`en-IN` / `te-IN` / `en-US`) working zero-key in Chrome/Edge alongside **Backend Audio Chunks**.
  - `scripts/launch_minimote.ps1` & `scripts/install_shortcut.ps1`: one-click launcher starts FastAPI if stopped and opens `http://127.0.0.1:8000` in the default browser (`CTRL+ALT+M`).
- **Verification**:
  - Frontend build (`npm.cmd run build`): **0 errors**, built in **6.33s**.
  - Backend `pytest`: **`24 passed in 3.50s`** (added `test_spa_and_offline_mode.py`).
  - Single-URL Uvicorn smoke check: `GET /health` `200 OK` (`gemini_configured: false`), `GET /` `200 OK`.

## 2026-12-22 — Live `.env` Pickup, 404 Model Fallback, & Full E2E Debugging Pass
- **Backend improvements**:
  - `backend/app/config.py`: replaced eager `load_dotenv` caching with live `dotenv_values` fallback (`os.environ` wins for tests; editing `.env` takes effect immediately without restarting Uvicorn).
  - `backend/app/services/gemini_service.py`: added automatic 404 fallback (`gemini-4-hydrogen` -> `GEMINI_FALLBACK_MODEL=gemini-2.5-flash`) for both summarization and audio transcription, returning the actual model used.
- **Frontend polish**:
  - `frontend/src/App.tsx`: auto-enables Local Demo Mode when no API key is set on first visit (eliminating red error banners out of the box), wraps all task/privacy actions in `try/catch/finally`.
  - `frontend/src/components/ConsentIngestionPanel.tsx` & `SettingsModal.tsx`: resets consent switch when switching sessions, shows clear audio-tab guidance when unconfigured, adds `CLEAR KEY` and API-key link hint.
- **Launcher**: Added `-Restart` switch to `scripts/launch_minimote.ps1` to cleanly restart any existing server on port `8000`.
- **Verification**:
  - Frontend build (`npm.cmd run build`): **0 errors**, built in **6.27s** (`assets/index-Ca-8kgyO.js`, `assets/index-3gBL5Gbj.css`).
  - Backend `pytest`: **`26 passed in 30.33s`** (including `test_gemini_404_falls_back_to_gemini_2_5_flash` and `test_audio_upload_with_placeholder_key_returns_clear_503`).
  - Live HTTP E2E debugging pass against Uvicorn on `:8000`: **all checks passed** (`/health`, `/` + both built JS/CSS assets, `POST /meetings`, `POST /transcript`, `PATCH /segments/seg-1`, `PATCH /speakers/rename`, placeholder-key `503`, `offline_demo` summarize, `confirm`, `audit`, `markdown`/`ical`/`todo_json` exports, `privacy-audit`, `DELETE /meetings/{id}` purge).

## 2026-12-22 — Default Model Switched to Gemini 3.8 Live (`gemini-3.8-live`)
- Updated `GEMINI_MODEL` and `GEMINI_AUDIO_MODEL` to `gemini-3.8-live` in `.env`, `.env.example`, and `backend/app/config.py` (keeping `GEMINI_FALLBACK_MODEL=gemini-2.5-flash` and leaving `GEMINI_API_KEY` untouched).
- Updated `backend/app/services/meeting_service.py` to record the active `meta["model_name"]` on `ai_draft_created` audit events instead of a hardcoded model string.
- Updated `backend/app/main.py`, `backend/app/launcher/cli.py`, `frontend/src/App.tsx`, `frontend/src/components/SettingsModal.tsx` (added `gemini-3.8-live` quick-pick), and `frontend/src/components/SummaryAndTasksConsole.tsx`.
- Updated `backend/tests/conftest.py` and `backend/tests/test_spa_and_offline_mode.py` (`gemini-3.8-live` -> `gemini-2.5-flash` 404 fallback test).
- **Verification**: Frontend build **0 errors** (`5.19s`, `assets/index-D0Q8znBJ.js`), backend `pytest` **`26 passed in 23.51s`**.

## 2026-12-22 — Adopted Exact Uploaded MeetMind Frontend & Design Language
- Replaced `frontend/src/` with the exact uploaded MeetMind files (`LandingView`, `DashboardView`, `AnalyzeView`, `MeetingDetailView`, `TasksView`, `DecisionMemoryView`, `PrivacyModal`, `TopNav`, `Icons`, `samples`, `meetingLogic`, `storage`) and Warm Espresso (`#2A1C14`) / Cream (`#F4EFE6`) / Terracotta (`#A63A2B`) / `DotGothic16` + `DM Sans` + `IBM Plex Mono` + `Noto Sans Telugu` design system (`index.css`, Tailwind CSS v4).
- Deleted unused Google Drive/Firebase/AI-Studio export files (`DriveExportView.tsx`, `src/services/googleAuth.ts`, `src/services/googleDrive.ts`, `src/utils/downloadFrontendZip.ts`) and removed unused npm packages (`express`, `firebase`, `jszip`, `tsx`, `@google/genai`, `dotenv`).
- Added `backend/app/routes/meetmind_compat.py` (`/api/health`, `/api/analyze`, `/api/transcribe`, `/api/followup`) without modifying or disturbing any existing `/api/v1/*` routes, SQLite schema, live streaming routes, or Windows launcher.
- Wired `sessionStorage` Gemini API key/model override (`gemini-3.8-live` / `gemini-2.5-flash`) cleanly inside `PrivacyModal.tsx` and attached optional `X-Gemini-Api-Key` / `X-Gemini-Model` headers on `/api/analyze`, `/api/transcribe`, and `/api/followup`. Added `Ctrl+Shift+M` shortcut to open `AnalyzeView`.
- **Verification**:
  - `npm.cmd install`: 0 vulnerabilities.
  - `npm.cmd run build` (`tsc --noEmit && vite build`): **0 errors**, built in **5.50s** (`dist/assets/index-Co3Iw_H-.css` 43.60 kB, `dist/assets/index-ANJigmrz.js` 364.82 kB).
  - Backend `pytest`: **30 passed** across 7 modules (29 in full run + updated `test_spa_root_serves_built_frontend` -> `6 passed in 6.03s` in `test_spa_and_offline_mode.py`).

## 2026-12-22 — Rebrand to Minimote, Sessions Archive, Google Calendar Auto-Sync, & Relation Live Mic
- Rebranded `MeetMind` / `MEETMIND (AI)` to **`Minimote`** / **`MINIMOTE`** across `index.html`, `TopNav.tsx`, `LandingView.tsx`, `samples.ts`, `meetingLogic.ts`, `meetingLogic.test.ts`, `TasksView.tsx` (`minimote-tasks.csv`), and `storage.ts` (`minimote_meetings_v1` with legacy fallback).
- Upgraded `DecisionMemoryView.tsx` into **`SESSIONS`** (renamed nav item & header, added searchable **Previous Sessions** archive card list above the Decision Register & Open Proposals).
- Added **Google Calendar link & auto-sync** (`src/utils/googleCalendar.ts`, `src/components/GoogleCalendarModal.tsx`, buttons in `TasksView.tsx` and `MeetingDetailView.tsx`, per-task quick-add Calendar links, optional OAuth Bearer API push + Quick-Link/`.ics` fallback, auto-sync toggle triggered on task approval/update in `App.tsx`).
- Added bottom-right tablet/pill-shaped **`Relation`** live microphone button (`src/components/RelationMicWidget.tsx`) using Browser Web Speech API (`en-IN` / `te-IN` / `en-US`) — NOT a chatbot, pure live voice transcription strip with pulsing indicator.
- Pressing **`Enter`** during live recording (both in `Relation` and in `AnalyzeView`'s own live recorder) stops the mic cleanly, flushes any interim text, and automatically opens the **Transcript Editor** (`inputTab='text'`, `editorMode='lines'`) populated with the captured transcript.

## 2026-12-29 — MiniMote v2.0.0: Autonomous Meeting Agent (Mode A MVP) & Hybrid AI Infrastructure (Stages 1–7)
- **Stage 1 — Alembic Migrations & Windows DPAPI Vault**:
  - Installed `alembic==1.20.1`, `python-dateutil==4.0.0`, and `playwright==1.66.1` into both `backend/.venv` (Python 3.14.6) and `desktop/.venv` (Python 3.12.13).
  - Added 6 new SQLAlchemy models (`calendar_connections`, `scheduled_meetings`, `agent_sessions`, `briefing_docs`, `cloud_consent_grants`, `hardware_benchmarks`) + nullable `summary_versions.intelligence_json`.
  - Created idempotent Alembic migration `backend/alembic/versions/0001_v2_agent_and_infra.py` + safe startup `_ensure_v2_columns` in `database.py`.
  - Implemented `backend/app/services/secret_vault.py` using Win32 DPAPI (`crypt32.dll!CryptProtectData` / `CryptUnprotectData`) persisting encrypted secrets to `%LOCALAPPDATA%\MiniMote\vault.bin`.
  - Expanded `SENSITIVE_KEYS` in `logging_config.py` for OpenAI, Groq, Cerebras, OAuth tokens, cookies, `.ics` URLs, and meeting passcodes.
- **Stage 2 — Hardware Assessment, Recommendation Engine, Multi-Provider Hybrid Router & Consent Gate**:
  - Enhanced `hardware_service.py` (free disk GB, AVX2, `estimate_model_vram_mb`, Edge/Chrome detection) and added `resource_monitor.py` (live CPU/RAM/VRAM telemetry & local-only load-shedding advice).
  - Added `recommendation_engine.py` (Tiers 1–6, 4 profiles: `economy`, `balanced`, `performance`, `privacy_first`, VRAM fit badges, verified 2026 30m/60m/120m USD cost estimates, explainable rationale).
  - Added `cloud_providers.py` (unified OpenAI-compatible adapters for OpenAI, Groq, Cerebras + Gemini vault lookup) and upgraded `ai_provider.py` with task-granular Hybrid routing (`asr_provider` × `llm_provider`), master **Local-Only Privacy Lock** kill-switch (`PrivacyLockError`), and `CloudConsentGrant` enforcement (`CloudConsentRequiredError`).
  - Mounted `/api/infra/*` router in `backend/app/main.py` (bumped FastAPI version to `2.0.0`).
- **Stage 3 — Persistent Scheduler & Calendar Sync**:
  - Added `calendar_sync_service.py` (RFC 5545 `.ics` unfolding + `RRULE` expansion + Google Meet/Zoom/Teams URL extraction + Google Calendar OAuth2 PKCE loopback flow).
  - Added `scheduler_service.py` (15s SQLite-backed tick, startup crash recovery for orphaned sessions/missed schedules, Win32 `SetThreadExecutionState` sleep guard, thread-safe WebSocket `SessionEventBus`).
  - Mounted `/api/agent/*` router (schedules CRUD with DPAPI passcode indirection, calendar sync, join-now/leave/status, WebSocket events, browser sign-in, briefings CRUD).
- **Stage 4 — Dual Audio Isolation & Persistent Vulkan `whisper-server.exe`**:
  - Updated `desktop/scripts/fetch_binaries.ps1` to retain **both** `whisper-cli.exe` (`488,960 B`) and `whisper-server.exe` (`727,552 B`) + `ggml-vulkan.dll` (`NV_coopmat2` on RTX 5060).
  - Updated `local_runtime.py` with lazy `ensure_whisper_server()` (unloading 7B LLM during live calls on ≤10 GB GPUs), `transcribe_chunk_fast()` via `/inference` with automatic `whisper-cli.exe` fallback, and idle watchdog unload.
  - Added `desktop/process_loopback.py` (Win10 20348+/Win11 Process Loopback check with automatic fallback to `wasapi_capture.py`).
- **Stage 5 — Google Meet Autonomous Silent Notetaker**:
  - Built `backend/app/services/agent/` (`base.py`, versioned `meet_selectors.json`, `google_meet_adapter.py`, `orchestrator.py`).
  - Uses Playwright + installed Microsoft Edge/Chrome in isolated `%LOCALAPPDATA%\MiniMote\agent_browser\` profile; verified live `PW_EDGE_OK: MiniMote OK`.
  - Injects in-browser WebRTC remote audio track mixer (`MediaRecorder` 8s `.webm` chunks, 100% isolated from desktop audio) with automatic loopback fallback.
  - Respects lobby timeout (10m), empty-room auto-leave (3m), max duration cap (120m), optional 1-line chat disclosure, and closes browser + `whisper-server.exe` BEFORE running post-call 7B LLM summarization.
  - Updated `desktop/minimote_desktop.py` to skip single-instance mutex and use ephemeral port under `--headless-smoke`, and cleanly tear down `agent_orchestrator` + `scheduler_service` on Quit.
- **Stage 6 — Extended 12-Category Grounded Meeting Intelligence**:
  - Added `CitedItem`, `ParticipantContribution`, `ExtendedIntelligenceOutput` schemas; adaptive 2-pass extraction on ≤9B local models vs 1-pass on Cloud/≥12B models; deterministic `verify_extended_intelligence()` citation checker; persistence in `summary_versions.intelligence_json` and sync via `GET /api/meetings/sync`.
- **Stage 7 — Frontend UI, ADRs & Verification**:
  - Added `AgentView.tsx`, `CloudConsentModal.tsx`, upgraded `ComputeSettingsModal.tsx` (5 tabs: Overview & Profiles, Hybrid & Costs, Local Models with VRAM Fit Badges, Cloud Vault & Consent, Desktop & Audio), updated `TopNav.tsx`, `App.tsx`, and `MeetingDetailView.tsx` (12-category rendering).
  - Authored ADRs `0008`–`0012` in `docs/adr/`.
  - **Verification**:
    - Backend `pytest`: **`66 / 66 passed`** (46 existing + 20 new v2.0.0 tests).
    - Frontend `tsc --noEmit && vite build`: **0 errors** (`dist/assets/index-MMUtq0Mr.js`, `459.94 kB`).
    - Playwright Edge isolated profile launch: **`PW_EDGE_OK: MiniMote OK`**.
    - Live Vulkan `whisper-server.exe` (`ggml-large-v3-turbo-q5_0.bin`, RTX 5060): **`DEVICE: vulkan`, `LOADED: True` → `UNLOADED: True`, `AFTER_LOADED: False`**.
    - Fixed `_pick_port(0)` in `desktop/minimote_desktop.py` (returned literal `0` instead of `s.getsockname()[1]`, caught by non-redirected smoke test).
    - Rebuilt Windows installer: `dist\installer\MiniMote-Setup.exe` (**`164.07 MB`**, Inno Setup `2.0.0`, 155s LZMA2 compile).
    - Non-redirected frozen `dist\MiniMote\MiniMote.exe --headless-smoke`: **`EXIT_CODE=0`, `ORPHAN_PROCS=0`, `gemini_configured: false`**, `READY http://127.0.0.1:54808`.
- **Verification**:
  - `npm.cmd run build` (`tsc --noEmit && vite build`): **0 errors**, built in **4.69s** (`dist/assets/index-kqoi8oAT.css` 47.19 kB, `dist/assets/index-CaH0aiWX.js` 386.60 kB).
  - Backend `pytest`: **30/30 passed** (`test_spa_and_offline_mode.py` re-run after rebuild: `6 passed in 5.07s`).

## 2026-12-22 — Switched to Gemini 3.5 Flash (`gemini-3.5-flash`), Hardened Speech Recording & Added Summary TTS
- **Root causes diagnosed live against user's real `GEMINI_API_KEY`**:
  - `gemini-3.8-live` returned `404` on `generate_content`.
  - Previous fallback `gemini-2.5-flash` returned `404 NOT_FOUND ("no longer available to new users. Please update your code to use models/gemini-3.5-flash-lite")`.
- **Backend fixes**:
  - Updated `.env`, `.env.example`, `backend/app/config.py`, `main.py`, `cli.py` to `GEMINI_MODEL=gemini-3.5-flash`, `GEMINI_AUDIO_MODEL=gemini-3.5-flash`, `GEMINI_FALLBACK_MODEL=gemini-3.5-flash-lite`, `GEMINI_THINKING_EXTRACTION=medium`, `GEMINI_THINKING_FAST=low` (left `GEMINI_API_KEY` untouched).
  - Hardened `gemini_service.py`: added `45000ms` HTTP timeout, `_should_fallback_model` on `404/429/503/504` (removed `404/504` from retry loop for fast failover), `_clean_mime_type` stripping `;codecs=...` params before `Part.from_bytes`, and flat `SimpleAudioTranscriptionOutput` schema with text fallback parsing.
  - Updated `meetmind_compat.py` to strip MIME codec suffixes and use `_should_fallback_model`.
- **Frontend speech upgrades**:
  - Upgraded `RelationMicWidget.tsx` with live `AudioContext` mic level meter, **Live + Gemini Backup** parallel `MediaRecorder` mode (automatically falls back to `/api/transcribe` if browser speech returns empty), and **Gemini Audio (`gemini-3.5-flash`)** mode for best Telugu-English accuracy.
  - Added **Listen / Stop** speech synthesis (`window.speechSynthesis`) button on the Executive Summary card in `MeetingDetailView.tsx`.
  - Updated `PrivacyModal.tsx` model selector pills (`gemini-3.5-flash`, `gemini-3.5-flash-lite`, `gemini-3.8-live`).
- **Verification**:
  - Frontend build (`npm.cmd run build`): **0 errors**, built in **6.10s** (`dist/assets/index-BO13oqz9.css` 47.65 kB, `dist/assets/index-dnxuFMmm.js` 392.96 kB).
  - Backend `pytest`: **`31 passed in 29.77s`** (including `test_gemini_404_falls_back_to_gemini_3_5_flash_lite` and `test_clean_mime_type_strips_codec_params`).
  - **Live API verification** (real `GEMINI_API_KEY`):
    - `gemini_service.analyze_transcript_with_gemini` (Tenglish input): `LIVE_ANALYZE_OK model=gemini-3.5-flash-lite` (auto-fell back from `gemini-3.5-flash` timeout), extracted `Share API docs | owner=Revanth | deadline=repu 5 PM | segs=['seg-1']`.
    - `gemini_service.transcribe_and_diarize_audio` (`audio/wav;codecs=pcm`): `LIVE_AUDIO_OK segments=1`.

## 2026-12-26 — Standalone Windows Desktop App (`.exe`), Embedded Vulkan AI, 512 MB Streaming Upload & RTX 5060 Optimization
- **Goal**: Package MiniMote as a standalone Windows 10/11 desktop app (`MiniMote-Setup.exe`) running on-device CPU/GPU AI with **zero external apps like Ollama required**, while keeping **Ollama** and **Cloud Gemini** switchable and preserving 100% web/Vercel compatibility.
- **Desktop Build Environment (`desktop/.venv`, leaving `backend/.venv` on Python `3.14.6` untouched)**:
  - CPython `3.12.13` via `uv` (57 packages), chosen for reliable prebuilt Windows wheels.
  - Key desktop packages: `pywebview==6.2.1`, `pythonnet==3.2.1`, `pystray==0.19.5`, `pillow==13.0.0`, `pyaudiowpatch==0.2.12.9`, `numpy==2.5.5`, `pyinstaller==6.22.3`, plus **Inno Setup `6.7.3`** (`winget install JRSoftware.InnoSetup`).
- **Bundled Native AI Binaries (`desktop/bin/`, pruned to minimal `.exe` + `.dll`)**:
  - `llama.cpp` Windows x64 Vulkan release **`b13721`** (`llama-server.exe` + `ggml-vulkan.dll`).
  - `whisper.cpp` Windows x64 Vulkan release (**`jerryshell/whisper.cpp-windows-vulkan-bin v1.0.0`** — `whisper-cli.exe` + `ggml-vulkan.dll` with **`NV_coopmat2`** tensor-core acceleration on RTX 5060).
  - Static **`ffmpeg.exe` `9.1`** (`gyan.dev` full build).
- **New & Updated Modules**:
  - **Backend**: `config.py` (desktop mode paths in `%LOCALAPPDATA%\MiniMote`, atomic `settings.json`, ignores repo-root `.env` `DATABASE_URL`/`LOG_DIR` in desktop mode), `security.py` (`X-Compute-Mode`, `X-Ollama-Url`, `X-Ollama-Model`), `services/hardware_service.py` (CPU/RAM via Win32 `GlobalMemoryStatusEx`, cross-vendor Vulkan/NVIDIA/registry GPU probe, discrete-GPU ranking selecting `Vulkan1` RTX 5060 over `Vulkan0` AMD Radeon 610M iGPU), `services/model_manager.py` (7 Hugging Face HTTP-200-verified GGUF/ggml models, resumable HTTP `Range` downloads with 5-attempt exponential-backoff retry, offline `.gguf`/`.bin` import), `services/local_runtime.py` (lazy `llama-server.exe` + `whisper-cli.exe` + `ffmpeg.exe`, `CREATE_NO_WINDOW`, 5-min idle VRAM watchdog, ≤ 6 GB low-VRAM swap guard, CPU fallback), `services/ai_provider.py` (unified `local_embedded`/`ollama`/`gemini`/`auto` router, JSON fence recovery, chunked map-reduce summarization for > 28K char transcripts, optional offline speaker-turn labeling), `routes/local_ai.py` (`/api/local/*`), `routes/meetmind_compat.py` (`GET /api/meetings/sync` + streaming multipart **`POST /api/transcribe/upload`**), `routes/stream.py` (`speaker_label` form field for dual-channel WASAPI).
  - **Media Size Cap Raised to 512 MB**: Updated `meeting_service.MAX_AUDIO_BYTES`, `meetmind_compat.MAX_MEDIA_BYTES` / `MAX_BASE64_MEDIA_BYTES`, `live_stream_service.py`, and `AnalyzeView.tsx` (switched to chunked `FormData` upload); raised `ffmpeg` timeout to `600s` and `whisper-cli` timeout to `1800s`.
  - **Desktop Shell (`desktop/`)**: `minimote_desktop.py` (Win32 single-instance mutex, embedded `uvicorn` on `127.0.0.1:8765`, PyWebView Edge WebView2 shell, `DesktopBridge` JS API, `pystray` system tray, `Ctrl+Shift+M` global hotkey), `wasapi_capture.py` (dual-channel Mic `You` + WASAPI Loopback `Remote` with RMS silence gate), `startup_registry.py` (`HKCU\...\Run` auto-start), `assets/generate_icon.py` (Warm Espresso `minimote.ico`), `minimote.spec`, `installer/minimote.iss`, `scripts/fetch_binaries.ps1`, `scripts/build_windows_installer.ps1`.
  - **Frontend (`frontend/src/`)**: New `ComputeSettingsModal.tsx` (3 tabs: `Compute & Mode` | `Model Manager` | `Desktop & Audio`), header compute status pill (`LOCAL · GPU` / `OLLAMA` / `CLOUD · GEMINI`), SQLite Dashboard sync (`/api/meetings/sync` with `localStorage` fallback), dismissible first-run Model Setup banner, `X-Compute-Mode` propagation, and `desktop_call` (`Mic + System Audio`) mode in `RelationMicWidget.tsx`.
- **Production Issues Diagnosed & Fixed Live**:
  1. **PyInstaller `console=False` Startup Crash (`AttributeError: 'NoneType' object has no attribute 'isatty'` in `uvicorn\logging.py`)** -> Added `_ensure_stdio_streams()` redirecting `None` stdout/stderr to `%LOCALAPPDATA%\MiniMote\logs\desktop.log` (or `os.devnull`) and passed `log_config=None, use_colors=False` to `uvicorn.Config`. Verified with true non-redirected windowed launch (`OK=True EXIT_CODE=0 ORPHAN_PROCS=0`).
  2. **Whisper Running CPU-Only (`0% GPU`, `22.2 min` on 206 MB `.mp4`)** -> Official `ggml-org/whisper.cpp` Windows releases ship CPU/OpenBLAS only (no Vulkan). Switched `fetch_binaries.ps1` to `jerryshell/whisper.cpp-windows-vulkan-bin` (`ggml-vulkan.dll` + `NV_coopmat2`), added `_vulkan_env()` pinning `GGML_VK_VISIBLE_DEVICES=1` on dual-GPU laptops, and bumped CPU fallback threads to 16.
  3. **HTTP 502 (`HTTPStatusError`) on 543-Segment Long Transcript** -> Exceeded `llama-server` `--ctx-size 8192`. Upgraded to `--ctx-size 16384 --flash-attn on -ctk q8_0 -ctv q8_0` and added chunked map-reduce summarization (`_analyze_chunked_local` when transcript > 28,000 chars) plus automatic skip of partial speaker-turn LLM pass when `> 100` segments.
  4. **Hugging Face `RemoteProtocolError` on 4.7 GB GGUF Download** -> Added 5-attempt automatic retry with exponential backoff (2s/4s/8s/12s/15s) resuming from `.part` via HTTP `Range`.
- **Verification & Live RTX 5060 Benchmarks**:
  - **Backend `pytest`**: **`46 / 46 passed in 36.10s`** (34 original + 12 new in `backend/tests/test_local_ai.py`).
  - **Frontend build (`npm.cmd run build`)**: **0 errors**, built in **2.82s** (`dist/assets/index-ClOvTm5_.js` 426.45 kB).
  - **Hardware detection**: `AMD Ryzen 9 8940HX` (32 cores), `15.2 GB RAM`, `NVIDIA GeForce RTX 5060 Laptop GPU · 7.7 GB VRAM (Vulkan1)`, `recommended_tier="balanced"`.
  - **Vulkan Whisper (`ggml-large-v3-turbo-q5_0.bin`, 60s test WAV)**: loaded **`573.40 MB` on RTX 5060 (`NV_coopmat2`)**, completed in **`23.71s`** (~2.5× faster than real time).
  - **Vulkan LLM (`Qwen2.5-7B-Instruct-Q4_K_M.gguf`, 550-segment long transcript)**: **`90%` GPU utilization (`7,548 / 8,151 MiB` VRAM)**, completed in **`61.70s`** (cold load + chunked extraction + summary consolidation), zero HTTP 400/502 errors, clean VRAM unload (`ORPHAN_PROCS=0`).
  - **Built Artifacts**: `dist/MiniMote/MiniMote.exe` (**15.81 MB**), `dist/installer/MiniMote-Setup.exe` (**134.34 MB**; `dist\MiniMote\_internal\bin\whisper\ggml-vulkan.dll` verified present).
  - **GitHub Publication**: Published cleanly to new public repository `revanthbandaru54-arch/MiniMote-Local` with `MiniMote-Setup.exe` attached to Release **`v1.0.0`**.
  - **System Architecture & System Design Diagrams**: Added Warm Espresso vector SVGs (`docs/diagrams/system-architecture.svg`, `docs/diagrams/system-design-pipeline.svg`), dedicated blueprint (`docs/SYSTEM_DESIGN.md` with Mermaid architecture, 512 MB streaming sequence, dual-channel WASAPI sequence, exact SQLAlchemy ER diagram, and RTX 5060 runtime budget), and synced `README.md` & `docs/ARCHITECTURE.md`.
