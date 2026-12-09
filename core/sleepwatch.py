"""Sleep/idle awareness (§5.3, §8.5). Windows parts guarded by platform."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def idle_seconds():
    """Seconds since last user input. Windows: GetLastInputInfo. Else None."""
    if sys.platform != "win32":
        return None
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0
    return None


def is_idle(threshold_sec=300):
    s = idle_seconds()
    return True if s is None else s >= threshold_sec


def load_active_hours(data_dir):
    p = Path(data_dir) / "active_hours.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"from": 8, "to": 23, "source": "default", "wake_timers": False}


def save_active_hours(data_dir, hours):
    (Path(data_dir) / "active_hours.json").write_text(
        json.dumps(hours, ensure_ascii=False), encoding="utf-8")


def in_active_window(hours, hour: int) -> bool:
    return hours["from"] <= hour < hours["to"]
