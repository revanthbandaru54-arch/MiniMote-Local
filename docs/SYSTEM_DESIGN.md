# MiniMote-Local — System Architecture & System Design

Complete visual and technical blueprint covering the **Standalone Windows Desktop App (`MiniMote.exe`)**, **embedded Vulkan GPU/CPU AI engines** (`llama.cpp` + `whisper.cpp` + `ffmpeg 9.1`), **dual-channel WASAPI call capture**, **512 MB streaming uploads**, **hybrid Cloud Gemini / Ollama routing**, **SQLite WAL schema**, and **privacy-safe audit lifecycle**.

---

## 1. Visual System Architecture Diagram

![MiniMote-Local System Architecture](diagrams/system-architecture.svg)

---

## 2. Visual System Design Dataflow Pipelines

![MiniMote-Local System Design Pipelines](diagrams/system-design-pipeline.svg)

---

## 3. High-Level Component Architecture (Mermaid)

```mermaid
flowchart TB
    subgraph Client["Client & Windows Desktop Surfaces"]
        Shell["MiniMote.exe Shell<br/>PyWebView (Edge WebView2) · pystray Tray · Single-Instance Mutex"]
        Hotkey["Win32 Global Hotkey<br/>Ctrl+Shift+M · Start with Windows (HKCU Run)"]
        WASAPI["Dual-Channel Audio Capture<br/>PyAudioWPatch: Mic ('You') + Loopback ('Remote')"]
        SPA["React 19 + Tailwind v4 SPA<br/>Dashboard · Analyze · Detail · Tasks · Sessions · Compute Modal"]
    end

    subgraph API["Embedded FastAPI Server (127.0.0.1:8765 / :8000)"]
        StaticHost["Static SPA Host (_MEIPASS / frontend/dist)"]
        LocalAPI["Local AI API (/api/local/*)<br/>status · settings · models · downloads · unload · capture"]
        CompatAPI["Compat & Streaming API (/api/*)<br/>POST /transcribe/upload (512 MB) · GET /meetings/sync · /analyze"]
        CoreAPI["Workspace API (/api/v1/*)<br/>meetings · revisions · tasks · exports · WS /stream"]
        SecLog["security.py & logging_config.py<br/>Workspace/API Key · PII-Redacted JSONL · desktop.log"]
    end

    subgraph Services["Domain Services & Unified AI Router"]
        Router["ai_provider.py<br/>Mode Router · Chunked Map-Reduce (&gt;28K chars) · Speaker Turns"]
        Runtime["local_runtime.py<br/>Lazy Load · 5-min Idle Watchdog · Swap Guard · Discrete GPU Pin"]
        HW["hardware_service.py<br/>CPU/RAM/Vulkan Detection · Tiering (lite/balanced/high)"]
        MM["model_manager.py<br/>HTTP Range Resume · 5x Auto-Retry · Offline .gguf/.bin Import"]
        Ground["grounding.py · transcript_parser.py · export_service.py"]
    end

    subgraph Engines["Compute Backends (Zero External Apps Required)"]
        Llama["Embedded llama-server.exe (Vulkan b13721)<br/>--device Vulkan&lt;N&gt; · 16K ctx · Flash-Attn · Q8 KV"]
        Whisper["Embedded whisper-cli.exe (Vulkan NV_coopmat2)<br/>GGML_VK_VISIBLE_DEVICES=&lt;N&gt; · ffmpeg 9.1"]
        Ollama["Optional Ollama (localhost:11434)"]
        Gemini["Optional Cloud Gemini<br/>gemini-3.5-flash → 3.5-flash-lite + spare key"]
    end

    subgraph Storage["Persistence, Privacy & External Sync"]
        AppData["%LOCALAPPDATA%\\MiniMote<br/>minimote.db (SQLite WAL) · settings.json · models/ · webview/"]
        TempDir["Scoped Ephemeral Temp Dir (deleted in finally)"]
        Exporters["Google Calendar Auto-Sync · .ics · CSV · MD · JSON · Webhook"]
    end

    Shell --> SPA
    Hotkey --> WASAPI
    WASAPI -->|"8s WAV + speaker_label"| CoreAPI
    SPA --> LocalAPI
    SPA --> CompatAPI
    SPA --> CoreAPI
    StaticHost -.-> SPA

    LocalAPI --> SecLog
    CompatAPI --> SecLog
    CoreAPI --> SecLog

    LocalAPI --> HW
    LocalAPI --> MM
    LocalAPI --> Runtime
    CompatAPI --> Router
    CoreAPI --> Router
    CompatAPI --> TempDir
    CoreAPI --> TempDir

    Router --> Runtime
    Router --> Ollama
    Router --> Gemini
    Router --> Ground
    Runtime --> Llama
    Runtime --> Whisper
    MM --> AppData
    Ground --> AppData
    Ground --> Exporters
```

