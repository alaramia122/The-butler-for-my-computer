"""Windows file-system helpers: long paths, placeholders, ADS, locks.

All Windows-specific calls are platform-guarded; on other OSes the helpers
degrade to safe POSIX equivalents so the core stays testable everywhere.
"""

from __future__ import annotations

import os
import shutil
import sys

FILE_ATTRIBUTE_OFFLINE = 0x00001000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400

_PLACEHOLDER_MASK = (FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN
                     | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)


def long_path(path: str) -> str:
    """\\\\?\\ prefix for >260-char Windows paths (idempotent, UNC-aware)."""
    if sys.platform != "win32":
        return path
    p = os.path.abspath(path)
    if p.startswith("\\\\?\\"):
        return p
    if len(p) < 260:
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def is_placeholder(attrs: int) -> bool:
    """Cloud placeholder (OneDrive Files On-Demand etc.) — never read/move."""
    return bool(attrs & _PLACEHOLDER_MASK)


def stat_attrs(path: str) -> int:
    try:
        st = os.stat(path, follow_symlinks=False)
        return getattr(st, "st_file_attributes", 0)
    except OSError:
        return 0


def is_reparse(path: str) -> bool:
    return bool(stat_attrs(path) & FILE_ATTRIBUTE_REPARSE_POINT)


def is_locked(path: str) -> bool:
    """True if another process holds the file without share access (Windows).

    Uses CreateFileW with dwShareMode=0; ERROR_SHARING_VIOLATION (32) means
    locked. Elsewhere: best-effort False (executor retries on OSError anyway).
    """
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    GENERIC_READ = 0x80000000
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = wintypes.HANDLE
    h = k32.CreateFileW(long_path(path), GENERIC_READ, 0, None,
                        OPEN_EXISTING, 0x80, None)  # FILE_FLAG_BACKUP_SEMANTICS
    if h == INVALID_HANDLE_VALUE or h is None:
        return ctypes.GetLastError() == 32
    k32.CloseHandle(h)
    return False


def copy_with_streams(src: str, dst: str) -> None:
    """Copy a file preserving alternate data streams (Windows).

    Main stream via shutil.copy2; extra streams enumerated with
    FindFirstStreamW/FindNextStreamW and copied byte-wise. On non-Windows
    (or if enumeration fails) falls back to shutil.copy2 — the executor's
    SHA-256 verify still guarantees main-stream integrity.
    """
    shutil.copy2(long_path(src), long_path(dst))
    if sys.platform != "win32":
        return
    try:
        _copy_extra_streams(src, dst)
    except OSError:
        pass  # main stream already copied+verified by caller


def _copy_extra_streams(src: str, dst: str) -> None:
    import ctypes
    from ctypes import wintypes

    class WIN32_FIND_STREAM_DATA(ctypes.Structure):
        _fields_ = [("StreamSize", ctypes.c_longlong),
                    ("cStreamName", ctypes.c_wchar * 296)]

    k32 = ctypes.windll.kernel32
    FindFirst = k32.FindFirstStreamW
    FindFirst.argtypes = [wintypes.LPCWSTR, ctypes.c_int,
                          ctypes.POINTER(WIN32_FIND_STREAM_DATA), wintypes.DWORD]
    FindFirst.restype = wintypes.HANDLE
    FindNext = k32.FindNextStreamW
    FindNext.argtypes = [wintypes.HANDLE, ctypes.POINTER(WIN32_FIND_STREAM_DATA)]
    FindNext.restype = wintypes.BOOL

    data = WIN32_FIND_STREAM_DATA()
    h = FindFirst(long_path(src), 0, ctypes.byref(data), 0)
    if h == ctypes.c_void_p(-1).value:
        return
    try:
        while True:
            name = data.cStreamName
            if name and name != "::$DATA":
                stream = name.split(":")[1] if ":" in name else ""
                if stream:
                    with open(long_path(src) + ":" + stream, "rb") as fi, \
                         open(long_path(dst) + ":" + stream, "wb") as fo:
                        shutil.copyfileobj(fi, fo)
            if not FindNext(h, ctypes.byref(data)):
                break
    finally:
        k32.FindClose(h)
