"""Policy Engine — echelon 2. Zones, default-deny, Windows deny patterns.

Every fs operation passes check_op() against the CURRENT state, not the plan.
Invariant: nothing unknown is ever AUTO; PROTECTED is never mutated; local
mutations inside CLOUD_SYNCED roots are forbidden (they propagate to cloud).
"""

from __future__ import annotations

import os
import re

PROTECTED = "PROTECTED"
APP_MANAGED = "APP_MANAGED"
CLOUD_SYNCED = "CLOUD_SYNCED"
ASK = "ASK"
AUTO = "AUTO"
STRICTNESS = {AUTO: 0, ASK: 1, CLOUD_SYNCED: 2, APP_MANAGED: 3, PROTECTED: 4}

# Windows protected patterns (case-insensitive, match anywhere in path).
WINDOWS_PROTECTED = [
    r"^[a-z]:\\windows(\\|$)", r"^[a-z]:\\program files( \(x86\))?(\\|$)",
    r"^[a-z]:\\programdata(\\|$)", r"\\system volume information(\\|$)",
    r"\\\$recycle\.bin(\\|$)", r"\\windows\.old(\\|$)",
    r"(^|\\)(pagefile|hiberfil|swapfile)\.sys$",
    r"\\\.git(\\|$)", r"\\\.ssh(\\|$)",
    r"^[a-z]:\\recovery(\\|$)", r"^[a-z]:\\\$winreagent(\\|$)",
    r"\\appdata\\local\\packages(\\|$)",
]
WINDOWS_APP_MANAGED = [
    r"\\appdata(\\|$)", r"\\node_modules(\\|$)", r"\\venv(\\|$)",
    r"\\\.venv(\\|$)", r"\\steamlibrary(\\|$)", r"\\steamapps(\\|$)",
]
# User %TEMP% lives under AppData but is a sanctioned user area (user_temp
# AUTO class with its own guards). System temp (C:\Windows\Temp) stays
# PROTECTED via WINDOWS_PROTECTED above.
WINDOWS_USER_AREAS = [r"\\appdata\\local\\temp(\\|$)"]
CLOUD_ROOT_MARKERS = [
    r"\\onedrive([^\\]*)(\\|$)", r"\\google drive(\\|$)", r"\\my drive(\\|$)",
    r"\\yandexdisk(\\|$)", r"\\яндекс\.?диск(\\|$)", r"\\dropbox(\\|$)",
]
# POSIX equivalents (core is cross-platform; Windows first).
POSIX_PROTECTED = [
    r"^/(etc|usr|bin|sbin|lib|lib64|boot|dev|proc|sys|var/lib)(/|$)",
    r"/\.git(/|$)", r"/\.ssh(/|$)",
]
POSIX_APP_MANAGED = [r"/node_modules(/|$)", r"/\.venv(/|$)", r"/venv(/|$)"]


def _matches(path_norm: str, patterns) -> bool:
    return any(re.search(p, path_norm) for p in patterns)


def classify_path(path: str, overrides=None, cloud_roots=None) -> tuple[str, str]:
    """Return (zone, reason) for a path. Default-deny: unknown -> ASK.

    Drive-letter paths are recognized on ANY host OS (cross-platform tests).
    """
    raw = str(path)
    win = bool(re.match(r"^[a-zA-Z]:[\\/]", raw))
    if win:
        pn = raw.casefold().replace("/", "\\")
    else:
        pn = os.path.abspath(raw).casefold()
    for ov in overrides or []:
        pat = ov["path_pattern"].casefold()
        if pat in pn:
            return ov["directive"], f"user override: {ov.get('note', '')}"
    if win:
        if _matches(pn, WINDOWS_PROTECTED):
            return PROTECTED, "windows protected pattern"
        if _matches(pn, CLOUD_ROOT_MARKERS) or any(
                pn.startswith(r.casefold()) for r in cloud_roots or []):
            return CLOUD_SYNCED, "cloud sync root"
        if _matches(pn, WINDOWS_APP_MANAGED) and not _matches(pn, WINDOWS_USER_AREAS):
            return APP_MANAGED, "app-managed pattern"
    else:
        if _matches(pn, POSIX_PROTECTED):
            return PROTECTED, "posix protected pattern"
        if _matches(pn, POSIX_APP_MANAGED):
            return APP_MANAGED, "app-managed pattern"
    return ASK, "default-deny: user/unknown area"


def classify_text_paths(blob: str):
    """Guard helper: scan a tool-args blob for PROTECTED path mentions."""
    blob = blob.replace("\\\\", "\\")  # unescape JSON double backslashes
    for m in re.finditer(r"[a-z]:\\[^\s\"']+|/[^\s\"']{3,}", blob.casefold()):
        zone, reason = classify_path(m.group(0))
        if zone == PROTECTED:
            return zone, reason
    return ASK, ""


def check_op(conn, op: dict, policy: dict, allow_auto: bool = False) -> tuple[bool, str]:
    """Validate one expanded operation against current map + policy.

    op: {kind: mkdir|move|trash|rmdir, src, dst?, class?}
    Returns (ok, reason). Used by planner validation AND executor preflight.
    """
    from . import mapdb

    kind = op.get("kind")
    src = op.get("src", "")
    dst = op.get("dst", "")
    overrides = [dict(r) for r in conn.execute("SELECT * FROM overrides")]
    cloud_roots = [r["root"] for r in conn.execute(
        "SELECT root FROM volumes WHERE role='cloud'")] if conn else []

    if policy.get("kill_switch"):
        return False, "kill switch engaged"

    for p in ([src] + ([dst] if dst else [])):
        if not p:
            continue
        zone, reason = classify_path(p, overrides, cloud_roots)
        if zone == PROTECTED:
            return False, f"PROTECTED: {p} ({reason})"
        if zone == CLOUD_SYNCED and kind in ("move", "trash", "rmdir"):
            return False, f"local mutation inside CLOUD_SYNCED forbidden: {p}"
        if zone == APP_MANAGED and kind in ("move", "trash", "rmdir"):
            return False, f"APP_MANAGED internals must not be moved: {p}"
        if zone == ASK and not allow_auto:
            # ASK items require an approved plan; executor passes allow_auto=True
            # only for plans whose approval hash was verified upstream.
            if not op.get("_approved"):
                return False, f"ASK zone requires approved plan: {p}"
    if kind == "rmdir":
        if os.path.exists(src) and os.listdir(src):
            return False, f"rmdir target not empty: {src}"
    if kind == "trash" and policy.get("retention_days", 30) < 7:
        return False, "retention below invariant minimum (7 days)"
    return True, "ok"
