"""Cross-vendor hardware detection (CPU, RAM, Vulkan/NVIDIA GPU) and tiering."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import threading
from typing import Any, Literal

from app.config import get_bundled_bin_dir, get_models_dir

TierName = Literal["lite", "balanced", "high"]

_CACHE_LOCK = threading.Lock()
_CACHED_PROFILE: dict[str, Any] | None = None

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def recommend_tier(vram_mb: int, ram_mb: int) -> TierName:
    """Pure tier recommendation based on peak discrete GPU VRAM and system RAM."""
    if vram_mb >= 11500 and ram_mb >= 24000:
        return "high"
    if vram_mb >= 6500 and ram_mb >= 12000:
        return "balanced"
    return "lite"


def estimate_model_vram_mb(
    weights_mb: float,
    layers: int,
    kv_heads: int,
    head_dim: int,
    ctx_len: int = 8192,
    kv_bytes: int = 1,
    overhead_mb: int = 512,
) -> int:
    """Estimate peak VRAM (MB) including weights, KV cache, and runtime overhead."""
    kv_cache_mb = (2.0 * layers * kv_heads * head_dim * ctx_len * kv_bytes) / (1024.0 * 1024.0)
    return int(round(max(0.0, weights_mb) + max(0.0, kv_cache_mb) + overhead_mb))


def _check_avx2_support() -> bool:
    if sys.platform == "win32":
        try:
            # PF_AVX2_INSTRUCTIONS_AVAILABLE = 40
            return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))
        except Exception:
            return False
    return False


def _get_disk_free_gb(target_dir: Path | None = None) -> float:
    try:
        path = target_dir or get_models_dir()
        path.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(str(path))
        return round(usage.free / (1024.0 ** 3), 2)
    except Exception:
        return 0.0


def detect_installed_browsers() -> dict[str, str | None]:
    """Detect installed Microsoft Edge and Google Chrome executables for Playwright."""
    candidates: dict[str, list[str]] = {
        "msedge": [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
        "chrome": [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe"),
        ],
    }
    result: dict[str, str | None] = {"msedge": None, "chrome": None}
    for key, paths in candidates.items():
        for p in paths:
            if p and Path(p).is_file():
                result[key] = p
                break
        if result[key] is None:
            found = shutil.which(key)
            if found:
                result[key] = found
    return result


def _get_cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if val and str(val).strip():
                    return str(val).strip()
        except OSError:
            pass
    return platform.processor() or platform.machine() or "Unknown CPU"


def _get_ram_info_mb() -> tuple[int, int]:
    if sys.platform == "win32":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                total_mb = int(stat.ullTotalPhys // (1024 * 1024))
                avail_mb = int(stat.ullAvailPhys // (1024 * 1024))
                return total_mb, avail_mb
        except Exception:
            pass
    return 0, 0


def _run_probe(cmd: list[str], timeout: float = 5.0) -> str:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
        return ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    except Exception:
        return ""


def parse_llama_devices_output(output: str) -> list[dict[str, Any]]:
    """Parse `llama-server --list-devices` output into GPU descriptors."""
    gpus: list[dict[str, Any]] = []
    # Typical lines:
    #   Vulkan0: NVIDIA GeForce RTX 5060 Laptop GPU (8151 MiB, 7800 MiB free)
    #   CUDA0: NVIDIA GeForce RTX 4070 (12282 MiB, 11800 MiB free)
    pattern = re.compile(
        r"^\s*(Vulkan|CUDA|ROCm|Metal|SYCL|HIP)(\d*)\s*:\s*(.+?)"
        r"(?:\s*\((\d+)\s*MiB(?:\s*,\s*(\d+)\s*MiB\s*free)?\))?\s*$",
        re.IGNORECASE,
    )
    for line in (output or "").splitlines():
        m = pattern.match(line)
        if not m:
            continue
        backend = m.group(1).lower()
        name = m.group(3).strip()
        total_mb = int(m.group(4)) if m.group(4) else 0
        free_mb = int(m.group(5)) if m.group(5) else total_mb
        vendor = "other"
        low_name = name.lower()
        if "nvidia" in low_name or "geforce" in low_name or "rtx" in low_name or "gtx" in low_name:
            vendor = "nvidia"
        elif "amd" in low_name or "radeon" in low_name:
            vendor = "amd"
        elif "intel" in low_name or "arc" in low_name or "iris" in low_name or "uhd" in low_name:
            vendor = "intel"
        gpus.append(
            {
                "name": name,
                "backend": backend,
                "vendor": vendor,
                "vram_total_mb": total_mb,
                "vram_free_mb": free_mb,
                "device_id": f"{m.group(1)}{m.group(2)}",
            }
        )
    return gpus


def _probe_nvidia_smi() -> list[dict[str, Any]]:
    output = _run_probe(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,memory.free",
            "--format=csv,noheader,nounits",
        ],
        timeout=4.0,
    )
    if not output:
        return []
    gpus: list[dict[str, Any]] = []
    for line in output.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            total_mb = int(float(parts[1]))
            free_mb = int(float(parts[2]))
        except ValueError:
            continue
        gpus.append(
            {
                "name": parts[0],
                "backend": "nvidia_smi",
                "vendor": "nvidia",
                "vram_total_mb": total_mb,
                "vram_free_mb": free_mb,
                "device_id": "NVIDIA",
            }
        )
    return gpus


def _probe_windows_registry_gpus() -> list[dict[str, Any]]:
    if sys.platform != "win32":
        return []
    gpus: list[dict[str, Any]] = []
    try:
        import winreg

        base_path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base_path) as base_key:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(base_key, idx)
                    idx += 1
                except OSError:
                    break
                if not sub_name.isdigit():
                    continue
                try:
                    with winreg.OpenKey(base_key, sub_name) as sub_key:
                        desc, _ = winreg.QueryValueEx(sub_key, "DriverDesc")
                        name = str(desc).strip()
                        if not name or "microsoft basic" in name.lower():
                            continue
                        vram_mb = 0
                        for reg_val in ("HardwareInformation.qwMemorySize", "HardwareInformation.MemorySize"):
                            try:
                                mem, _ = winreg.QueryValueEx(sub_key, reg_val)
                                if isinstance(mem, int) and mem > 0:
                                    vram_mb = int(mem // (1024 * 1024))
                                    break
                                if isinstance(mem, (bytes, bytearray)) and len(mem) in (4, 8):
                                    vram_mb = int(int.from_bytes(mem, "little") // (1024 * 1024))
                                    break
                            except OSError:
                                pass
                        low_name = name.lower()
                        vendor = (
                            "nvidia"
                            if "nvidia" in low_name
                            else "amd"
                            if ("amd" in low_name or "radeon" in low_name)
                            else "intel"
                            if "intel" in low_name
                            else "other"
                        )
                        gpus.append(
                            {
                                "name": name,
                                "backend": "registry",
                                "vendor": vendor,
                                "vram_total_mb": vram_mb,
                                "vram_free_mb": vram_mb,
                                "device_id": f"GPU{sub_name}",
                            }
                        )
                except OSError:
                    continue
    except OSError:
        pass
    return gpus


def detect_hardware(
    bin_dir: Path | None = None,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Detect CPU, RAM, and GPU (Vulkan / NVIDIA / registry) and recommend a model tier."""
    global _CACHED_PROFILE
    with _CACHE_LOCK:
        if _CACHED_PROFILE is not None and not force_refresh:
            return _CACHED_PROFILE

    effective_bin = bin_dir or get_bundled_bin_dir()
    llama_server = effective_bin / "llama" / "llama-server.exe"

    cpu_name = _get_cpu_name()
    cpu_cores = os.cpu_count() or 1
    ram_total_mb, ram_available_mb = _get_ram_info_mb()

    vulkan_gpus: list[dict[str, Any]] = []
    if llama_server.is_file():
        out = _run_probe([str(llama_server), "--list-devices"], timeout=6.0)
        vulkan_gpus = parse_llama_devices_output(out)

    nvidia_gpus = _probe_nvidia_smi()

    # Merge: prefer Vulkan device list for actual runtime acceleration, enrich VRAM from nvidia-smi
    merged_gpus: list[dict[str, Any]] = []
    if vulkan_gpus:
        for vg in vulkan_gpus:
            entry = dict(vg)
            if entry["vram_total_mb"] == 0 and entry["vendor"] == "nvidia":
                for ng in nvidia_gpus:
                    if ng["name"].lower() in entry["name"].lower() or entry["name"].lower() in ng["name"].lower():
                        entry["vram_total_mb"] = ng["vram_total_mb"]
                        entry["vram_free_mb"] = ng["vram_free_mb"]
                        break
            merged_gpus.append(entry)
    elif nvidia_gpus:
        merged_gpus = nvidia_gpus
    else:
        merged_gpus = _probe_windows_registry_gpus()

    def _gpu_rank(g: dict[str, Any]) -> tuple[int, int]:
        name_low = str(g.get("name") or "").lower()
        vendor = str(g.get("vendor") or "")
        # Prefer discrete NVIDIA / Radeon RX GPUs over integrated Radeon 610M/780M / Intel UHD/Iris
        is_igpu = any(tok in name_low for tok in ("610m", "680m", "740m", "760m", "780m", "890m", "graphics", "uhd", "iris"))
        if vendor == "nvidia" and not is_igpu:
            priority = 3
        elif vendor == "amd" and not is_igpu:
            priority = 2
        elif vendor == "intel" and "arc" in name_low:
            priority = 2
        elif not is_igpu:
            priority = 1
        else:
            priority = 0
        return (priority, int(g.get("vram_total_mb") or 0))

    primary_gpu = max(merged_gpus, key=_gpu_rank) if merged_gpus else None
    max_vram_mb = int(primary_gpu.get("vram_total_mb") or 0) if primary_gpu else 0
    preferred_device_id = (
        str(primary_gpu.get("device_id"))
        if (primary_gpu and primary_gpu.get("backend") == "vulkan")
        else None
    )
    vulkan_available = bool(vulkan_gpus)
    has_gpu = bool(primary_gpu and (vulkan_available or max_vram_mb >= 2048))

    tier = recommend_tier(max_vram_mb, ram_total_mb)
    if primary_gpu:
        vram_gb = primary_gpu["vram_total_mb"] / 1024.0
        backend_label = "Vulkan" if vulkan_available else primary_gpu["backend"].upper()
        gpu_summary = (
            f"{primary_gpu['name']} · {vram_gb:.1f} GB VRAM ({backend_label})"
            if vram_gb >= 0.5
            else f"{primary_gpu['name']} ({backend_label})"
        )
    else:
        gpu_summary = f"CPU Only · {cpu_cores} cores"

    gpu_vendor = str(primary_gpu.get("vendor") or "none") if primary_gpu else "none"
    disk_free_gb = _get_disk_free_gb()
    avx2_supported = _check_avx2_support()
    browsers = detect_installed_browsers()

    profile = {
        "cpu_name": cpu_name,
        "cpu_cores": cpu_cores,
        "avx2_supported": avx2_supported,
        "ram_total_mb": ram_total_mb,
        "ram_available_mb": ram_available_mb,
        "disk_free_gb": disk_free_gb,
        "gpus": merged_gpus,
        "primary_gpu": primary_gpu,
        "gpu_vendor": gpu_vendor,
        "max_vram_mb": max_vram_mb,
        "has_gpu": has_gpu,
        "vulkan_available": vulkan_available,
        "preferred_device_id": preferred_device_id,
        "recommended_tier": tier,
        "gpu_summary": gpu_summary,
        "installed_browsers": browsers,
    }
    with _CACHE_LOCK:
        _CACHED_PROFILE = profile
    return profile
