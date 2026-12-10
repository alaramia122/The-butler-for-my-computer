"""Approval protocol — hash-bound, TTL, drift-check, partial groups, cloud word.

An approval is valid ONLY for the exact plan version the user saw. Any edit
produces a new hash and re-enters 'pending'. Cloud plans need the explicit
'approve cloud' word. AUTO plans are approved at generation by the standing
policy (policy_hash bound) and execute after delay_hours.
"""

from __future__ import annotations

import json
import time

from . import mapdb, planner

TERMINAL = {"done", "rejected", "expired", "stale"}


def _get(conn, plan_id):
    row = conn.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
    return dict(row) if row else None


def _groups_of(ops):
    return sorted({op.get("group", "g?") for op in ops})


def approve(conn, plan_id: str, policy_hash: str, groups=None,
            cloud_word: bool = False, now=None) -> dict:
    """Approve a pending plan (fully or by groups). Returns result dict.

    {ok, revised?, child_id?, drifted?, message}
    """
    now = now or time.time()
    plan = _get(conn, plan_id)
    if plan is None:
        return {"ok": False, "message": f"план {plan_id} не найден"}
    if plan["status"] in TERMINAL:
        return {"ok": False, "message": f"план уже {plan['status']}"}
    if plan["status"] != "pending":
        return {"ok": False, "message": f"план в статусе {plan['status']}"}
    if now > plan["created_at"] + plan["ttl"]:
        conn.execute("UPDATE plans SET status='expired' WHERE id=?", (plan_id,))
        conn.commit()
        return {"ok": False, "message": "TTL истёк — план просрочен, запросите новый"}
    if plan["origin"] == "cloud" and not cloud_word:
        return {"ok": False,
                "message": "облачный план: нужно явное «approve cloud <id>» "
                           "(затронет облако и все устройства)"}

    ops = json.loads(plan["ops_json"])
    drifted = planner.drift_check(conn, ops)
    if drifted:
        kept = [op for op in ops if op not in drifted]
        if not kept:
            conn.execute("UPDATE plans SET status='stale' WHERE id=?", (plan_id,))
            conn.commit()
            return {"ok": False, "revised": True,
                    "message": "все файлы плана изменились/исчезли — план снят, "
                               "нужен новый запрос"}
        new_hash = planner.hash_plan(kept, json.loads(plan["rationale_json"] or "{}"))
        conn.execute(
            "UPDATE plans SET ops_json=?, hash=? WHERE id=?",
            (json.dumps(kept, ensure_ascii=False), new_hash, plan_id))
        conn.commit()
        return {"ok": False, "revised": True, "drifted": len(drifted),
                "message": f"{len(drifted)} операций снято (файлы изменились). "
                           f"План пересобран, новый hash {new_hash} — подтвердите заново"}

    rationale = json.loads(plan["rationale_json"] or "{}")
    all_groups = _groups_of(ops)
    if groups:
        unknown = set(groups) - set(all_groups)
        if unknown:
            return {"ok": False, "message": f"нет групп: {sorted(unknown)}"}
        child_ops = [op for op in ops if op.get("group") in groups]
        rest_ops = [op for op in ops if op.get("group") not in groups]
        child_id = f"{plan_id}:{'+'.join(sorted(groups))}"
        child_hash = planner.hash_plan(child_ops, rationale)
        mapdb.save_plan(conn, child_id, child_hash, policy_hash, child_ops,
                        rationale, origin=plan["origin"], ttl=plan["ttl"],
                        status="approved")
        conn.execute("UPDATE plans SET approved_at=? WHERE id=?", (now, child_id))
        if rest_ops:
            rest_hash = planner.hash_plan(rest_ops, rationale)
            conn.execute(
                "UPDATE plans SET ops_json=?, hash=? WHERE id=?",
                (json.dumps(rest_ops, ensure_ascii=False), rest_hash, plan_id))
        else:
            conn.execute("UPDATE plans SET status='done' WHERE id=?", (plan_id,))
        conn.commit()
        return {"ok": True, "child_id": child_id,
                "message": f"утверждены группы {sorted(groups)} → {child_id}"}

    conn.execute("UPDATE plans SET status='approved', approved_at=?, policy_hash=? "
                 "WHERE id=?", (now, policy_hash, plan_id))
    conn.commit()
    return {"ok": True, "message": f"план {plan_id} утверждён (hash {plan['hash']})"}


def veto(conn, plan_id: str, reason: str = "") -> dict:
    plan = _get(conn, plan_id)
    if plan is None:
        return {"ok": False, "message": "план не найден"}
    rationale = {**json.loads(plan["rationale_json"] or "{}"), "_veto_reason": reason}
    conn.execute("UPDATE plans SET status='rejected', rationale_json=? WHERE id=?",
                 (json.dumps(rationale, ensure_ascii=False), plan_id))
    conn.commit()
    return {"ok": True, "message": f"план {plan_id} отклонён"}


def expire_sweep(conn, now=None) -> int:
    now = now or time.time()
    cur = conn.execute(
        "UPDATE plans SET status='expired' WHERE status='pending' AND created_at+ttl < ?",
        (now,))
    conn.commit()
    return cur.rowcount


def invalidate_stale_auto(conn, current_policy_hash: str) -> int:
    """AUTO plans are bound to the policy version that generated them."""
    cur = conn.execute(
        "UPDATE plans SET status='stale' WHERE origin='auto' AND status='approved' "
        "AND policy_hash != ?", (current_policy_hash,))
    conn.commit()
    return cur.rowcount
