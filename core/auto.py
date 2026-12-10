"""AUTO engine — generates standing-policy plans deterministically (0 tokens).

Every class has provable guards; every op passes Policy Engine; daily caps
count executed AND queued auto work; delay_hours gives the user a veto window;
plans are bound to the policy hash (policy change -> stale).
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import time

from . import mapdb, planner, policy, winfiles

PROJECT_MARKERS = (".git", "node_modules", "venv", ".venv", "__pycache__")
EXEC_EXTS = {".exe", ".msi", ".lnk", ".bat", ".cmd", ".ps1", ".scr", ".dll", ".sys"}
PARTIAL = 64 * 1024


def _partial_hash(path: str) -> str | None:
    try:
        size = os.path.getsize(path)
        h = hashlib.sha256()
        with open(path, "rb") as f:
            h.update(f.read(PARTIAL))
            if size > 2 * PARTIAL:
                f.seek(-PARTIAL, os.SEEK_END)
                h.update(f.read(PARTIAL))
        return h.hexdigest()
    except OSError:
        return None


def _full_hash(path: str) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _in_scope(path: str, scope: list) -> bool:
    if not scope:
        return True
    pn = os.path.abspath(path).casefold()
    return any(pn.startswith(os.path.abspath(s).casefold()) for s in scope)


def _in_project(path: str) -> bool:
    """Files inside a project tree are never auto-deduped."""
    parent = os.path.dirname(os.path.abspath(path))
    for _ in range(12):
        if any(os.path.exists(os.path.join(parent, m)) for m in PROJECT_MARKERS):
            return True
        nxt = os.path.dirname(parent)
        if nxt == parent:
            break
        parent = nxt
    return False


def _user_area(conn, path: str) -> bool:
    zone, _ = policy.classify_path(path)
    return zone == policy.ASK


def _age_ok(mtime: float, days: float, now: float) -> bool:
    return days <= 0 or (now - mtime) >= days * 86400


def _caps_remaining(conn, pol: dict, now: float) -> tuple[int, int]:
    day_ago = now - 86400
    row = conn.execute(
        "SELECT COUNT(*) c, COALESCE(SUM(bytes),0) b FROM auto_log WHERE ts>?",
        (day_ago,)).fetchone()
    ops_used, bytes_used = row["c"], row["b"]
    for p in conn.execute(
            "SELECT ops_json FROM plans WHERE origin='auto' AND status='approved'"):
        ops = json.loads(p["ops_json"])
        ops_used += len(ops)
        bytes_used += sum(o.get("size", 0) for o in ops)
    return (max(0, pol["max_ops_per_day"] - ops_used),
            max(0, pol["max_bytes_per_day"] - bytes_used))


def generate(conn, pol: dict, data_dir, now=None, hash_budget=2000) -> dict:
    """Build one AUTO plan (if any work passes guards+caps). Returns summary."""
    now = now or time.time()
    summary = {"classes": {}, "ops": 0, "bytes": 0, "plan_id": None}
    if pol.get("kill_switch"):
        return summary
    ops_left, bytes_left = _caps_remaining(conn, pol, now)
    if ops_left <= 0 or bytes_left <= 0:
        return summary

    cfg_path = os.path.join(str(data_dir), "config.json")
    cfg = {}
    if os.path.exists(cfg_path):
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
    classes = pol.get("classes", {})
    ops: list[dict] = []
    rationale: dict[str, str] = {}
    oid = 0

    def add(kind, src, dst, size, group, why, mtime=0.0):
        nonlocal ops_left, bytes_left, oid
        if ops_left <= 0 or bytes_left <= 0:
            return False
        op = {"op_id": f"a{oid}", "kind": kind, "src": src, "dst": dst,
              "size": size, "group": group, "mtime": mtime}
        oid += 1
        ok, _ = policy.check_op(conn, {**op, "_approved": True}, pol, allow_auto=True)
        if not ok or not _user_area(conn, src):
            return False
        ops.append(op)
        ops_left -= 1
        bytes_left -= size
        rationale.setdefault(group, why)
        summary["classes"][group] = summary["classes"].get(group, 0) + 1
        return True

    # --- duplicates: full SHA-256 proof, live older keeper -------------------
    cls = classes.get("duplicates", {})
    if cls.get("enabled"):
        groups = conn.execute(
            """SELECT size FROM nodes WHERE kind='file' AND size>0
               GROUP BY size HAVING COUNT(*)>1 LIMIT ?""", (hash_budget,)).fetchall()
        for g in groups:
            rows = conn.execute(
                "SELECT path,mtime,size,attrs FROM nodes WHERE kind='file' AND size=?",
                (g["size"],)).fetchall()
            cands = [r for r in rows
                     if not winfiles.is_placeholder(int(r["attrs"] or 0))
                     and _in_scope(r["path"], cls.get("scope", []))
                     and _user_area(conn, r["path"])
                     and not _in_project(r["path"])
                     and os.path.isfile(r["path"])
                     and _age_ok(r["mtime"], cls.get("min_age_days", 0), now)
                     and r["size"] <= cls.get("max_size_gb", 50) * (1 << 30)]
            if len(cands) < 2:
                continue
            by_partial: dict[str, list] = {}
            for r in cands:
                ph = _partial_hash(r["path"])
                if ph:
                    by_partial.setdefault(ph, []).append(r)
            for same in by_partial.values():
                if len(same) < 2:
                    continue
                by_full: dict[str, list] = {}
                for r in same:
                    fh = _full_hash(r["path"])
                    if fh:
                        by_full.setdefault(fh, []).append(r)
                for copies in by_full.values():
                    if len(copies) < 2:
                        continue
                    copies.sort(key=lambda r: r["mtime"])
                    keeper = copies[0]
                    if not os.path.isfile(keeper["path"]):
                        continue
                    for dup in copies[1:]:
                        add("trash", dup["path"], "", dup["size"], "duplicates",
                            f"точные дубликаты (SHA-256), оригинал сохранён: {keeper['path']}",
                            dup["mtime"])

    # --- empty dirs -----------------------------------------------------------
    cls = classes.get("empty_dirs", {})
    if cls.get("enabled"):
        rows = conn.execute(
            """SELECT n.path,n.mtime FROM nodes n WHERE n.kind='dir'
               AND NOT EXISTS(SELECT 1 FROM nodes c WHERE c.parent_norm=n.path_norm)
               LIMIT 5000""").fetchall()
        for r in rows:
            p = r["path"]
            if (os.path.isdir(p) and not os.listdir(p)
                    and _in_scope(p, cls.get("scope", [])) and _user_area(conn, p)):
                add("rmdir", p, "", 0, "empty_dirs", "пустые папки (проверка при исполнении)")

    # --- junk files (closed pattern list) -------------------------------------
    cls = classes.get("junk_files", {})
    if cls.get("enabled"):
        rows = conn.execute(
            "SELECT path,mtime,size,attrs FROM nodes WHERE kind='file' LIMIT 100000").fetchall()
        for r in rows:
            name = os.path.basename(r["path"]).casefold()
            if name == "desktop.ini":
                continue  # folder customization — invariant
            if not any(fnmatch.fnmatch(name, pat.casefold())
                       for pat in cls.get("patterns", [])):
                continue
            if (winfiles.is_placeholder(int(r["attrs"] or 0))
                    or not _age_ok(r["mtime"], cls.get("age_days", 30), now)
                    or not _in_scope(r["path"], cls.get("scope", []))
                    or not os.path.isfile(r["path"])):
                continue
            add("trash", r["path"], "", r["size"], "junk_files",
                "мусор из закрытого списка, старше порога возраста", r["mtime"])

    # --- old downloads (move only) ---------------------------------------------
    cls = classes.get("old_downloads", {})
    dl_root = cfg.get("downloads_root")
    if cls.get("enabled") and dl_root and os.path.isdir(dl_root):
        archive_root = cfg.get("archive_root") or dl_root
        rows = conn.execute(
            """SELECT n.path,n.mtime,n.size,n.ext,s.confidence,s.category
               FROM nodes n LEFT JOIN semantics s ON s.node_id=n.id
               WHERE n.kind='file' AND n.parent_norm=?""",
            (mapdb.norm(dl_root),)).fetchall()
        for r in rows:
            ext = (r["ext"] or "").casefold()
            conf = r["confidence"] or 0
            if (ext in EXEC_EXTS or conf < cls.get("conf_threshold", 0.95)
                    or not _age_ok(r["mtime"], cls.get("age_days", 90), now)
                    or not os.path.isfile(r["path"])):
                continue
            year = time.localtime(r["mtime"]).tm_year
            cat = (r["category"] or "Разное").replace("/", os.sep).replace(":", "-")
            dst = os.path.join(archive_root, "Archive", str(year), cat,
                               os.path.basename(r["path"]))
            add("move", r["path"], dst, r["size"], "old_downloads",
                f"загрузки старше {cls.get('age_days', 90)} дней → архив (перемещение)",
                r["mtime"])

    # --- user temp (off by default) ---------------------------------------------
    cls = classes.get("user_temp", {})
    temp_root = cfg.get("temp_root") or os.environ.get("TEMP") or os.environ.get("TMP")
    if cls.get("enabled") and temp_root and os.path.isdir(temp_root):
        rows = conn.execute(
            "SELECT path,mtime,size,attrs FROM nodes WHERE kind='file' AND parent_norm=?",
            (mapdb.norm(temp_root),)).fetchall()
        for r in rows:
            if (_age_ok(r["mtime"], cls.get("age_days", 7), now)
                    and not winfiles.is_placeholder(int(r["attrs"] or 0))
                    and os.path.isfile(r["path"]) and not winfiles.is_locked(r["path"])):
                add("trash", r["path"], "", r["size"], "user_temp",
                    "temp старше порога, не занят процессом", r["mtime"])

    if not ops:
        return summary
    plan_hash = planner.hash_plan(ops, rationale)
    import uuid
    plan_id = ("auto-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
               + "-" + uuid.uuid4().hex[:6])
    mapdb.save_plan(conn, plan_id, plan_hash, pol.get("hash", ""), ops, rationale,
                    origin="auto", ttl=7 * 86400, status="approved")
    not_before = now + pol.get("delay_hours", 24) * 3600
    conn.execute("UPDATE plans SET not_before=?, approved_at=? WHERE id=?",
                 (not_before, now, plan_id))
    conn.commit()
    summary.update(ops=len(ops), bytes=sum(o.get("size", 0) for o in ops),
                   plan_id=plan_id, not_before=not_before)
    return summary
