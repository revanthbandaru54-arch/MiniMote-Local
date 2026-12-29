"""Adaptive hardware tiering, VRAM fit evaluation, cost estimator, and recommendation engine."""

from __future__ import annotations

from typing import Any

from app.services.hardware_service import estimate_model_vram_mb
from app.services.model_manager import MODEL_CATALOG

# Verified published 2026 rates (USD)
_ASR_RATES_PER_MIN: dict[str, tuple[str, float]] = {
    "local_embedded": ("whisper-local", 0.0),
    "ollama": ("whisper-local", 0.0),
    "openai": ("whisper-1", 0.006),
    "groq": ("whisper-large-v3-turbo", 0.04 / 60.0),
    "gemini": ("gemini-3.5-flash", 0.0012),  # ~audio token equivalent estimate (paid tier)
}

_LLM_RATES_PER_1M: dict[str, tuple[str, float, float]] = {
    "local_embedded": ("local-gguf", 0.0, 0.0),
    "ollama": ("ollama-local", 0.0, 0.0),
    "gemini": ("gemini-3.5-flash", 0.15, 0.60),
    "openai": ("gpt-4o-mini", 0.15, 0.60),
    "groq": ("openai/gpt-oss-20b", 0.17, 0.36),
    "cerebras": ("llama-3.3-70b", 0.60, 0.60),
}


def classify_hardware_tier(hw: dict[str, Any]) -> dict[str, Any]:
    """Classify PC into Tiers 1-6 with AMD/Intel/NVIDIA Vulkan notes."""
    vram_mb = int(hw.get("max_vram_mb") or 0)
    ram_mb = int(hw.get("ram_total_mb") or 0)
    has_gpu = bool(hw.get("has_gpu"))
    vendor = str(hw.get("gpu_vendor") or "none").lower()

    if vram_mb >= 20000 and ram_mb >= 24000:
        tier_num, code, label = 6, "high_end_24gb", "Tier 6 · Workstation GPU (24 GB+ VRAM)"
    elif vram_mb >= 11500 and ram_mb >= 16000:
        tier_num, code, label = 5, "enthusiast_12gb", "Tier 5 · Enthusiast GPU (12–16 GB VRAM)"
    elif vram_mb >= 5500 and ram_mb >= 12000:
        tier_num, code, label = 4, "mid_gpu_8gb", "Tier 4 · Mid-Range GPU (6–8 GB VRAM)"
    elif has_gpu and vram_mb >= 2500:
        tier_num, code, label = 3, "entry_gpu_4gb", "Tier 3 · Entry GPU (3–4 GB VRAM)"
    elif ram_mb >= 14000:
        tier_num, code, label = 2, "cpu_16gb", "Tier 2 · CPU-Only / iGPU (16 GB+ RAM)"
    else:
        tier_num, code, label = 1, "cpu_low_ram", "Tier 1 · Lightweight CPU (<16 GB RAM)"

    vendor_note = ""
    if vendor == "amd":
        vendor_note = "AMD GPU detected: MiniMote uses Vulkan acceleration (no CUDA required)."
    elif vendor == "intel":
        vendor_note = "Intel GPU detected: MiniMote uses Vulkan acceleration for supported Arc/iGPU devices."
    elif vendor == "nvidia":
        vendor_note = "NVIDIA GPU detected: pinned via Vulkan device selection to avoid slow laptop iGPUs."
    else:
        vendor_note = "No discrete GPU detected: CPU inference or optional Hybrid Cloud recommended."

    return {
        "tier_number": tier_num,
        "code": code,
        "label": label,
        "vendor_note": vendor_note,
        "vram_mb": vram_mb,
        "ram_mb": ram_mb,
    }


