"""Semantic map storage — SQLite (WAL). Millions of nodes are fine.

The map is DATA, never LLM context: tools return compact digests/slices.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS volumes(
  id TEXT PRIMARY KEY, letter TEXT, root TEXT, fs TEXT, media TEXT,
  role TEXT DEFAULT 'exclude', capacity INTEGER, free INTEGER,
  free_target_pct REAL DEFAULT 15, last_scan_at REAL, scan_cursor TEXT);
CREATE TABLE IF NOT EXISTS nodes(
  id INTEGER PRIMARY KEY, path_norm TEXT UNIQUE, path TEXT, volume_id TEXT,
  parent_norm TEXT, kind TEXT, size INTEGER, mtime REAL, content_hash TEXT,
  ext TEXT, attrs TEXT, symlink_target TEXT, first_seen REAL, last_seen REAL);
CREATE INDEX IF NOT EXISTS ix_nodes_parent ON nodes(parent_norm);
CREATE INDEX IF NOT EXISTS ix_nodes_hash ON nodes(content_hash);
CREATE TABLE IF NOT EXISTS semantics(
  node_id INTEGER PRIMARY KEY, category TEXT, role TEXT, owner_app TEXT,
  project TEXT, confidence REAL, source TEXT, llm_model TEXT, updated_at REAL);
CREATE TABLE IF NOT EXISTS zones(
  node_id INTEGER PRIMARY KEY, zone TEXT, reason TEXT, set_by TEXT, expires_at REAL);
CREATE TABLE IF NOT EXISTS categories(
  id INTEGER PRIMARY KEY, parent_id INTEGER, name TEXT UNIQUE, description TEXT,
  created_by TEXT, version INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS rules(
  id INTEGER PRIMARY KEY, pattern TEXT, match_type TEXT, category TEXT,
  zone_hint TEXT, confidence REAL, origin TEXT, hits INTEGER DEFAULT 0,
  last_hit REAL, UNIQUE(pattern, match_type));
CREATE TABLE IF NOT EXISTS plans(
  id TEXT PRIMARY KEY, hash TEXT, policy_hash TEXT, status TEXT,
  created_at REAL, ttl REAL, rationale_json TEXT, ops_json TEXT, origin TEXT);
CREATE TABLE IF NOT EXISTS journal(
  plan_id TEXT, op_id TEXT, state TEXT, kind TEXT, src TEXT, dst TEXT,
  bytes INTEGER, hash TEXT, ts REAL, PRIMARY KEY(plan_id, op_id));
CREATE TABLE IF NOT EXISTS overrides(
  id INTEGER PRIMARY KEY, path_pattern TEXT, directive TEXT, note TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS auto_log(
  id INTEGER PRIMARY KEY, ts REAL, class TEXT, action TEXT, src TEXT, dst TEXT,
  bytes INTEGER, undo_until REAL, policy_hash TEXT, restored INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings(
  item_id TEXT PRIMARY KEY, scope TEXT, before_json TEXT, after_json TEXT,
  applied_at REAL, rollback_json TEXT);
"""


def connect(path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn):
    """Additive migrations — safe on existing databases."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(plans)")}
    for col, ddl in (("not_before", "ALTER TABLE plans ADD COLUMN not_before REAL DEFAULT 0"),
                     ("approved_at", "ALTER TABLE plans ADD COLUMN approved_at REAL")):
        if col not in cols:
            conn.execute(ddl)
    conn.execute("""CREATE TABLE IF NOT EXISTS llm_usage(
        ts REAL, role TEXT, tokens_in INTEGER, tokens_out INTEGER, calls INTEGER)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS cloud_items(
        service TEXT, remote_id TEXT, path TEXT, size INTEGER, mtime REAL,
        hash TEXT, is_dir INTEGER, semantic TEXT, conf REAL,
        status TEXT DEFAULT 'active', updated_at REAL,
        PRIMARY KEY(service, remote_id))""")
    conn.commit()


def record_usage(conn, role, tokens_in=0, tokens_out=0, calls=1):
    conn.execute("INSERT INTO llm_usage VALUES(?,?,?,?,?)",
                 (time.time(), role, tokens_in, tokens_out, calls))
    conn.commit()


def usage_today(conn):
    row = conn.execute(
        "SELECT COALESCE(SUM(tokens_in),0) i, COALESCE(SUM(tokens_out),0) o, "
        "COALESCE(SUM(calls),0) c FROM llm_usage WHERE ts>?",
        (time.time() - 86400,)).fetchone()
    return {"tokens_in": row["i"], "tokens_out": row["o"], "calls": row["c"]}


def norm(path: str) -> str:
    """Windows-aware normalization: case-insensitive key, absolute."""
    import os
    return os.path.abspath(str(path)).casefold()


def upsert_volume(conn, vol: dict):
    conn.execute(
        """INSERT INTO volumes(id,letter,root,fs,media,role,capacity,free,free_target_pct)
           VALUES(:id,:letter,:root,:fs,:media,:role,:capacity,:free,:free_target_pct)
           ON CONFLICT(id) DO UPDATE SET letter=:letter,root=:root,fs=:fs,media=:media,
             capacity=:capacity,free=:free""",
        vol)
    conn.commit()


def upsert_node(conn, path, kind, size=0, mtime=0.0, volume_id=None,
                ext="", attrs="", symlink_target=None, content_hash=None):
    pn = norm(path)
    parent = norm(str(Path(path).parent))
    now = time.time()
    cur = conn.execute("SELECT id,size,mtime FROM nodes WHERE path_norm=?", (pn,))
    row = cur.fetchone()
    changed = row is not None and (row["size"] != size or abs(row["mtime"] - mtime) > 1e-6)
    if row is None:
        conn.execute(
            """INSERT INTO nodes(path_norm,path,volume_id,parent_norm,kind,size,mtime,
               content_hash,ext,attrs,symlink_target,first_seen,last_seen)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (pn, str(path), volume_id, parent, kind, size, mtime, content_hash,
             ext, attrs, symlink_target, now, now))
        nid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    else:
        nid = row["id"]
        conn.execute(
            """UPDATE nodes SET size=?,mtime=?,kind=?,ext=?,attrs=?,last_seen=?,
               content_hash=COALESCE(?,content_hash) WHERE id=?""",
            (size, mtime, kind, ext, attrs, now, content_hash, nid))
    return nid, changed


