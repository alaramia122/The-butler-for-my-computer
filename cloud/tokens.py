"""Cloud OAuth token storage — OS-protected, never in configs/repo.

Windows: DPAPI (CryptProtectData, current-user scope) blob file.
Other OS: 0600 JSON file (dev only; production target is Windows).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _dpapi_protect(data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    k32 = ctypes.windll.kernel32
    blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data),
                                              ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not crypt32.CryptProtectData(ctypes.byref(blob_in), "fs-butler", None,
                                    None, None, 0, ctypes.byref(blob_out)):
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        k32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    k32 = ctypes.windll.kernel32
    blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data),
                                              ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None,
                                      None, None, 0, ctypes.byref(blob_out)):
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        k32.LocalFree(blob_out.pbData)


def save(data_dir, service: str, tokens: dict):
    p = Path(data_dir) / "cloud_tokens"
    p.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(tokens).encode("utf-8")
    f = p / f"{service}.bin"
    if sys.platform == "win32":
        f.write_bytes(_dpapi_protect(raw))
    else:
        f.write_bytes(raw)
        os.chmod(f, 0o600)


def load(data_dir, service: str) -> dict | None:
    f = Path(data_dir) / "cloud_tokens" / f"{service}.bin"
    if not f.exists():
        return None
    raw = f.read_bytes()
    if sys.platform == "win32":
        raw = _dpapi_unprotect(raw)
    try:
        return json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def delete(data_dir, service: str):
    f = Path(data_dir) / "cloud_tokens" / f"{service}.bin"
    if f.exists():
        f.unlink()