def evaluate_model_fit(
    hw: dict[str, Any],
    model_entry: dict[str, Any],
    ctx_len: int = 8192,
) -> dict[str, Any]:
    """Return VRAM fit verdict for a catalog model entry against detected hardware."""
    vram_mb = int(hw.get("max_vram_mb") or 0)
    ram_mb = int(hw.get("ram_total_mb") or 0)
    weights_mb = float(model_entry.get("size_bytes") or 0) / (1024.0 * 1024.0)
    kind = model_entry.get("kind", "llm")

    if kind == "whisper":
        est_mb = int(round(weights_mb + 400))
        if vram_mb >= est_mb + 300:
            return {"fit_status": "OPTIMAL_GPU", "estimated_vram_mb": est_mb, "reason": "Fits comfortably in GPU VRAM."}
        if ram_mb >= est_mb + 1500:
            return {"fit_status": "CPU_FEASIBLE", "estimated_vram_mb": est_mb, "reason": "Runs reliably on CPU/RAM."}
        return {"fit_status": "INCOMPATIBLE_LOCAL", "estimated_vram_mb": est_mb, "reason": "Insufficient RAM/VRAM."}

    layers = int(model_entry.get("layers") or 32)
    kv_heads = int(model_entry.get("kv_heads") or 4)
    head_dim = int(model_entry.get("head_dim") or 128)
    est_mb = estimate_model_vram_mb(weights_mb, layers, kv_heads, head_dim, ctx_len=ctx_len, kv_bytes=1)

    if vram_mb >= est_mb + 256:
        return {
            "fit_status": "OPTIMAL_GPU",
            "estimated_vram_mb": est_mb,
            "reason": f"Fits in {vram_mb} MiB VRAM at {ctx_len // 1024}K context (~{est_mb} MiB est.).",
        }
    if vram_mb >= int(weights_mb * 0.55) and ram_mb >= est_mb + 2048:
        return {
            "fit_status": "PARTIAL_OFFLOAD",
            "estimated_vram_mb": est_mb,
            "reason": f"Partial GPU/RAM offload needed (~{est_mb} MiB est. vs {vram_mb} MiB VRAM).",
        }
    if ram_mb >= int(weights_mb + 3000):
        return {
            "fit_status": "CPU_FEASIBLE",
            "estimated_vram_mb": est_mb,
            "reason": "Too large for GPU VRAM; playable on CPU with sufficient RAM (slower).",
        }
    return {
        "fit_status": "INCOMPATIBLE_LOCAL",
        "estimated_vram_mb": est_mb,
        "reason": f"Exceeds available RAM ({ram_mb} MiB) and VRAM ({vram_mb} MiB).",
    }


def estimate_meeting_costs(
    duration_minutes: int,
    llm_provider: str = "openai",
    asr_provider: str | None = None,
) -> dict[str, Any]:
    """Estimate USD cost for a meeting (~150 words/min ≈ 200 tokens/min transcript)."""
    mins = max(1, int(duration_minutes))
    eff_asr = (asr_provider or "local_embedded").strip().lower()
    eff_llm = (llm_provider or "local_embedded").strip().lower()

    asr_model, asr_rate_per_min = _ASR_RATES_PER_MIN.get(eff_asr, ("unknown", 0.0))
    llm_model, in_rate, out_rate = _LLM_RATES_PER_1M.get(eff_llm, ("unknown", 0.0, 0.0))

    in_tokens = mins * 200 + 1200  # transcript + system prompt
    out_tokens = min(6000, max(1200, mins * 40))  # 12-category grounded intelligence

    asr_usd = round(mins * asr_rate_per_min, 5)
    llm_usd = round((in_tokens / 1_000_000.0) * in_rate + (out_tokens / 1_000_000.0) * out_rate, 5)
    total_usd = round(asr_usd + llm_usd, 5)

    return {
        "duration_minutes": mins,
        "asr_provider": eff_asr,
        "asr_model": asr_model,
        "asr_usd": asr_usd,
        "llm_provider": eff_llm,
        "llm_model": llm_model,
        "llm_usd": llm_usd,
        "total_usd": total_usd,
        "input_tokens_est": in_tokens,
        "output_tokens_est": out_tokens,
        "gemini_free_tier_warning": eff_llm == "gemini" or eff_asr == "gemini",
    }


