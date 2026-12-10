"""Plan machinery — digests for the architect, selector expansion, validation,
hash binding, drift check. Deterministic; the LLM only proposes group-level
selectors, code expands them into concrete operations.
"""

from __future__ import annotations

import hashlib
import json
import os
import time

from . import mapdb, policy


def hash_plan(ops: list, rationale: dict) -> str:
    return hashlib.sha256(json.dumps(
        {"ops": ops, "rationale": rationale}, sort_keys=True,
        ensure_ascii=False).encode()).hexdigest()[:12]


def build_digest(conn, data_dir) -> dict:
    """Compact folder/volume-level digest — never per-file lists."""
    vols = [dict(r) for r in conn.execute("SELECT * FROM volumes ORDER BY letter")]
    vinfo = []
    user_bytes_on_system = 0
    for v in vols:
        pct = (v["free"] / v["capacity"] * 100) if v["capacity"] else 100
        vinfo.append({"root": v["root"] or v["letter"], "role": v["role"],
                      "media": v["media"], "free_pct": round(pct, 1),
                      "target_pct": v["free_target_pct"]})
        if v["role"] == "system" and v["root"]:
            row = conn.execute(
                """SELECT COALESCE(SUM(n.size),0) b FROM nodes n
                   JOIN zones z ON z.node_id=n.id
                   WHERE n.volume_id=? AND z.zone='ASK'""", (v["id"],)).fetchone()
            user_bytes_on_system = row["b"]
    problems = []
    # top-level user folders by size (bounded)
    rows = conn.execute(
        """SELECT n.path, COUNT(c.id) cnt, COALESCE(SUM(c.size),0) bytes
           FROM nodes n JOIN nodes c ON c.parent_norm=n.path_norm
           JOIN zones z ON z.node_id=n.id
           WHERE n.kind='dir' AND z.zone='ASK'
           GROUP BY n.id ORDER BY bytes DESC LIMIT 15""").fetchall()
    for r in rows:
        problems.append({"path": r["path"], "files": r["cnt"], "bytes": r["bytes"]})
    dup = conn.execute(
        """SELECT COUNT(*) c FROM (SELECT size FROM nodes WHERE kind='file'
           AND size>0 GROUP BY size HAVING COUNT(*)>1)""").fetchone()["c"]
    junk = conn.execute(
        "SELECT COUNT(*) c FROM semantics WHERE category LIKE 'Мусор%'").fetchone()["c"]
    q = conn.execute(
        "SELECT COUNT(*) c, COALESCE(SUM(bytes),0) b FROM auto_log WHERE restored=0").fetchone()
    return {"volumes": vinfo, "user_bytes_on_system": user_bytes_on_system,
            "problems": problems, "duplicate_size_groups": dup, "junk_files": junk,
            "quarantine": {"files": q["c"], "bytes": q["b"]}}


def expand_selector(conn, sel: dict) -> list[dict]:
    """{dir, age_days?, cat_prefix?, op?, dst?, group?} -> concrete ops.

    Only moves/trash/mkdir/rmdir; selectors never enumerate PROTECTED areas
    (validation rejects them later anyway).
    """
    kind = sel.get("op", "move")
    if kind == "mkdir":
        return [{"kind": "mkdir", "src": "", "dst": sel.get("dst", ""),
                 "size": 0, "group": sel.get("group", "g1")}]
    if kind == "rmdir":
        pn = mapdb.norm(sel["dir"])
        rows = conn.execute(
            """SELECT n.path FROM nodes n WHERE n.kind='dir' AND n.parent_norm=?
               AND NOT EXISTS(SELECT 1 FROM nodes c WHERE c.parent_norm=n.path_norm)""",
            (pn,)).fetchall()
        return [{"kind": "rmdir", "src": r["path"], "dst": "", "size": 0,
                 "group": sel.get("group", "g1")} for r in rows]
    pn = mapdb.norm(sel["dir"])
    q = """SELECT n.path,n.size,n.mtime,s.category FROM nodes n
           LEFT JOIN semantics s ON s.node_id=n.id WHERE n.kind='file' AND n.parent_norm=?"""
    args = [pn]
    if sel.get("cat_prefix"):
        q += " AND s.category LIKE ?"
        args.append(sel["cat_prefix"] + "%")
    rows = conn.execute(q, args).fetchall()
    cutoff = time.time() - float(sel.get("age_days", 0)) * 86400
    ops = []
    for r in rows:
        if sel.get("age_days") and r["mtime"] > cutoff:
            continue
        dst = sel.get("dst", "")
        if kind == "move" and dst:
            dst = os.path.join(dst, os.path.basename(r["path"]))
        ops.append({"kind": kind, "src": r["path"], "dst": dst,
                    "size": r["size"], "mtime": r["mtime"],
                    "group": sel.get("group", "g1")})
    return ops


def validate_plan(conn, ops: list, policy_cfg: dict) -> tuple[list, list]:
    """(valid_ops, rejected[{op, reason}]). Approval is enforced at execute
    time via plan status; here we check zone/policy feasibility."""
    valid, rejected = [], []
    for op in ops:
        ok, reason = policy.check_op(conn, {**op, "_approved": True}, policy_cfg,
                                     allow_auto=True)
        if ok:
            valid.append(op)
        else:
            rejected.append({"op": op, "reason": reason})
    return valid, rejected


def drift_check(conn, ops: list) -> list[dict]:
    """Ops whose source changed/vanished since planning are dropped."""
    drifted = []
    for op in ops:
        kind = op.get("kind", "")
        if kind.startswith("cloud_") or kind == "purge_expired":
            continue  # remote/API ops have no local node to drift against
        src = op.get("src")
        if not src:
            continue
        node = mapdb.get_node(conn, src)
        if node is None or not os.path.exists(src):
            drifted.append(op)
            continue
        if op.get("mtime") and abs(node["mtime"] - op["mtime"]) > 1e-6:
            drifted.append(op)
        elif op.get("size") and node["size"] != op["size"]:
            drifted.append(op)  # size proof even where mtime granularity is coarse
    return drifted
