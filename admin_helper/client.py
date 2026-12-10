"""Client side of the admin-helper named pipe (Windows only)."""

from __future__ import annotations

import json
import sys

PIPE = r"\\.\pipe\fs-butler-admin"


def request(item_id: str, target=None, rollback: bool = False) -> dict:
    if sys.platform != "win32":
        return {"ok": False, "error": "admin-helper works on Windows only"}
    import ctypes
    from ctypes import wintypes

    payload = json.dumps({"v": 1, "op": item_id, "target": target,
                          "rollback": rollback}).encode("utf-8")
    k32 = ctypes.windll.kernel32
    GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
    OPEN_EXISTING = 3
    k32.CreateFileW.restype = wintypes.HANDLE
    h = k32.CreateFileW(PIPE, GENERIC_READ | GENERIC_WRITE, 0, None,
                        OPEN_EXISTING, 0, None)
    if h == ctypes.c_void_p(-1).value:
        return {"ok": False,
                "error": f"helper pipe unavailable (err {ctypes.GetLastError()}); "
                         "установлен ли helper? уровень 0: используйте .ps1"}
    try:
        written = wintypes.DWORD()
        buf = ctypes.create_string_buffer(payload)
        if not k32.WriteFile(h, buf, len(payload), ctypes.byref(written), None):
            return {"ok": False, "error": "pipe write failed"}
        chunks = []
        read = wintypes.DWORD()
        rbuf = ctypes.create_string_buffer(65536)
        while True:
            ok = k32.ReadFile(h, rbuf, 65536, ctypes.byref(read), None)
            if not ok or read.value == 0:
                break
            chunks.append(rbuf.raw[:read.value])
            if read.value < 65536:
                break
        return json.loads(b"".join(chunks).decode("utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "error": str(e)}
    finally:
        k32.CloseHandle(h)
