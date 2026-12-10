"""Sleep/idle awareness (§5.3, §8.5). Windows parts guarded by platform.

Tick history lets the steward LEARN active hours from when the PC is awake
and detect sleep gaps (power-jump) so catch-up runs never happen at night.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

TICK_KEEP_DAYS = 14
SLEEP_GAP_SEC = 2 * 3600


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
    a, b = hours["from"], hours["to"]
    if a <= b:
        return a <= hour < b
    return hour >= a or hour < b  # overnight window (e.g. 22-06)


# ---------------------------------------------------------------- tick history
def _ticks_path(data_dir):
    return Path(data_dir) / "ticks.jsonl"


def record_tick(data_dir, now=None):
    """Append a watch tick; prune older than TICK_KEEP_DAYS. Returns sleep gap."""
    now = now or time.time()
    p = _ticks_path(data_dir)
    ticks = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                ticks.append(float(line))
            except ValueError:
                continue
    gap = now - ticks[-1] if ticks else 0
    ticks = [t for t in ticks if now - t < TICK_KEEP_DAYS * 86400] + [now]
    p.write_text("\n".join(str(t) for t in ticks) + "\n", encoding="utf-8")
    return gap if gap > SLEEP_GAP_SEC else 0


def _load_ticks(data_dir):
    p = _ticks_path(data_dir)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(float(line))
        except ValueError:
            continue
    return out


def learn_active_hours(data_dir, min_ticks=48):
    """Learn the awake window from tick histogram (None if not enough data).

    Take the busiest hours covering >=90% of ticks; pad to >=8h width.
    Never overrides a user-set window.
    """
    ticks = _load_ticks(data_dir)
    if len(ticks) < min_ticks:
        return None
    hist = [0] * 24
    for t in ticks:
        hist[time.localtime(t).tm_hour] += 1
    order = sorted(range(24), key=lambda h: -hist[h])
    covered, chosen = 0, []
    for h in order:
        chosen.append(h)
        covered += hist[h]
        if covered >= 0.9 * len(ticks):
            break
    a, b = min(chosen), max(chosen) + 1
    if b - a < 8:  # pad symmetrically, clamp to day
        a = max(0, a - (8 - (b - a)) // 2)
        b = min(24, a + 8)
        a = max(0, b - 8)
    return {"from": a, "to": b, "source": "learned", "wake_timers": False}


def maybe_update_hours(data_dir):
    """Apply learned hours unless the user pinned their own. Returns hours."""
    cur = load_active_hours(data_dir)
    if cur.get("source") == "user":
        return cur
    learned = learn_active_hours(data_dir)
    if learned and (learned["from"], learned["to"]) != (cur["from"], cur["to"]):
        save_active_hours(data_dir, learned)
        return learned
    return cur
