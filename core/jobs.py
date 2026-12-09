"""No-agent cron job bodies: watch / execute / backup / retention. 0 tokens."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from . import mapdb, policy_config, quarantine, reports, sleepwatch


def run(sub: str, data_dir, conn) -> int:
    pol = policy_config.load(data_dir)
    hours = sleepwatch.load_active_hours(data_dir)
    now_hour = time.localtime().tm_hour

    if sub == "watch":
        if not sleepwatch.in_active_window(hours, now_hour):
            return 0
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
                alerts.append(reports.alert_space(v["letter"] or v["root"], free,
                                                  v["capacity"], critical=True))
            elif pct < v["free_target_pct"]:
                alerts.append(reports.alert_space(v["letter"] or v["root"], free,
                                                  v["capacity"]))
        conn.commit()
        for a in alerts:
            print(a)  # stdout delivered verbatim by no-agent cron
        return 0

    if sub == "execute":
        if pol.get("kill_switch") or not sleepwatch.in_active_window(hours, now_hour):
            return 0
        if not sleepwatch.is_idle():
            return 0  # heavy I/O waits for idle (§8.5)
        from .executor import Executor
        from .volumes import Volume
        vols = [Volume(**{k: r[k] for k in
                  ("id", "letter", "root", "fs", "media", "role", "capacity",
                   "free", "free_target_pct")})
                for r in conn.execute("SELECT * FROM volumes")]
        ex = Executor(conn, vols, data_dir, pol)
        rows = conn.execute(
            "SELECT * FROM plans WHERE status='approved' ORDER BY created_at").fetchall()
        for r in rows:
            ops = json.loads(r["ops_json"])
            ex.resume(r["id"])
            rep = ex.execute(r["id"], ops, approved=True)
            status = "done" if not rep["paused_space"] and rep["failed"] == 0 else "executing"
            conn.execute("UPDATE plans SET status=? WHERE id=?", (status, r["id"]))
            conn.commit()
            print(f"🧹 План {r['id']}: {rep['done']} выполнено, {rep['skipped']} пропущено, "
                  f"{rep['failed']} ошибок" + (", ПАУЗА: нехватка места" if rep["paused_space"] else ""))
        return 0

    if sub == "backup":
        # Brain backup to the data volume (§13.4), 7 generations.
        target_root = None
        for v in conn.execute("SELECT * FROM volumes WHERE role='data'"):
            target_root = v["root"]
            break
        target = Path(target_root) / "Hermes" / "Backup" if target_root else Path(data_dir) / "backup"
        target.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = target / stamp
        dest.mkdir(exist_ok=True)
        for f in ("map.db", "policy.json", "onboarding.json", "active_hours.json"):
            src = Path(data_dir) / f
            if src.exists():
                shutil.copy2(src, dest / f)
        gens = sorted([p for p in target.iterdir() if p.is_dir()])
        for old in gens[:-7]:
            shutil.rmtree(old, ignore_errors=True)
        print(f"💾 Бэкап мозга: {dest}")
        return 0

    if sub == "retention":
        rep = quarantine.purge_expired(conn)
        if rep["purged"]:
            print(f"🗑 Корзина: очищено просроченных {rep['purged']}")
        return 0

    print(f"unknown job {sub}")
    return 1