---

## 4. End-to-End 512 MB Recorded Meeting & VRAM Lifecycle

```mermaid
sequenceDiagram
    actor User
    participant UI as AnalyzeView (React)
    participant API as FastAPI (/api/transcribe/upload)
    participant FF as ffmpeg 9.1
    participant WH as Vulkan whisper-cli (RTX 5060)
    participant LLM as Vulkan llama-server (16K ctx)
    participant GR as grounding.py
    participant DB as SQLite WAL

    User->>UI: Select recording (.mp4/.mkv/.wav, up to 512 MB) + Confirm consent
    UI->>API: Streaming FormData upload (1 MB chunks)
    API->>API: Write ephemeral temp file (enforce 512 MB cap)
    API->>FF: Transcode to 16 kHz mono PCM WAV (timeout 600s)
    FF-->>API: input_16k.wav
    API->>WH: Transcribe with GGML_VK_VISIBLE_DEVICES=1 (NV_coopmat2)
    WH-->>API: Timestamped JSON segments
    API->>API: finally — unconditionally delete temp media & WAV
    API-->>UI: Return transcript + audioDeleted=true

    User->>UI: Click Analyze (or auto-analyze)
    UI->>API: POST /api/analyze (X-Compute-Mode: local_embedded)
    API->>DB: Save immutable TranscriptRevision v1
    alt Transcript > 28,000 chars
        API->>LLM: Chunked map-reduce passes (22K chars each, JSON Schema)
        LLM-->>API: Partial summaries, decisions & tasks
        API->>LLM: Consolidate 5-line executive summary
    else Transcript ≤ 28,000 chars
        API->>LLM: Single 16K Flash-Attn pass (JSON Schema)
    end
    LLM-->>API: Structured GeminiAnalysisOutput JSON
    API->>GR: Verify quote overlap (≥0.75) & owner/deadline ambiguity
    GR-->>API: Grounded draft tasks + executive summary
    API->>DB: Persist SummaryVersion + draft Tasks + TaskAuditEvents
    API-->>UI: Render grounded summary, TTS & review board
    Note over LLM: Idle watchdog auto-unloads VRAM after 5 minutes
```

---

## 5. Dual-Channel WASAPI Live Call Capture Sequence

```mermaid
sequenceDiagram
    actor User
    participant HK as Ctrl+Shift+M / Tray / Relation Pill
    participant Cap as DesktopCaptureManager (PyAudioWPatch)
    participant API as FastAPI (/api/v1/meetings)
    participant WH as Vulkan whisper-cli
    participant DB as SQLite WAL
    participant UI as React Dashboard

    User->>HK: 1st Press (Start Live Call Capture)
    HK->>Cap: start_session(capture_source="mic_and_system")
    Cap->>API: POST /api/v1/meetings (consent_confirmed=true)
    API-->>Cap: meeting_id
    par Microphone Channel
        Cap->>Cap: Record Mic → RMS gate → 8s WAV (speaker_label="You")
        Cap->>API: POST /stream/chunk (speaker_label="You")
    and WASAPI Loopback Channel
        Cap->>Cap: Record Speaker Output → RMS gate → 8s WAV (speaker_label="Remote")
        Cap->>API: POST /stream/chunk (speaker_label="Remote")
    end
    API->>WH: Transcribe chunk on Vulkan GPU & delete chunk in finally
    API->>DB: Append segments to immutable TranscriptRevision
    User->>HK: 2nd Press (Stop & Summarize)
    Cap->>API: POST /api/v1/meetings/{id}/summarize
    API->>DB: Persist SummaryVersion + draft Tasks
    Cap->>UI: Dispatch minimote-meetings-changed event
    UI->>API: GET /api/meetings/sync
    API-->>UI: Updated meeting visible in Dashboard & Sessions
```

---

## 6. Normalized Database Entity-Relationship Diagram

Matches the exact SQLAlchemy 2.0 ORM schema in [backend/app/models.py](../backend/app/models.py):

