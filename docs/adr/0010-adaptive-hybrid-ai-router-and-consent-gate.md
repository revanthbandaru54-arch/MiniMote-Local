# ADR-0010: Adaptive Hybrid AI Router & Explicit Cloud Consent Gate

- **Status**: Accepted (2026-12-29)
- **Context**: Users span Tier 1 CPU-only laptops through Tier 6 24 GB+ workstations, and privacy requirements range from strict zero-egress air-gapped calls to sub-10s cloud summaries.
- **Decision**: Implement a task-granular Hybrid AI Router (`asr_provider` × `llm_provider`) supporting Local Vulkan (`llama-server` + `whisper-server`/`whisper-cli`), optional Ollama, Google Gemini, OpenAI, Groq, and Cerebras across 4 customizable profiles (`economy`, `balanced`, `performance`, `privacy_first`). Gate all cloud calls behind:
  - Master **Local-Only Privacy Lock** (`privacy_lock_local_only`, hard kill-switch, never silent fallback).
  - Explicit `CloudConsentGrant` rows (standing or per-meeting) with exact data scope (`transcript_only` vs `audio_and_transcript`) and Gemini Free-Tier training warning, logged to `PrivacyAuditEvent`.
- **Consequences**: Full user control over privacy, latency, and USD cost (verified 30m/60m/120m estimates), with zero accidental cloud leakage.
