# MiniMote Architecture Overview

## 1. Purpose & Design Goals
MiniMote is a **full-stack AI-Powered Meeting Summarization and Task Management web application** (`IGNITE 2026 — Problem Statement 10`). It pairs a **React 19 + TypeScript + Tailwind CSS v4** single-page app (Warm Espresso design system) with a **FastAPI** backend powered by **Google Gemini `gemini-3.5-flash`** (with automatic failover to **`gemini-3.5-flash-lite`** on `404`/`429`/`503`/`504`, plus offline demo fallback when no API key is configured).

It enforces four core engineering invariants:
1. **Phased & Modular Ingestion**: Live browser speech (`Relation` mic pill), Windows hotkey audio streams, recorded media uploads (`.wav`, `.mp3`, `.m4a`, `.webm`, `.ogg`, `.mp4`, `.mov`, `.mkv`), and text transcripts (structured JSON, AMI Meeting Corpus plain text, raw Tenglish) all normalize into timestamped, speaker-labeled segments (`segment_id`, `speaker_label`, `start_sec`, `end_sec`, `confidence`, `text`).
2. **Immutable Revisions**: Every manual edit, single-segment fix (e.g., Telugu-English code-mixing correction), or global speaker rename writes a **new immutable `TranscriptRevision`** (`v1`, `v2`, ...) rather than overwriting history.
3. **Draft-First Grounded Extraction**: Action items are conditionally extracted (`tasks_required: bool`) as `draft` tasks—never auto-finalized. Every AI-extracted task must cite `source_segment_ids` and a verbatim `evidence_quote`, which a deterministic Python verifier checks after LLM generation.
4. **Privacy & Ephemeral Audio Lifecycle**: Explicit `consent_confirmed: true` is required before accepting audio. Temp audio files live inside a scoped temp directory deleted unconditionally in a `finally` block. Runtime logs redact sensitive transcript text, quotes, audio paths, and secrets.

---

## 2. End-to-End System Design Diagram

![MiniMote-Local System Architecture](diagrams/system-architecture.svg)

See **[SYSTEM_DESIGN.md](SYSTEM_DESIGN.md)** for the full multi-lane dataflow pipeline SVG ([system-design-pipeline.svg](diagrams/system-design-pipeline.svg)), 512 MB streaming sequence, dual-channel WASAPI capture sequence, normalized SQLite ER diagram, and verified RTX 5060 runtime/memory budget.

```mermaid
flowchart TB
    subgraph Client["Client & Desktop Surfaces"]
        Desktop["Windows Desktop Shell (MiniMote.exe)<br/>PyWebView WebView2 · System Tray · Ctrl+Shift+M Hotkey"]
        WASAPI["Dual-Channel WASAPI Capture<br/>Mic ('You') + Loopback ('Remote') · RMS Gate"]
        SPA["React 19 SPA (Warm Espresso UI)<br/>Dashboard · Analyze · Detail · Tasks · Sessions · Compute Modal"]
        TTS["Summary Speech Synthesis (Web Speech TTS)"]
    end

    subgraph API["FastAPI Server (127.0.0.1:8765 / :8000)"]
        StaticSPA["Static SPA Host (_MEIPASS / frontend/dist)"]
        LocalAPI["Local AI API (/api/local/*)<br/>status · settings · models · downloads · capture"]
        CompatAPI["Compat & Streaming API (/api/*)<br/>POST /transcribe/upload (512 MB) · GET /meetings/sync · /analyze"]
        CoreAPI["Workspace API (/api/v1/*)<br/>meetings · intelligence · tasks · stream · exports"]
        SecLog["security.py (Workspace & API Key)<br/>logging_config.py (PII-Redacted JSONL)"]
    end

    subgraph Services["Core Domain & Unified AI Router"]
        Parser["transcript_parser.py<br/>JSON · AMI Text · Raw Tenglish"]
        LiveSvc["live_stream_service.py<br/>WS & HTTP Chunk Ingestion (speaker_label)"]
        AIRouter["ai_provider.py<br/>Mode Router · Map-Reduce (&gt;28K chars) · Speaker Turns"]
        LocalRT["local_runtime.py · hardware_service.py · model_manager.py"]
        Ground["grounding.py<br/>Quote Overlap · Owner/Deadline Ambiguity Guards"]
        ExportSvc["export_service.py<br/>JSON · Markdown · CSV · iCal · Webhook"]
    end

    subgraph Engines["Compute Backends"]
        Llama["llama-server.exe (Vulkan b13721)<br/>16K ctx · Flash-Attn · Q8 KV"]
        Whisper["whisper-cli.exe (Vulkan NV_coopmat2)<br/>+ ffmpeg 9.1 · CPU Fallback"]
        Opt["Optional: Ollama (:11434) · Cloud Gemini"]
    end

    subgraph Storage["Persistence, Privacy & External Sync"]
        DB[("SQLite WAL / Postgres<br/>8 Normalized SQLAlchemy Tables")]
        TempAudio["Scoped Ephemeral Temp Dir<br/>Deleted in finally block"]
        GCal["Google Calendar Sync<br/>Auto-Sync Links & .ics Export"]
    end

    Desktop --> SPA
    WASAPI --> CoreAPI
    SPA --> LocalAPI
    SPA --> CompatAPI
    SPA --> CoreAPI
    SPA --> TTS
    SPA --> GCal
    StaticSPA -.-> SPA

    LocalAPI --> SecLog
    CompatAPI --> SecLog
    CoreAPI --> SecLog

    LocalAPI --> LocalRT
    CompatAPI --> AIRouter
    CompatAPI --> Parser
    CompatAPI --> TempAudio
    CoreAPI --> Parser
    CoreAPI --> LiveSvc
    CoreAPI --> AIRouter
    CoreAPI --> ExportSvc
    LiveSvc --> TempAudio
    TempAudio --> AIRouter
    AIRouter --> LocalRT
    AIRouter -.-> Opt
    LocalRT --> Llama
    LocalRT --> Whisper
    AIRouter --> Ground
    Ground --> DB
    Parser --> DB
    ExportSvc --> GCal
```