def recommend_configuration(
    hw: dict[str, Any],
    profile: str = "balanced",
    installed_models: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Recommend compute mode, ASR/LLM providers, local models, costs, and explainable rationale."""
    eff_profile = (profile or "balanced").strip().lower()
    if eff_profile not in ("economy", "balanced", "performance", "privacy_first"):
        eff_profile = "balanced"

    tier = classify_hardware_tier(hw)
    tnum = tier["tier_number"]
    disk_gb = float(hw.get("disk_free_gb") or 0.0)
    gpus = hw.get("gpus") or []

    rationale: list[str] = [tier["label"], tier["vendor_note"]]
    warnings: list[str] = []

    if disk_gb and disk_gb < 10.0:
        warnings.append(f"Low free disk space ({disk_gb:.1f} GB). Prefer smaller models or Hybrid Cloud.")
    if len(gpus) > 1 and hw.get("preferred_device_id"):
        warnings.append(
            f"Multiple GPUs detected; MiniMote pins inference to {hw['preferred_device_id']} to avoid slow iGPU fallback."
        )

    # Default model picks by tier
    if tnum >= 5:
        rec_llm_model = "gemma-3-12b-it-q4"
        rec_asr_model = "whisper-large-v3-turbo-q8"
    elif tnum == 4:
        rec_llm_model = "qwen2.5-7b-instruct-q4"
        rec_asr_model = "whisper-large-v3-turbo-q5"
    elif tnum == 3:
        rec_llm_model = "gemma-3-4b-it-q4"
        rec_asr_model = "whisper-small-q5"
    else:
        rec_llm_model = "qwen2.5-3b-instruct-q4"
        rec_asr_model = "whisper-small-q5"

    if eff_profile == "privacy_first":
        rec_mode = "local_embedded"
        asr_provider = "local_embedded"
        llm_provider = "local_embedded"
        rationale.append("Privacy-First locks all audio and transcripts strictly on-device (0 cloud egress).")
        if tnum <= 2:
            warnings.append("On CPU-only hardware, local 3B summarization and Whisper Small will be slower than cloud.")
    elif eff_profile == "economy":
        if tnum >= 3:
            rec_mode = "local_embedded"
            asr_provider = "local_embedded"
            llm_provider = "local_embedded"
            rationale.append("Economy uses your local GPU at $0.00/meeting with zero API billing.")
        else:
            rec_mode = "hybrid"
            asr_provider = "local_embedded"
            llm_provider = "groq"
            rationale.append("CPU-only Economy keeps Whisper local ($0) and routes summarization to Groq low-cost/free tier.")
    elif eff_profile == "performance":
        rec_mode = "hybrid"
        asr_provider = "groq"
        llm_provider = "openai" if tnum <= 3 else "cerebras"
        rationale.append("Performance uses cloud low-latency Whisper + fast cloud LLM for sub-10s post-call summaries.")
        warnings.append("Cloud providers require explicit consent in Cloud Vault & Consent before sending meeting data.")
    else:  # balanced
        if tnum >= 4:
            rec_mode = "local_embedded"
            asr_provider = "local_embedded"
            llm_provider = "local_embedded"
            rationale.append("Your GPU runs Whisper Large-v3-Turbo + Qwen 2.5 7B smoothly on-device at $0.00/meeting.")
        else:
            rec_mode = "hybrid"
            asr_provider = "local_embedded"
            llm_provider = "gemini"
            rationale.append("Balanced keeps audio transcription local and recommends Hybrid cloud LLM to avoid slow CPU inference.")
            warnings.append("Gemini Free Tier may use inputs to improve products; use Paid Tier or Local-Only for sensitive calls.")

    model_fits = {
        entry["id"]: evaluate_model_fit(hw, entry)
        for entry in MODEL_CATALOG
    }
    cost_estimates = {
        "30m": estimate_meeting_costs(30, llm_provider=llm_provider, asr_provider=asr_provider),
        "60m": estimate_meeting_costs(60, llm_provider=llm_provider, asr_provider=asr_provider),
        "120m": estimate_meeting_costs(120, llm_provider=llm_provider, asr_provider=asr_provider),
    }
    cloud_comparison = {
        pid: estimate_meeting_costs(60, llm_provider=pid, asr_provider=("groq" if pid == "cerebras" else pid))
        for pid in ("gemini", "openai", "groq", "cerebras")
    }

    installed_ids = {m["id"] for m in (installed_models or []) if m.get("installed")}
    return {
        "tier": tier,
        "profile": eff_profile,
        "recommended_mode": rec_mode,
        "asr_provider": asr_provider,
        "llm_provider": llm_provider,
        "recommended_asr_model_id": rec_asr_model,
        "recommended_llm_model_id": rec_llm_model,
        "recommended_models_installed": {
            "asr": rec_asr_model in installed_ids,
            "llm": rec_llm_model in installed_ids,
        },
        "vram_budget": {
            "total_vram_mb": int(hw.get("max_vram_mb") or 0),
            "live_call_policy": "whisper_server_only" if int(hw.get("max_vram_mb") or 0) <= 10240 else "dual_resident",
        },
        "model_fits": model_fits,
        "cost_estimates": cost_estimates,
        "cloud_comparison_60m": cloud_comparison,
        "rationale": rationale,
        "warnings": warnings,
    }
