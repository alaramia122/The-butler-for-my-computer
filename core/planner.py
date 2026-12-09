"""Plan validation — selectors expand deterministically; every op is checked.

Phase 0: dir/age/category selectors, hash binding, drift check.
Architect (Max) generation arrives in phase 2 via llm_bridge.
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


def expand_selector(conn, sel: dict) -> list[dict]:
    """{dir, age_days?, cat_prefix?, kind?} -> concrete move/trash ops."""
    pn = mapdb.norm(sel["dir"])
    q = """SELECT n.path,n.size,n.mtime,s.category FROM nodes n
           LEFT JOIN semantics s ON s.node_id=n.id WHERE n.parent_norm=?"""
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
        ops.append({"kind": sel.get("op", "move"), "src": r["path"],
                    "dst": sel.get("dst", ""), "size": r["size"],
                    "group": sel.get("group", "g1")})
    return ops


def validate_plan(conn, ops: list, policy_cfg: dict) -> tuple[list, list]:
    """Return (valid_ops, rejected[{op, reason}]). Never passes silently."""
    valid, rejected = [], []
    for op in ops:
        ok, reason = policy.check_op(conn, op, policy_cfg)
        if ok:
            valid.append(op)
        else:
            rejected.append({"op": op, "reason": reason})
    return valid, rejected


def drift_check(conn, ops: list) -> list[dict]:
    """Ops whose source changed/vanished since planning are dropped."""
    drifted = []
    for op in ops:
        src = op.get("src")
        if not src:
            continue
        node = mapdb.get_node(conn, src)
        if node is None or not os.path.exists(src):
            drifted.append(op)
            continue
        if op.get("mtime") and abs(node["mtime"] - op["mtime"]) > 1e-6:
            drifted.append(op)
    return drifted
