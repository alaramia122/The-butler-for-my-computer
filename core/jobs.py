"""No-agent cron job bodies: watch / auto / execute / backup / retention.

0 tokens. Every gate (active hours, idle, kill switch, TTL, policy binding,
not_before delay) is enforced HERE, in code — never delegated to the LLM.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from . import mapdb, policy_config, quarantine, reports, sleepwatch

VOL_FIELDS = ("id", "letter", "root", "fs", "media", "role", "capacity",
              "free", "free_target_pct")


def _volumes(conn):
    from .volumes import Volume
    return [Volume(**{k: r[k] for k in VOL_FIELDS})
            for r in conn.execute("SELECT * FROM volumes")]


def _ensure_emergency_plan(conn, letter, free, capacity):
    """Critical space: a pending plan the user can approve with one word."""
    plan_id = f"emergency-{(letter or 'vol').rstrip(':')}"
    row = conn.execute("SELECT status FROM plans WHERE id=?", (plan_id,)).fetchone()
    if row and row["status"] in ("pending", "approved"):
        return
    q = conn.execute("SELECT COUNT(*) c, COALESCE(SUM(bytes),0) b FROM auto_log "
                     "WHERE restored=0 AND undo_until < ?", (time.time(),)).fetchone()
    if q["c"] == 0:
        return
    ops = [{"op_id": "e0", "kind": "purge_expired", "src": "", "dst": "",
            "size": q["b"], "group": "g1"}]
    rationale = {"g1": f"просроченная корзина: {q['c']} файлов — необратимо, "
                       f"retention истёк"}
    from . import planner
    mapdb.save_plan(conn, plan_id, planner.hash_plan(ops, rationale), "", ops,
                    rationale, origin="emergency", status="pending")


def run(sub: str, data_dir, conn) -> int:
    pol = policy_config.load(data_dir)
    hours = sleepwatch.load_active_hours(data_dir)
    now = time.time()
    now_hour = time.localtime().tm_hour

    if sub == "watch":
        sleepwatch.record_tick(data_dir, now)
        if not sleepwatch.in_active_window(hours, now_hour):
            return 0
        sleepwatch.maybe_update_hours(data_dir)
        alerts = []
        for v in conn.execute("SELECT * FROM volumes"):
            if not v["root"] or v["role"] == "exclude":
                continue
            try:
                free = shutil.disk_usage(v["root"]).free
            except OSError:
                continue
            conn.execute("UPDATE volumes SET free=? WHERE id=?", (free, v["id"]))
            pct = free / v["capacity"] * 100 if v["capacity"] else 100
            if pct < 10:
                _ensure_emergency_plan(conn, v["letter"], free, v["capacity"])
                alerts.append(reports.alert_space(v["letter"] or v["root"], free,
                                                  v["capacity"], critical=True))
            elif pct < v["free_target_pct"]:
                alerts.append(reports.alert_space(v["letter"] or v["root"], free,
                                                  v["capacity"]))
        conn.commit()
        for a in alerts:
            print(a)  # stdout delivered verbatim by no-agent cron
        return 0

    if sub == "auto":
        from . import approvals, auto
        approvals.expire_sweep(conn, now)
        approvals.invalidate_stale_auto(conn, pol.get("hash", ""))
        if pol.get("kill_switch") or not sleepwatch.in_active_window(hours, now_hour):
            return 0
        summary = auto.generate(conn, pol, data_dir, now=now)
        print(reports.auto_summary(summary))
        return 0

    if sub == "execute":
        from . import approvals
        approvals.expire_sweep(conn, now)
        approvals.invalidate_stale_auto(conn, pol.get("hash", ""))
        if pol.get("kill_switch") or not sleepwatch.in_active_window(hours, now_hour):
            return 0
        if not sleepwatch.is_idle():
            return 0  # heavy I/O waits for idle (§8.5)
        from .executor import Executor
        ex = Executor(conn, _volumes(conn), data_dir, pol)
        rows = conn.execute(
            "SELECT * FROM plans WHERE status IN ('approved','executing') "
            "AND COALESCE(not_before,0) <= ? ORDER BY created_at", (now,)).fetchall()
        for r in rows:
            plan_id, origin = r["id"], r["origin"]
            if origin == "cloud":
                from ..cloud import ops as cloud_ops
                try:
                    rep = cloud_ops.execute_plan(conn, plan_id, data_dir)
                except ValueError as e:
                    rep = {"ok": False, "message": str(e)}
                print(f"☁️ План {plan_id}: {rep}")
                continue
            if origin == "emergency":
                rep = quarantine.purge_expired(conn, now)
                conn.execute("UPDATE plans SET status='done' WHERE id=?", (plan_id,))
                conn.commit()
                print(f"🚨 Emergency {plan_id}: очищено просроченных {rep['purged']}")
                continue
            ops = json.loads(r["ops_json"])
            ex.resume(plan_id)
            rep = ex.execute(plan_id, ops, approved=True)
            status = ("done" if not rep["paused_space"] and rep["failed"] == 0
                      else "executing")
            conn.execute("UPDATE plans SET status=? WHERE id=?", (status, plan_id))
            conn.commit()
            print(f"🧹 План {plan_id}: {rep['done']} выполнено, {rep['skipped']} пропущено, "
                  f"{rep['failed']} ошибок"
                  + (", ПАУЗА: нехватка места" if rep["paused_space"] else ""))
        return 0

    if sub == "backup":
        # Brain backup to the data volume (§13.4), 7 generations.
        target_root = None
        for v in conn.execute("SELECT * FROM volumes WHERE role='data'"):
            target_root = v["root"]
            break
        target = (Path(target_root) / "Hermes" / "Backup" if target_root
                  else Path(data_dir) / "backup")
        target.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = target / stamp
        dest.mkdir(exist_ok=True)
        for f in ("map.db", "policy.json", "config.json", "onboarding.json",
                  "active_hours.json", "admin_permissions.json"):
            src = Path(data_dir) / f
            if not src.exists():
                continue
            if f == "map.db":
                # consistent snapshot of the live WAL database (Windows-safe)
                import sqlite3
                bconn = sqlite3.connect(str(dest / f))
                try:
                    conn.backup(bconn)
                finally:
                    bconn.close()
            else:
                shutil.copy2(src, dest / f)
        gens = sorted([p for p in target.iterdir() if p.is_dir()])
        for old in gens[:-7]:
            shutil.rmtree(old, ignore_errors=True)
        print(f"💾 Бэкап мозга: {dest}")
        return 0

    if sub == "retention":
        rep = quarantine.purge_expired(conn, now)
        if rep["purged"]:
            print(f"🗑 Корзина: очищено просроченных {rep['purged']}")
        return 0

    print(f"unknown job {sub}")
    return 1