---

## 3. Meeting Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> created: POST /api/v1/meetings
    created --> uploaded: POST /audio (consent_confirmed=true)
    uploaded --> transcribed: ASR + Diarization (temp audio deleted in finally)
    created --> transcribed: POST /transcript (JSON or AMI plain text)
    created --> transcribed: WS /stream or POST /stream/chunk (live audio)
    transcribed --> reviewed: PUT /transcript | PATCH /segments/{id} | PATCH /speakers/rename
    transcribed --> summarized_draft: POST /summarize (gemini-3.5-flash / 3.5-flash-lite + grounding verifier)
    reviewed --> summarized_draft: POST /summarize | /reanalyze (preserves confirmed tasks)
    summarized_draft --> tasks_confirmed: Confirm / approve-all / manual add
    tasks_confirmed --> tasks_confirmed: POST /exports/{adapter}
    created --> purged: DELETE /api/v1/meetings/{id}
    transcribed --> purged: DELETE /api/v1/meetings/{id}
    reviewed --> purged: DELETE /api/v1/meetings/{id}
    summarized_draft --> purged: DELETE /api/v1/meetings/{id}
    tasks_confirmed --> purged: DELETE /api/v1/meetings/{id}
```

---

## 4. Live Relation Mic & Real-Time Transcript Sequence

```mermaid
sequenceDiagram
    actor User
    participant Pill as Relation Mic Pill
    participant Speech as Web Speech API + MediaRecorder
    participant API as FastAPI (/api/*)
    participant Gem as gemini_service.py (3.5-flash -> 3.5-flash-lite)
    participant Ground as grounding.py
    participant UI as Transcript Editor & Results

    User->>Pill: Click "Relation" button
    Pill->>Speech: Start live recognition + parallel audio backup + mic level meter
    Speech-->>Pill: Stream interim & final transcript lines
    User->>Pill: Press Enter (or Stop)
    opt Audio backup uploaded
        Pill->>API: POST /api/transcribe (base64 audio, consentConfirmed=true)
        API->>Gem: Transcribe inline bytes (temp file deleted in finally)
        Gem-->>API: Verified transcript segments
        API-->>Pill: Merged transcript response
    end
    Pill->>UI: Merge lines & auto-open Transcript Editor
    User->>UI: Click Analyze
    UI->>API: POST /api/analyze (transcript)
    API->>Gem: Structured summary + conditional draft tasks
    Gem-->>API: GeminiAnalysisOutput JSON
    API->>Ground: Verify evidence_quote & owner/deadline ambiguity
    Ground-->>API: Grounded draft tasks & executive summary
    API-->>UI: Render Summary (TTS Listen/Stop), Tasks (Google Calendar sync), & Sessions
```

---

## 5. Workspace Isolation & Confidentiality
- Every `/api/v1/*` request resolves a `RequestContext(workspace_id, actor_id)` from `X-Workspace-Id` and `X-User-Id` headers.
- When `API_KEY` is configured in `.env`, requests must provide a matching `X-API-Key` or `Authorization: Bearer <token>` header (`HTTP 401` otherwise).
- All database queries filter by `(Meeting.id == meeting_id, Meeting.workspace_id == ctx.workspace_id)`. Accessing another workspace's meeting returns `HTTP 404` (avoiding existence leaks).

---

## 6. Grounding Verification & Ambiguity Enforcement
1. LLM outputs strict JSON conforming to `GeminiAnalysisOutput` (`executive_summary`, `decisions`, `tasks_required`, `no_tasks_reason`, `tasks[]`).
2. `grounding.resolve_owner(...)` maps missing/vague owners (`"someone"`, `"anyone"`, `"team"`, `"unknown"`, `"tbd"`, etc.) to `owner=None`, `needs_owner_input=True` (computed `owner_display="Owner: not assigned"`).
3. `grounding.resolve_deadline(...)` maps missing/vague deadlines (`"soon"`, `"later"`, `"eventually"`, `"asap"`, `"tarvata"`, `"chuddam"`, etc.) to `deadline=None`, `needs_deadline_input=True`, `deadline_confidence="none"`.
4. `grounding.verify_evidence_grounding(...)` checks:
   - Every referenced `source_segment_id` exists in the active `TranscriptRevision`.
   - Normalized `evidence_quote` is either an exact substring of the combined referenced segment text (`grounding_score=1.0`, `grounding_verified=True`) or achieves ≥ 0.75 token overlap (`grounding_verified=True`).
   - Otherwise flags `grounding_verified=False` without crashing so human reviewers see ungrounded claims immediately.
5. **Re-summarization Safety**: Calling `/summarize` or `/reanalyze` after editing a transcript creates a new `SummaryVersion`, **preserves** all `confirmed` / `todo` / `done` tasks untouched, and marks unconfirmed prior `draft` tasks as `superseded` (recording a `TaskAuditEvent`).

---

## 7. Privacy & Ephemeral Audio Lifecycle
- Audio uploads are rejected (`HTTP 400`) unless `meeting.consent_confirmed is True` (or `consentConfirmed: true` on `/api/transcribe`).
- Uploaded bytes stream to a scoped temp directory created via `tempfile.mkdtemp(prefix="minimote_audio_")` with size caps (20 MB multipart / 50 MB base64 compatibility endpoint).
- `GeminiInlineAudioProvider` uses `types.Part.from_bytes(...)` (with `;.*` codec suffix stripped from MIME types like `audio/webm;codecs=opus`) — audio bytes never persist on Google's remote Files API.
- The `finally` block unconditionally unlinks the temp file and removes the temp directory (`shutil.rmtree(..., ignore_errors=True)`), recording `audio_deleted=True`, `audio_deleted_at`, and a `PrivacyAuditEvent(event_type="audio_deleted")`.
- `DELETE /api/v1/meetings/{id}` purges all transcript revisions, segments, participants, summaries, tasks, and task audit rows, sets `status="purged"`, and retains only a minimal non-PII `PrivacyAuditEvent(event_type="meeting_purged")` compliance record.

---

## 8. Global Shortcut Launcher & Live vs. Recorded Modes
- **Global Shortcut Trigger (`app/launcher/hotkey_daemon.py` + `scripts/install_shortcut.ps1`)**:
  - Registers a Windows global hotkey (default `Ctrl+Shift+M`) via stdlib `ctypes` Win32 `RegisterHotKey` with no extra packages or admin privileges.
  - **1st press**: Ensures FastAPI `/health` is up (auto-starting Uvicorn locally if needed), creates a consented meeting, starts in-memory WAV chunking, and streams chunks live.
  - **2nd press**: Stops capture cleanly, runs active AI provider (`local_embedded` / `ollama` / `gemini`) summarization, and prints executive summary + draft tasks.
- **Live Meeting Mode**:
  - Browser **`Relation` Live Mic Pill**: Web Speech API live transcription + parallel `MediaRecorder` backup + Web Audio level meter (or **Desktop Call Capture (`Mic + System Audio`)** in the desktop app); press `Enter` to merge and open the Transcript Editor automatically.
  - `WS /api/v1/meetings/{id}/stream` (full-duplex binary chunks + `ping`/`stop` control JSON with optional `auto_summarize`).
  - `POST /api/v1/meetings/{id}/stream/chunk` (stateless multipart chunk endpoint with optional `speaker_label` hint for dual-channel `You` / `Remote` streams).
  - Every chunk is deleted in `finally` immediately after ASR + diarization, and new segments append into a new immutable `TranscriptRevision` (`source_type="live_stream"`).
- **Recorded Meeting Mode**:
  - Streaming multipart `POST /api/transcribe/upload` (up to **512 MB**), `POST /api/v1/meetings/{id}/audio` (up to **512 MB**), legacy base64 `POST /api/transcribe`, or CLI `python -m app.launcher.cli record --file <path> --consent --summarize`.

---

## 9. Standalone Windows Desktop & On-Device Vulkan AI Architecture
When running via `MiniMote.exe` (`MINIMOTE_DESKTOP=1` / PyInstaller frozen), MiniMote operates as a fully self-contained Windows desktop application storing user data in `%LOCALAPPDATA%\MiniMote` (`minimote.db`, `settings.json`, `models/`, `logs/desktop.log`, `webview/`):

```mermaid
flowchart TB
    subgraph Shell["Windows Desktop Shell (PyWebView + PyInstaller)"]
        WV["Edge WebView2 Window<br/>Warm Espresso React 19 SPA"]
        Tray["System Tray (pystray)<br/>Start/Stop · Mode · Unload VRAM · Quit"]
        Hotkey["Win32 Global Hotkey (Ctrl+Shift+M)"]
        WASAPI["Dual-Channel WASAPI Capture<br/>Mic ('You') + Loopback ('Remote')"]
    end

    subgraph Backend["Embedded FastAPI (127.0.0.1:8765)"]
        LocalAPI["Local AI API (/api/local/*)<br/>status · settings · models · downloads · capture"]
        SyncAPI["Compat & Streaming API (/api/*)<br/>/transcribe/upload (512 MB) · /meetings/sync"]
        Router["ai_provider.py<br/>local_embedded · ollama · gemini · auto"]
    end

    subgraph Engines["Embedded Native Vulkan Binaries (bin/)"]
        Llama["llama-server.exe (Vulkan b13721)<br/>--device Vulkan<N> · 16K ctx · Flash Attn · Q8 KV"]
        Whisper["whisper-cli.exe (Vulkan NV_coopmat2)<br/>GGML_VK_VISIBLE_DEVICES=<N> · ffmpeg 9.1"]
    end

    WV --> LocalAPI
    WV --> SyncAPI
    Tray --> Hotkey
    Hotkey --> WASAPI
    WASAPI -->|"Labeled WAV Chunks"| SyncAPI
    SyncAPI --> Router
    Router -->|"On-Device"| Llama
    Router -->|"On-Device"| Whisper
```

- **Discrete-GPU Pinning**: `hardware_service.py` enumerates Vulkan devices and ranks discrete NVIDIA/AMD/Intel Arc GPUs ahead of integrated GPUs (`Vulkan1` RTX 5060 over `Vulkan0` AMD Radeon 610M).
- **Resumable Model Manager**: `model_manager.py` downloads GGUF/ggml weights with HTTP `Range` resume, 5-attempt automatic retry on transient disconnects, and offline file import.
- **VRAM Watchdog & Chunking**: `local_runtime.py` lazy-loads models, auto-unloads after 5 min idle, swaps engines on ≤ 6 GB GPUs, and `ai_provider.py` chunks transcripts > 28,000 chars cleanly into map-reduce passes. See [ADR 0007](adr/0007-standalone-windows-desktop-and-local-vulkan-ai.md).


## v2.0.0 Delta — Autonomous Meeting Agent (Mode A) & Hybrid AI Infrastructure

- **Agent Subsystem** (`backend/app/services/agent/`): Mode A silent Google Meet notetaker driving installed Microsoft Edge/Chrome via Playwright (`%LOCALAPPDATA%\MiniMote\agent_browser\`). Injects an in-browser WebRTC `MediaStreamTrack` mixer for 100% isolated 8s audio chunks, backed by `desktop/process_loopback.py` → `wasapi_capture.py`.
- **Live vs Post-Call VRAM Lifecycle**: Persistent Vulkan `whisper-server.exe` handles live chunks while the 7B LLM remains unloaded. On call end, Playwright closes and `whisper-server.exe` unloads **before** post-call summarization starts.
- **Persistent Scheduler & Calendar Sync**: `scheduler_service.py` (15s tick, crash recovery, Win32 sleep guard, WebSocket `SessionEventBus`) + `calendar_sync_service.py` (zero-setup `.ics` with `RRULE` expansion + Google Calendar OAuth2 PKCE).
- **Adaptive Hybrid Router & DPAPI Vault**: `/api/infra/*` exposes hardware tiering (Tiers 1–6), 4 profiles (`economy`, `balanced`, `performance`, `privacy_first`), VRAM fit checks, 30m/60m/120m USD cost estimates, Windows DPAPI `vault.bin`, master `privacy_lock_local_only`, and `CloudConsentGrant` enforcement across Local Vulkan, Ollama, Gemini, OpenAI, Groq, and Cerebras.
- **Extended 12-Category Intelligence**: Adaptive 2-pass extraction on ≤9B local models vs 1-pass on Cloud/≥12B models, validated by `grounding.verify_extended_intelligence()` and persisted in `summary_versions.intelligence_json`.
