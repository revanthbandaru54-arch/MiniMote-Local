"""Live CPU, RAM, and GPU VRAM telemetry sampler with non-cloud load-shedding advice."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from typing import Any

from app.services import hardware_service

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _sample_ram_mb() -> tuple[int, int, float]:
    total_mb, avail_mb = hardware_service._get_ram_info_mb()
    if total_mb <= 0:
        return 0, 0, 0.0
    used_mb = max(0, total_mb - avail_mb)
    pct = round((used_mb / total_mb) * 100.0, 1)
    return used_mb, total_mb, pct


def _sample_cpu_percent() -> float | None:
    if sys.platform != "win32":
        return None
    try:
        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]

        def _ft_to_int(ft: FILETIME) -> int:
            return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

        idle1, kernel1, user1 = FILETIME(), FILETIME(), FILETIME()
        idle2, kernel2, user2 = FILETIME(), FILETIME(), FILETIME()
        k32 = ctypes.windll.kernel32
        if not k32.GetSystemTimes(ctypes.byref(idle1), ctypes.byref(kernel1), ctypes.byref(user1)):
            return None
        time.sleep(0.08)
        if not k32.GetSystemTimes(ctypes.byref(idle2), ctypes.byref(kernel2), ctypes.byref(user2)):
            return None
        d_idle = _ft_to_int(idle2) - _ft_to_int(idle1)
        d_total = (_ft_to_int(kernel2) - _ft_to_int(kernel1)) + (_ft_to_int(user2) - _ft_to_int(user1))
        if d_total <= 0:
            return None
        return round(max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0)), 1)
    except Exception:
        return None


def _sample_nvidia_vram() -> dict[str, Any] | None:
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=_CREATE_NO_WINDOW,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
        if len(parts) < 4:
            return None
        used_mb = int(float(parts[1]))
        total_mb = int(float(parts[2]))
        gpu_util = float(parts[3])
        pct = round((used_mb / total_mb) * 100.0, 1) if total_mb else 0.0
        return {
            "name": parts[0],
            "vram_used_mb": used_mb,
            "vram_total_mb": total_mb,
            "vram_percent": pct,
            "gpu_util_percent": gpu_util,
        }
    except Exception:
        return None


def get_snapshot() -> dict[str, Any]:
    """Return current resource usage snapshot and local-only load-shedding advice."""
    ram_used_mb, ram_total_mb, ram_pct = _sample_ram_mb()
    cpu_pct = _sample_cpu_percent()
    hw = hardware_service.detect_hardware()
    gpu_stats = _sample_nvidia_vram() if hw.get("gpu_vendor") == "nvidia" else None

    vram_pct = gpu_stats["vram_percent"] if gpu_stats else 0.0
    pressure = "normal"
    advice: list[str] = []

    if ram_pct >= 90.0 or vram_pct >= 95.0:
        pressure = "critical"
        if vram_pct >= 95.0:
            advice.append("Unload idle LLM or switch to a smaller quantized model (e.g. 3B/4B Q4).")
        if ram_pct >= 90.0:
            advice.append("Close background apps or reduce local LLM context length to 8K.")
    elif ram_pct >= 78.0 or vram_pct >= 85.0:
        pressure = "elevated"
        if vram_pct >= 85.0:
            advice.append("VRAM is tight: keep LLM unloaded during live Whisper transcription.")
        if ram_pct >= 78.0:
            advice.append("System RAM is elevated; prefer sequential ASR then LLM processing.")

    return {
        "cpu_percent": cpu_pct,
        "ram_used_mb": ram_used_mb,
        "ram_total_mb": ram_total_mb,
        "ram_percent": ram_pct,
        "gpu": gpu_stats,
        "disk_free_gb": hw.get("disk_free_gb"),
        "pressure_level": pressure,
        "advice": advice,
    }
