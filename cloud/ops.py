"""Cloud operations: inventory sync -> ASK plans -> API execution.

Plans carry origin='cloud'; approval requires the literal 'approve cloud <id>'.
Execution never touches local sync folders — API only (two-plane safety).
"""

from __future__ import annotations

import json
import time

from ..core import mapdb, planner
from ..core.cascade import classify


def get_adapter(service: str, data_dir, transport=None):
    from . import tokens
    tok = tokens.load(data_dir, service)
    if tok is None:
        raise ValueError(f"{service}: not connected (fs_cloud connect first)")
    if service == "onedrive":
        from .onedrive import OneDriveAdapter
        cls = OneDriveAdapter
    elif service == "gdrive":
        from .gdrive import GoogleDriveAdapter
        cls = GoogleDriveAdapter
    elif service == "yadisk":
        from .yadisk import YandexDiskAdapter
        cls = YandexDiskAdapter
    else:
        raise ValueError(f"unknown service {service}")
    return cls(tok, transport=transport)


def sync_inventory(conn, adapter) -> int:
    n = 0
    for it in adapter.inventory():
        semantic, conf = None, 0.0
        if not it["is_dir"] and not it["deleted"]:
            res = classify({"path": it["path"], "size": it["size"]})
            semantic, conf = res["category"], res["conf"]
        conn.execute(
            """INSERT INTO cloud_items(service,remote_id,path,size,mtime,hash,
               is_dir,semantic,conf,status,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(service,remote_id) DO UPDATE SET
               path=excluded.path, size=excluded.size, hash=excluded.hash,
               semantic=excluded.semantic, conf=excluded.conf,
               status=CASE WHEN excluded.status='deleted' THEN 'deleted'
                      ELSE cloud_items.status END,
               updated_at=excluded.updated_at""",
            (adapter.service, it["remote_id"], it["path"], it["size"],
             it.get("mtime", 0), it.get("hash"), int(it["is_dir"]),
             semantic, conf, "deleted" if it["deleted"] else "active", time.time()))
        n += 1
    conn.commit()
    return n


def build_plan(conn, service: str, candidates: list[dict], rationale: dict) -> dict | None:
    """candidates: [{remote_id, path, size, action: trash|download, dst?}].

    ASK-only: plan goes to pending; cloud approval word enforced at execute.
    """
    ops = []
    for i, c in enumerate(candidates):
        if c.get("action") not in ("trash", "download"):
            raise ValueError(f"unknown cloud action {c.get('action')}")
        ops.append({"op_id": f"c{i}", "kind": f"cloud_{c['action']}",
                    "service": service, "remote_id": c["remote_id"],
                    "src": c["path"], "dst": c.get("dst"),
                    "size": c.get("size", 0), "group": c.get("group", "g1")})
    if not ops:
        return None
    plan_hash = planner.hash_plan(ops, rationale)
    import uuid
    plan_id = "cloud-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    mapdb.save_plan(conn, plan_id, plan_hash, "", ops, rationale,
                    origin="cloud", status="pending")
    return mapdb.list_plans(conn, plan_id)[0]


def execute_plan(conn, plan_id: str, data_dir, transport=None) -> dict:
    plans = mapdb.list_plans(conn, plan_id)
    if not plans:
        return {"ok": False, "message": "no such plan"}
    plan = plans[0]
    if plan["status"] != "approved":
        return {"ok": False,
                "message": f"облачный план требует явного «approve cloud {plan_id}»"}
    adapter = get_adapter(plan["ops"][0]["service"], data_dir, transport=transport)
    done, errors = 0, []
    for op in plan["ops"]:
        try:
            if op["kind"] == "cloud_trash":
                adapter.trash_remote(op)
                conn.execute("UPDATE cloud_items SET status='trashed' "
                             "WHERE service=? AND remote_id=?",
                             (op["service"], op["remote_id"]))
                conn.execute(
                    "INSERT INTO auto_log(ts,class,action,src,dst,bytes,undo_until,"
                    "policy_hash) VALUES(?,?,?,?,?,?,?,?)",
                    (time.time(), "cloud", "trash",
                     f"cloud:{op['service']}:{op['src']}", None,
                     op.get("size", 0), time.time() + 93 * 86400, ""))
            elif op["kind"] == "cloud_download":
                adapter.download(op, op["dst"])
            else:
                raise ValueError(f"unknown cloud op {op['kind']}")
            done += 1
        except Exception as e:  # adapter errors are data, not crashes
            errors.append(f"{op['op_id']}: {e}")
    conn.commit()
    conn.execute("UPDATE plans SET status=?, rationale_json=? WHERE id=?",
                 ("done" if not errors else "partial",
                  json.dumps({**plan["rationale"],
                              "_result": {"done": done, "errors": errors}},
                             ensure_ascii=False), plan_id))
    conn.commit()
    return {"ok": not errors, "done": done, "errors": errors}
