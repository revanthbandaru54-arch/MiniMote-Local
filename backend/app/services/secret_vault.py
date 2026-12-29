"""Windows DPAPI-encrypted secret vault for API keys, OAuth tokens, and passcodes."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from typing import Any

from app.config import get_app_data_dir

_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_available() -> bool:
    return sys.platform == "win32" and hasattr(ctypes, "windll")


def _dpapi_protect(plaintext: bytes) -> bytes:
    if not _dpapi_available():
        return base64.b64encode(plaintext)
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    in_blob = _DATA_BLOB(len(plaintext), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "MiniMoteVault",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(ctypes.get_last_error(), "CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if not _dpapi_available():
        return base64.b64decode(ciphertext)
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    in_blob = _DATA_BLOB(len(ciphertext), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(ctypes.get_last_error(), "CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def mask_secret(value: str | None) -> str | None:
    if not value:
        return None
    s = value.strip()
    if not s:
        return None
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}...{s[-4:]}"


class SecretVault:
    """Thread-safe DPAPI-encrypted key-value store persisted at `<app_data_dir>/vault.bin`."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._memory_fallback: dict[str, str] = {}

    def _vault_path(self) -> Path:
        return get_app_data_dir() / "vault.bin"

    def _load_locked(self) -> dict[str, str]:
        if not _dpapi_available():
            return dict(self._memory_fallback)
        path = self._vault_path()
        if not path.is_file():
            return {}
        try:
            raw = path.read_bytes()
            if not raw:
                return {}
            decrypted = _dpapi_unprotect(raw)
            data = json.loads(decrypted.decode("utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if v is not None}
            return {}
        except Exception:
            return {}

    def _save_locked(self, data: dict[str, str]) -> None:
        if not _dpapi_available():
            self._memory_fallback = dict(data)
            return
        path = self._vault_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        encrypted = _dpapi_protect(payload)
        fd, tmp_name = tempfile.mkstemp(prefix="vault_", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(encrypted)
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def set_secret(self, key: str, value: str) -> None:
        clean_key = (key or "").strip()
        if not clean_key:
            raise ValueError("Vault key must not be empty.")
        with self._lock:
            data = self._load_locked()
            data[clean_key] = str(value)
            self._save_locked(data)

    def get_secret(self, key: str) -> str | None:
        clean_key = (key or "").strip()
        if not clean_key:
            return None
        with self._lock:
            data = self._load_locked()
            val = data.get(clean_key)
            return str(val) if val is not None else None

    def delete_secret(self, key: str) -> bool:
        clean_key = (key or "").strip()
        if not clean_key:
            return False
        with self._lock:
            data = self._load_locked()
            if clean_key not in data:
                return False
            del data[clean_key]
            self._save_locked(data)
            return True

    def has_secret(self, key: str) -> bool:
        val = self.get_secret(key)
        return bool(val and val.strip())

    def list_keys(self) -> list[str]:
        with self._lock:
            return sorted(self._load_locked().keys())

    def is_dpapi_protected(self) -> bool:
        return _dpapi_available()

    def get_masked(self, key: str) -> str | None:
        return mask_secret(self.get_secret(key))

    def vault_info(self) -> dict[str, Any]:
        return {
            "dpapi_enabled": _dpapi_available(),
            "storage": str(self._vault_path()) if _dpapi_available() else "in_memory",
            "key_count": len(self.list_keys()),
        }


secret_vault = SecretVault()