def set_zone(conn, node_id, zone, reason="", set_by="rule"):
    conn.execute(
        """INSERT INTO zones(node_id,zone,reason,set_by) VALUES(?,?,?,?)
           ON CONFLICT(node_id) DO UPDATE SET zone=?,reason=?,set_by=?""",
        (node_id, zone, reason, set_by, zone, reason, set_by))


def set_semantics(conn, node_id, category, role="", confidence=0.0,
                  source="rule", owner_app=None, project=None, llm_model=None):
    conn.execute(
        """INSERT INTO semantics(node_id,category,role,owner_app,project,confidence,
           source,llm_model,updated_at) VALUES(?,?,?,?,?,?,?,?,?)
           ON CONFLICT(node_id) DO UPDATE SET category=?,role=?,owner_app=?,project=?,
             confidence=?,source=?,llm_model=?,updated_at=?""",
        (node_id, category, role, owner_app, project, confidence, source, llm_model,
         time.time(), category, role, owner_app, project, confidence, source,
         llm_model, time.time()))


def get_node(conn, path):
    return conn.execute("SELECT * FROM nodes WHERE path_norm=?", (norm(path),)).fetchone()


def add_rule(conn, pattern, match_type, category, zone_hint=None,
             confidence=0.9, origin="builtin"):
    conn.execute(
        """INSERT INTO rules(pattern,match_type,category,zone_hint,confidence,origin)
           VALUES(?,?,?,?,?,?) ON CONFLICT(pattern,match_type) DO NOTHING""",
        (pattern, match_type, category, zone_hint, confidence, origin))
    conn.commit()


def load_rules(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM rules ORDER BY id")]


def digest(conn, path, limit=20):
    """Compact folder summary for the LLM — never the full subtree."""
    pn = norm(path)
    children = conn.execute(
        """SELECT n.path,n.kind,n.size,s.category,s.role,z.zone
           FROM nodes n LEFT JOIN semantics s ON s.node_id=n.id
           LEFT JOIN zones z ON z.node_id=n.id
           WHERE n.parent_norm=? ORDER BY n.size DESC LIMIT ?""", (pn, limit)).fetchall()
    agg = conn.execute(
        """SELECT COUNT(*) c, COALESCE(SUM(size),0) b FROM nodes WHERE parent_norm=?""",
        (pn,)).fetchone()
    return {"path": str(path), "total_children": agg["c"], "total_bytes": agg["b"],
            "top": [dict(r) for r in children]}


def search(conn, query, limit=20):
    # SQLite LIKE/LOWER are ASCII-only; use a Python casefold for Unicode.
    conn.create_function("CASEFOLD", 1, lambda s: (s or "").casefold())
    q = f"%{query.casefold()}%"
    rows = conn.execute(
        """SELECT n.path,n.size,s.category,s.role,z.zone FROM nodes n
           LEFT JOIN semantics s ON s.node_id=n.id LEFT JOIN zones z ON z.node_id=n.id
           WHERE n.path_norm LIKE ? OR CASEFOLD(s.role) LIKE ?
              OR CASEFOLD(s.category) LIKE ?
           ORDER BY n.last_seen DESC LIMIT ?""", (q, q, q, limit)).fetchall()
    return [dict(r) for r in rows]


def stats(conn):
    n = conn.execute("SELECT COUNT(*) c, COALESCE(SUM(size),0) b FROM nodes").fetchone()
    z = conn.execute("SELECT zone, COUNT(*) c FROM zones GROUP BY zone").fetchall()
    sem = conn.execute("SELECT COUNT(*) c FROM semantics").fetchone()["c"]
    return {"nodes": n["c"], "bytes": n["b"], "semantic_coverage": sem,
            "zones": {r["zone"]: r["c"] for r in z}}


def list_plans(conn, plan_id=None):
    if plan_id:
        rows = conn.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM plans ORDER BY created_at DESC LIMIT 20").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["ops"] = json.loads(d.pop("ops_json") or "[]")
        d["rationale"] = json.loads(d.pop("rationale_json") or "{}")
        out.append(d)
    return out


def save_plan(conn, plan_id, plan_hash, policy_hash, ops, rationale,
              origin="weekly", ttl=72 * 3600, status="pending"):
    conn.execute(
        """INSERT INTO plans(id,hash,policy_hash,status,created_at,ttl,
           rationale_json,ops_json,origin) VALUES(?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET hash=?,policy_hash=?,status=?,
             rationale_json=?,ops_json=?""",
        (plan_id, plan_hash, policy_hash, status, time.time(), ttl,
         json.dumps(rationale, ensure_ascii=False), json.dumps(ops, ensure_ascii=False),
         origin, plan_hash, policy_hash, status,
         json.dumps(rationale, ensure_ascii=False), json.dumps(ops, ensure_ascii=False)))
    conn.commit()
