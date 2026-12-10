"""End-to-end: wizard -> scan -> AUTO -> delay gate -> execute -> report.

All on POSIX temp dirs; Windows-specific paths are covered by guarded tests
and the windows-latest CI runner.
"""

import json
import os
import tempfile
import time
import unittest
import _loader
_loader.ensure()

from fs_butler.core import (jobs, mapdb, onboarding, policy_config, quarantine,
                            reports, scanner, sleepwatch)
from fs_butler.core.volumes import Volume


class E2EBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "vol")
        os.makedirs(self.root)
        self.dd = os.path.join(self.tmp.name, "data")
        os.makedirs(self.dd)
        self.conn = mapdb.connect(":memory:")
        self.vols = [Volume(id="V", letter="", root=self.root, role="data",
                            capacity=1 << 40, free=1 << 39)]
        mapdb.upsert_volume(self.conn, self.vols[0].as_dict())
        # pass time gates deterministically
        sleepwatch.save_active_hours(self.dd, {"from": 0, "to": 24,
                                               "source": "user", "wake_timers": False})
        self.pol = policy_config.apply_preset(self.dd, "balanced")
        # Machine input state must not leak into tests: on Windows CI
        # GetLastInputInfo can report recent input, making is_idle() False
        # (correct product behavior — heavy I/O waits for idle).
        from unittest import mock
        patcher = mock.patch("fs_butler.core.sleepwatch.is_idle", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, content=b"data", age_days=0):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(content)
        if age_days:
            t = time.time() - age_days * 86400
            os.utime(p, (t, t))
        return p

    def test_wizard_scan_auto_execute_report(self):
        inv = lambda: list(self.vols)
        r = onboarding.advance(self.dd, self.conn, "", inventory_fn=inv)
        for answer in ("ru", "да", "пропустить", "да", "нет", "2", "да", "ок", "позже"):
            r = onboarding.advance(self.dd, self.conn, answer, inventory_fn=inv)
        self.assertTrue(r["done"])
        junk = self.put("thumbs.db", b"cache", age_days=40)
        scanner.scan(self.root, self.conn, self.vols)
        jobs.run("auto", self.dd, self.conn)
        plan = self.conn.execute(
            "SELECT * FROM plans WHERE origin='auto'").fetchone()
        self.assertIsNotNone(plan)
        self.assertEqual(plan["status"], "approved")
        # delay gate: nothing executes before not_before
        jobs.run("execute", self.dd, self.conn)
        self.assertTrue(os.path.exists(junk))
        self.assertEqual(self.conn.execute(
            "SELECT status FROM plans WHERE id=?", (plan["id"],)).fetchone()["status"],
            "approved")
        # release the delay
        self.conn.execute("UPDATE plans SET not_before=0 WHERE id=?", (plan["id"],))
        self.conn.commit()
        jobs.run("execute", self.dd, self.conn)
        self.assertFalse(os.path.exists(junk))
        self.assertEqual(self.conn.execute(
            "SELECT status FROM plans WHERE id=?", (plan["id"],)).fetchone()["status"],
            "done")
        log = self.conn.execute("SELECT * FROM auto_log").fetchone()
        self.assertTrue(os.path.exists(log["dst"]))
        # undo restores
        ok, msg = quarantine.restore(self.conn, log["id"])
        self.assertTrue(ok)
        self.assertTrue(os.path.exists(junk))
        text = reports.daily_report(self.conn, policy_config.load(self.dd))
        self.assertIn("Вечерний отчёт", text)

    def test_policy_change_invalidates_queued_auto(self):
        self.put("thumbs.db", b"c", age_days=40)
        scanner.scan(self.root, self.conn, self.vols)
        jobs.run("auto", self.dd, self.conn)
        policy_config.patch_policy(self.dd, {"delay_hours": 48})
        jobs.run("auto", self.dd, self.conn)
        rows = self.conn.execute(
            "SELECT status FROM plans WHERE origin='auto'").fetchall()
        self.assertTrue(any(r["status"] == "stale" for r in rows))

    def test_kill_switch_blocks_execute(self):
        self.put("thumbs.db", b"c", age_days=40)
        scanner.scan(self.root, self.conn, self.vols)
        jobs.run("auto", self.dd, self.conn)
        self.conn.execute("UPDATE plans SET not_before=0")
        self.conn.commit()
        policy_config.patch_policy(self.dd, {"kill_switch": True})
        jobs.run("execute", self.dd, self.conn)
        self.assertTrue(os.path.exists(os.path.join(self.root, "thumbs.db")))

    def test_emergency_plan_flow(self):
        # expired quarantine entry + near-full volume
        qfile = self.put("q/old.bin", b"expired")
        self.conn.execute(
            "INSERT INTO auto_log(ts,class,action,src,dst,bytes,undo_until,policy_hash) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (time.time() - 40 * 86400, "trash", "trash",
             os.path.join(self.root, "orig.bin"), qfile, 7,
             time.time() - 86400, ""))
        self.conn.execute("UPDATE volumes SET capacity=?", (1 << 60,))
        self.conn.commit()
        jobs.run("watch", self.dd, self.conn)
        plan = self.conn.execute(
            "SELECT * FROM plans WHERE origin='emergency'").fetchone()
        self.assertIsNotNone(plan)
        self.assertEqual(plan["status"], "pending")
        from fs_butler.core import approvals
        res = approvals.approve(self.conn, plan["id"], "")
        self.assertTrue(res["ok"])
        jobs.run("execute", self.dd, self.conn)
        self.assertFalse(os.path.exists(qfile))

    def test_backup_generations(self):
        import itertools
        from unittest import mock
        counter = itertools.count()
        with mock.patch.object(jobs.time, "strftime",
                               lambda fmt: f"gen{next(counter)}"):
            for _ in range(9):
                jobs.run("backup", self.dd, self.conn)
        backup_root = os.path.join(self.root, "Hermes", "Backup")
        gens = [p for p in os.listdir(backup_root)
                if os.path.isdir(os.path.join(backup_root, p))]
        self.assertEqual(len(gens), 7)

    def test_retention_purges_expired(self):
        qfile = self.put("q/old.bin", b"expired")
        self.conn.execute(
            "INSERT INTO auto_log(ts,class,action,src,dst,bytes,undo_until,policy_hash) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (time.time(), "trash", "trash", "orig", qfile, 7,
             time.time() - 1, ""))
        self.conn.commit()
        jobs.run("retention", self.dd, self.conn)
        self.assertFalse(os.path.exists(qfile))


if __name__ == "__main__":
    unittest.main()
