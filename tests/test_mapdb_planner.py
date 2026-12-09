import os
import tempfile
import time
import unittest
import _loader
_loader.ensure()

from fs_butler.core import mapdb, planner, policy_config


class TestMapDB(unittest.TestCase):
    def setUp(self):
        self.conn = mapdb.connect(":memory:")

    def test_upsert_and_digest(self):
        nid, changed = mapdb.upsert_node(self.conn, "/root/a.jpg", "file", size=100)
        self.assertFalse(changed)  # creation is not a change
        mapdb.set_semantics(self.conn, nid, "Медиа/Фото", "фото отпуска", 0.95, "rule")
        mapdb.set_zone(self.conn, nid, "ASK", "user area")
        mapdb.upsert_node(self.conn, "/root/b.pdf", "file", size=200)
        d = mapdb.digest(self.conn, "/root")
        self.assertEqual(d["total_children"], 2)
        self.assertEqual(d["total_bytes"], 300)
        self.assertEqual(d["top"][0]["path"], "/root/b.pdf")  # biggest first

    def test_search_where_is_my_file(self):
        nid, _ = mapdb.upsert_node(self.conn, "/root/dogovor.docx", "file")
        mapdb.set_semantics(self.conn, nid, "Документы/Договоры",
                            "договор с Ромашкой 2024", 0.9, "llm")
        res = mapdb.search(self.conn, "ромашк")
        self.assertEqual(len(res), 1)
        self.assertIn("dogovor", res[0]["path"])

    def test_plan_roundtrip(self):
        ops = [{"op_id": "o1", "kind": "move", "src": "/a", "dst": "/b", "group": "g1"}]
        h = planner.hash_plan(ops, {"g1": "разгрузка Downloads"})
        mapdb.save_plan(self.conn, "p1", h, "polhash", ops, {"g1": "разгрузка Downloads"})
        plans = mapdb.list_plans(self.conn, "p1")
        self.assertEqual(plans[0]["hash"], h)
        self.assertEqual(plans[0]["ops"][0]["src"], "/a")


class TestPlanner(unittest.TestCase):
    def setUp(self):
        self.conn = mapdb.connect(":memory:")
        self.tmp = tempfile.TemporaryDirectory()
        self.pol = {"retention_days": 30, "kill_switch": False}

    def tearDown(self):
        self.tmp.cleanup()

    def test_expand_selector_age(self):
        old = os.path.join(self.tmp.name, "old.pdf")
        new = os.path.join(self.tmp.name, "new.pdf")
        for p in (old, new):
            with open(p, "w") as f:
                f.write("x")
        past = time.time() - 100 * 86400
        os.utime(old, (past, past))
        for p in (old, new):
            nid, _ = mapdb.upsert_node(self.conn, p, "file", size=1,
                                       mtime=os.path.getmtime(p))
            mapdb.set_semantics(self.conn, nid, "Документы/PDF", "", 0.9, "rule")
        ops = planner.expand_selector(self.conn, {
            "dir": self.tmp.name, "age_days": 90, "cat_prefix": "Документы",
            "dst": "/archive", "group": "g1"})
        self.assertEqual(len(ops), 1)
        self.assertEqual(ops[0]["src"], old)

    def test_validation_rejects_protected(self):
        ops = [{"kind": "trash", "src": r"C:\Windows\x.dll"},
               {"kind": "move", "src": "/tmp/ok/a", "dst": "/tmp/ok/b", "_approved": True}]
        valid, rejected = planner.validate_plan(self.conn, ops, self.pol)
        self.assertEqual(len(valid), 1)
        self.assertEqual(len(rejected), 1)
        self.assertIn("PROTECTED", rejected[0]["reason"])

    def test_drift_check(self):
        p = os.path.join(self.tmp.name, "gone.txt")
        with open(p, "w") as f:
            f.write("x")
        nid, _ = mapdb.upsert_node(self.conn, p, "file", size=1, mtime=os.path.getmtime(p))
        os.unlink(p)
        drifted = planner.drift_check(self.conn, [{"src": p}])
        self.assertEqual(len(drifted), 1)


if __name__ == "__main__":
    unittest.main()
