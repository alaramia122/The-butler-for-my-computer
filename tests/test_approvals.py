import json
import os
import tempfile
import time
import unittest
import _loader
_loader.ensure()

from fs_butler.core import approvals, mapdb, planner, policy_config


class ApprovalsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = mapdb.connect(":memory:")
        self.data_dir = self.tmp.name
        self.pol = policy_config.apply_preset(self.data_dir, "balanced")

    def tearDown(self):
        self.tmp.cleanup()

    def make_file(self, name, content=b"x"):
        p = os.path.join(self.tmp.name, name)
        with open(p, "wb") as f:
            f.write(content)
        st = os.stat(p)
        mapdb.upsert_node(self.conn, p, "file", size=st.st_size, mtime=st.st_mtime)
        self.conn.commit()
        return p, st.st_mtime

    def make_plan(self, ops=None, origin="weekly", ttl=72 * 3600, status="pending"):
        if ops is None:
            p, mt = self.make_file("f.txt")
            ops = [{"op_id": "o1", "kind": "trash", "src": p, "dst": "",
                    "size": 1, "group": "g1", "mtime": mt}]
        rationale = {"g1": "тест"}
        h = planner.hash_plan(ops, rationale)
        mapdb.save_plan(self.conn, "p1", h, self.pol["hash"], ops, rationale,
                        origin=origin, ttl=ttl, status=status)
        return ops

    def test_approve_ok(self):
        self.make_plan()
        res = approvals.approve(self.conn, "p1", self.pol["hash"])
        self.assertTrue(res["ok"])
        row = self.conn.execute("SELECT status FROM plans WHERE id='p1'").fetchone()
        self.assertEqual(row["status"], "approved")

    def test_approve_missing(self):
        res = approvals.approve(self.conn, "nope", "h")
        self.assertFalse(res["ok"])

    def test_ttl_expired(self):
        self.make_plan(ttl=1)
        res = approvals.approve(self.conn, "p1", "h", now=time.time() + 10)
        self.assertFalse(res["ok"])
        row = self.conn.execute("SELECT status FROM plans WHERE id='p1'").fetchone()
        self.assertEqual(row["status"], "expired")

    def test_cloud_word_required(self):
        self.make_plan(origin="cloud")
        res = approvals.approve(self.conn, "p1", "h")
        self.assertFalse(res["ok"])
        res = approvals.approve(self.conn, "p1", "h", cloud_word=True)
        self.assertTrue(res["ok"])

    def test_drift_revise(self):
        ops = self.make_plan()
        p2, mt2 = self.make_file("g.txt")
        ops.append({"op_id": "o2", "kind": "trash", "src": p2, "dst": "",
                    "size": 1, "group": "g1", "mtime": mt2})
        h = planner.hash_plan(ops, {"g1": "тест"})
        self.conn.execute("UPDATE plans SET ops_json=?, hash=? WHERE id='p1'",
                          (json.dumps(ops), h))
        self.conn.commit()
        # change one file after planning
        with open(p2, "ab") as f:
            f.write(b"more")
        st = os.stat(p2)
        mapdb.upsert_node(self.conn, p2, "file", size=st.st_size, mtime=st.st_mtime)
        self.conn.commit()
        res = approvals.approve(self.conn, "p1", "h")
        self.assertFalse(res["ok"])
        self.assertTrue(res["revised"])
        kept = json.loads(self.conn.execute(
            "SELECT ops_json FROM plans WHERE id='p1'").fetchone()["ops_json"])
        self.assertEqual(len(kept), 1)

    def test_drift_all_stale(self):
        ops = self.make_plan()
        os.remove(ops[0]["src"])
        res = approvals.approve(self.conn, "p1", "h")
        self.assertFalse(res["ok"])
        row = self.conn.execute("SELECT status FROM plans WHERE id='p1'").fetchone()
        self.assertEqual(row["status"], "stale")

    def test_partial_groups_child(self):
        p1, m1 = self.make_file("a.txt")
        p2, m2 = self.make_file("b.txt")
        ops = [{"op_id": "o1", "kind": "trash", "src": p1, "dst": "", "size": 1,
                "group": "g1", "mtime": m1},
               {"op_id": "o2", "kind": "trash", "src": p2, "dst": "", "size": 1,
                "group": "g2", "mtime": m2}]
        self.make_plan(ops)
        res = approvals.approve(self.conn, "p1", "h", groups=["g1"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["child_id"], "p1:g1")
        child = self.conn.execute("SELECT status FROM plans WHERE id='p1:g1'").fetchone()
        self.assertEqual(child["status"], "approved")
        parent = self.conn.execute("SELECT status, ops_json FROM plans WHERE id='p1'").fetchone()
        self.assertEqual(parent["status"], "pending")
        self.assertEqual(len(json.loads(parent["ops_json"])), 1)

    def test_partial_unknown_group(self):
        self.make_plan()
        res = approvals.approve(self.conn, "p1", "h", groups=["g9"])
        self.assertFalse(res["ok"])

    def test_veto(self):
        self.make_plan()
        res = approvals.veto(self.conn, "p1", "не надо")
        self.assertTrue(res["ok"])
        row = self.conn.execute("SELECT status, rationale_json FROM plans WHERE id='p1'").fetchone()
        self.assertEqual(row["status"], "rejected")
        self.assertIn("не надо", row["rationale_json"])

    def test_expire_sweep(self):
        self.make_plan(ttl=1)
        n = approvals.expire_sweep(self.conn, now=time.time() + 10)
        self.assertEqual(n, 1)

    def test_invalidate_stale_auto(self):
        self.make_plan(origin="auto", status="approved")
        n = approvals.invalidate_stale_auto(self.conn, "different-hash")
        self.assertEqual(n, 1)
        n = approvals.invalidate_stale_auto(self.conn, self.pol["hash"])
        self.assertEqual(n, 0)

    def test_terminal_not_reapprovable(self):
        self.make_plan(status="done")
        res = approvals.approve(self.conn, "p1", "h")
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