```mermaid
erDiagram
    MEETINGS ||--o{ PARTICIPANTS : has
    MEETINGS ||--o{ TRANSCRIPT_REVISIONS : versions
    TRANSCRIPT_REVISIONS ||--o{ TRANSCRIPT_SEGMENTS : contains
    MEETINGS ||--o{ SUMMARY_VERSIONS : generates
    TRANSCRIPT_REVISIONS ||--o{ SUMMARY_VERSIONS : summarizes
    MEETINGS ||--o{ TASKS : tracks
    SUMMARY_VERSIONS ||--o{ TASKS : extracts
    TRANSCRIPT_REVISIONS ||--o{ TASKS : grounds
    TASKS ||--o{ TASK_AUDIT_EVENTS : audits
    MEETINGS ||--o{ PRIVACY_AUDIT_EVENTS : logs

    MEETINGS {
        string id PK
        string workspace_id IDX
        string created_by
        string title
        string status
        bool consent_confirmed
        bool delete_audio_after_processing
        bool audio_received
        bool audio_deleted
        int current_transcript_version
        int current_summary_version
        datetime purged_at
    }

    PARTICIPANTS {
        string id PK
        string meeting_id FK
        string speaker_label
        string display_name
        string role
    }

    TRANSCRIPT_REVISIONS {
        string id PK
        string meeting_id FK
        int version
        string source_type
        string edited_by
        string edit_reason
    }

    TRANSCRIPT_SEGMENTS {
        string id PK
        string revision_id FK
        string segment_key
        int order_index
        string speaker_label
        float start_sec
        float end_sec
        float confidence
        text text
    }

    SUMMARY_VERSIONS {
        string id PK
        string meeting_id FK
        int version
        string transcript_revision_id FK
        text executive_summary
        text decisions_json
        bool tasks_required
        string model_name
        string thinking_level
        int latency_ms
    }

    TASKS {
        string id PK
        string meeting_id FK
        string summary_version_id FK
        string transcript_revision_id FK
        string title
        string owner
        string deadline
        string deadline_confidence
        bool needs_owner_input
        bool needs_deadline_input
        text evidence_quote
        bool grounding_verified
        float grounding_score
        string status
        string origin
        text ai_draft_snapshot_json
    }

    TASK_AUDIT_EVENTS {
        string id PK
        string task_id FK
        string meeting_id FK
        string action
        string actor_id
        text before_json
        text after_json
    }

    PRIVACY_AUDIT_EVENTS {
        string id PK
        string meeting_id IDX
        string workspace_id IDX
        string event_type
        string actor_id
        text metadata_json
    }
```

---

## 7. Verified Runtime & Memory Budget (RTX 5060 Laptop GPU, 8 GB VRAM)

| Subsystem | Binary / Model | Device & Flags | Measured Performance | Memory / Disk |
| :--- | :--- | :--- | :--- | :--- |
| **Desktop Installer** | `MiniMote-Setup.exe` | Inno Setup 6.7.3 (LZMA2) | Clean per-user install | **134.34 MB** (526.6 MB unpacked) |
| **ASR (Speech-to-Text)** | `whisper-cli.exe` + `large-v3-turbo-q5_0` | Vulkan `NV_coopmat2` (`GGML_VK_VISIBLE_DEVICES=1`) | **23.71s** per 60s audio (~2.5× real time) | **573.40 MB** VRAM |
| **LLM (Extraction)** | `llama-server.exe` + `Qwen2.5-7B-Q4_K_M` | Vulkan `Vulkan1`, `16K ctx`, Flash-Attn, Q8 KV | **61.70s** for 550-segment chunked transcript (**90% GPU**) | **7,548 / 8,151 MiB** peak VRAM |
| **Media Upload** | `POST /api/transcribe/upload` | 1 MB chunked streaming | Bounded flat RAM | Up to **512 MB** file cap |
| **Idle VRAM Policy** | Watchdog daemon thread | Terminates idle `llama-server` | Auto-unload after **300s** | **0 MiB** idle VRAM |


## v2.0.0 Additions — Autonomous Agent Pipeline & Schema Extensions

- **New SQLite Tables** (idempotent Alembic migration `0001_v2_agent_and_infra.py`):
  - `calendar_connections`, `scheduled_meetings`, `agent_sessions`, `briefing_docs`, `cloud_consent_grants`, `hardware_benchmarks`.
  - Plus nullable `summary_versions.intelligence_json`.
- **Secret Vault**: `%LOCALAPPDATA%\MiniMote\vault.bin` protected by Win32 DPAPI (`crypt32.dll!CryptProtectData`).
- **Mode A Lifecycle**: `launching -> joining -> in_lobby -> recording -> leaving -> processing -> completed` (with guaranteed `adapter.cleanup()` and `whisper-server` unload prior to post-call LLM).
