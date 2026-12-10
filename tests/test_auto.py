import json
import os
import tempfile
import time
import unittest
import _loader
_loader.ensure()

from fs_butler.core import auto, mapdb, policy_config, scanner
from fs_butler.core.volumes import Volume


class AutoBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "vol")
        os.makedirs(self.root)
        self.data_dir = os.path.join(self.tmp.name, "data")
        os.makedirs(self.data_dir)
        self.conn = mapdb.connect(":memory:")
        self.pol = policy_config.apply_preset(self.data_dir, "balanced")
        self.vols = [Volume(id="V", letter="", root=self.root, role="data")]
        mapdb.upsert_volume(self.conn, self.vols[0].as_dict())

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

    def scan(self):
        scanner.scan(self.root, self.conn, self.vols)

    def generate(self, **kw):
        return auto.generate(self.conn, self.pol, self.data_dir, **kw)

    def test_duplicates_full_hash_keeper_oldest(self):
        a = self.put("a.bin", b"same-content", age_days=10)
        b = self.put("b.bin", b"same-content", age_days=1)
        self.scan()
        s = self.generate()
        self.assertEqual(s["classes"].get("duplicates"), 1)
        ops = json.loads(self.conn.execute(
            "SELECT ops_json FROM plans WHERE id=?", (s["plan_id"],)).fetchone()["ops_json"])
        self.assertEqual(ops[0]["src"], b)  # newer copy trashed, older kept
        self.assertTrue(os.path.exists(a))

    def test_same_size_different_content_not_deduped(self):
        self.put("a.bin", b"AAAA")
        self.put("b.bin", b"BBBB")
        self.scan()
        s = self.generate()
        self.assertIsNone(s["plan_id"])

    def test_project_tree_excluded(self):
        os.makedirs(os.path.join(self.root, "proj", ".git"))
        self.put("proj/a.bin", b"same")
        self.put("proj/b.bin", b"same")
        self.scan()
        s = self.generate()
        self.assertIsNone(s["plan_id"])

    def test_empty_dirs(self):
        os.makedirs(os.path.join(self.root, "empty"))
        self.scan()
        s = self.generate()
        self.assertEqual(s["classes"].get("empty_dirs"), 1)

    def test_junk_and_desktop_ini_invariant(self):
        self.put("thumbs.db", b"cache", age_days=40)
        self.put("desktop.ini", b"[.ShellClassInfo]", age_days=400)
        self.put("fresh.tmp", b"x", age_days=1)
        self.scan()
        s = self.generate()
        self.assertEqual(s["classes"].get("junk_files"), 1)  # only thumbs.db

    def test_old_downloads_move_only(self):
        dl = os.path.join(self.root, "Downloads")
        cfg = {"downloads_root": dl, "archive_root": self.root}
        with open(os.path.join(self.data_dir, "config.json"), "w") as f:
            json.dump(cfg, f)
        self.put("Downloads/old.pdf", b"%PDF-1.4", age_days=120)
        self.put("Downloads/setup.exe", b"MZ", age_days=120)
        self.put("Downloads/new.pdf", b"%PDF-1.4 newer different", age_days=1)
        self.scan()
        s = self.generate()
        self.assertEqual(s["classes"].get("old_downloads"), 1)
        ops = json.loads(self.conn.execute(
            "SELECT ops_json FROM plans WHERE id=?", (s["plan_id"],)).fetchone()["ops_json"])
        op = next(o for o in ops if o["group"] == "old_downloads")
        self.assertEqual(op["kind"], "move")
        self.assertIn("Archive", op["dst"])

    def test_caps_count_queued_plans(self):
        self.pol["max_ops_per_day"] = 1
        self.put("thumbs.db", b"c", age_days=40)
        self.put("emptydir/x", b"")  # not empty
        os.makedirs(os.path.join(self.root, "empty"), exist_ok=True)
        self.scan()
        s1 = self.generate()
        self.assertIsNotNone(s1["plan_id"])
        s2 = self.generate()  # cap exhausted by queued approved plan
        self.assertIsNone(s2["plan_id"])

    def test_delay_not_before(self):
        self.put("thumbs.db", b"c", age_days=40)
        self.scan()
        now = time.time()
        s = self.generate(now=now)
        row = self.conn.execute("SELECT not_before FROM plans WHERE id=?",
                                (s["plan_id"],)).fetchone()
        self.assertAlmostEqual(row["not_before"], now + 24 * 3600, delta=1)

    def test_kill_switch(self):
        self.pol["kill_switch"] = True
        self.put("thumbs.db", b"c", age_days=40)
        self.scan()
        self.assertIsNone(self.generate()["plan_id"])

    def test_plan_bound_to_policy_hash(self):
        self.put("thumbs.db", b"c", age_days=40)
        self.scan()
        s = self.generate()
        row = self.conn.execute("SELECT policy_hash, origin, status FROM plans WHERE id=?",
                                (s["plan_id"],)).fetchone()
        self.assertEqual(row["policy_hash"], self.pol["hash"])
        self.assertEqual(row["origin"], "auto")
        self.assertEqual(row["status"], "approved")


if __name__ == "__main__":
    unittest.main()
