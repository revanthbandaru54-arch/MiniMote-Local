# ADR-0012: Adaptive Two-Pass Grounded 12-Category Intelligence

- **Status**: Accepted (2026-12-29)
- **Context**: Forcing 3B–7B local quantized models to emit all 12 intelligence categories (summary, detailed summary, topics, key points, decisions, tasks, unanswered questions, pending discussions, participant contributions, risks/blockers, follow-up recommendations, review items) in a single constrained JSON call degrades precision and risks truncation.
- **Decision**: Use **adaptive pass splitting**:
  - Local models ≤9B parameters run **Pass 1** (core executive summary, decisions, grounded draft tasks) followed by **Pass 2** (compact extended intelligence schema with segment citations).
  - Cloud LLMs and local models ≥12B run a single unified pass (`extraction_passes = 1`).
  - Pass every citation through `grounding.verify_extended_intelligence()`, stripping invalid `source_segment_ids` and downgrading `confidence` to `"low"` for unverified items.
- **Consequences**: Higher task/decision precision on 8 GB GPUs (RTX 5060 Qwen 2.5 7B) while preserving fast single-pass latency on cloud/large models.
