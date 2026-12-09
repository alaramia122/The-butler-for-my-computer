"""Volume inventory, SSD/HDD detection, role proposal (semi-automatic wizard).

Windows: Get-Volume + Get-PhysicalDisk via PowerShell (STUB until integration
on the target machine). Generic fallback keeps tests/dev on any OS working.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, asdict


@dataclass
class Volume:
    id: str
    letter: str
    root: str
    fs: str = ""
    media: str = "unknown"      # SSD | HDD | unknown
    role: str = "exclude"       # system | data | archive | backup | exclude | cloud
    capacity: int = 0
    free: int = 0
    free_target_pct: float = 15.0

    def as_dict(self):
        return asdict(self)


def inventory_windows() -> list[Volume]:
    """STUB(integration): run on Windows 10 target.

    Uses Get-Volume (letters, size, free, fs) joined with Get-PhysicalDisk
    (MediaType SSD/HDD) via Get-Partition. Returns Volume list.
    """
    if sys.platform != "win32":
        raise RuntimeError("Windows-only; use inventory_generic() elsewhere")
    ps = (
        "Get-Volume | Where-Object DriveLetter | ForEach-Object {"
        " $p = $_ | Get-Partition | Get-PhysicalDisk -ErrorAction SilentlyContinue;"
        " [pscustomobject]@{Letter=$_.DriveLetter; FS=$_.FileSystem;"
        " Size=$_.Size; Free=$_.SizeRemaining;"
        " Media=($p | Select-Object -First 1).MediaType} } | ConvertTo-Json"
    )
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                         capture_output=True, text=True, timeout=60)
    data = json.loads(out.stdout or "[]")
    if isinstance(data, dict):
        data = [data]
    vols = []
    for d in data:
        letter = str(d.get("Letter", ""))
        if not letter:
            continue
        vols.append(Volume(
            id=f"win-{letter}", letter=letter + ":", root=letter + ":\\",
            fs=str(d.get("FS", "")), media=str(d.get("Media", "unknown")),
            capacity=int(d.get("Size") or 0), free=int(d.get("Free") or 0)))
    return vols


def inventory_generic(roots=None) -> list[Volume]:
    """Dev/test fallback: volumes from explicit roots or the filesystem root."""
    roots = roots or ["/"]
    vols = []
    for i, r in enumerate(roots):
        usage = shutil.disk_usage(r)
        vols.append(Volume(id=f"vol-{i}", letter="", root=str(r),
                           capacity=usage.total, free=usage.free))
    return vols


def propose_role(vol: Volume, top_entries: list[str] | None = None) -> str:
    """Heuristic role proposal — the wizard asks the human to confirm."""
    entries = [e.casefold() for e in top_entries or []]
    if "windows" in entries or vol.letter.upper() == "C:":
        return "system"
    if any(k in entries for k in ("backup", "backups", "бэкапы")):
        return "backup"
    if vol.media == "HDD":
        return "archive"
    if vol.media == "SSD":
        return "data"
    return "archive"


TARGETS = {"system": 30.0, "data": 15.0, "archive": 10.0, "backup": 10.0}


def apply_role(vol: Volume, role: str) -> Volume:
    vol.role = role
    vol.free_target_pct = TARGETS.get(role, 15.0)
    return vol


def volume_of(path: str, volumes: list[Volume]) -> Volume | None:
    """Longest-root match (works for drive letters and mount points)."""
    import os
    pn = os.path.abspath(str(path)).casefold()
    best = None
    for v in volumes:
        r = os.path.abspath(v.root).casefold()
        if pn.startswith(r) and (best is None or len(r) > len(best.root)):
            best = v
    return best
