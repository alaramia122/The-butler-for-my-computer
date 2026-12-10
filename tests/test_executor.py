import os
import tempfile
import unittest
import _loader
_loader.ensure()

from fs_butler.core import mapdb, policy_config, executor, quarantine
from fs_butler.core.volumes import Volume, volume_of


class ExecutorBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = self.tmp.name
        self.volA = os.path.join(base, "volA")
        self.volB = os.path.join(base, "volB")
        os.makedirs(self.volA)
        os.makedirs(self.volB)
        self.data_dir = os.path.join(base, "data")
        os.makedirs(self.data_dir)
        self.conn = mapdb.connect(":memory:")
        self.pol = policy_config.apply_preset(self.data_dir, "balanced")
        self.vols = [Volume(id="A", letter="", root=self.volA, role="data"),
                     Volume(id="B", letter="", root=self.volB, role="archive")]
        self.free = lambda p: 1 << 30
        self.ex = executor.Executor(self.conn, self.vols, self.data_dir, self.pol,
                                    free_space_fn=self.free)

    def tearDown(self):
        self.tmp.cleanup()

    def mkfile(self, root, name, content=b"hello world"):
        p = os.path.join(root, name)
        with open(p, "wb") as f:
            f.write(content)
        return p

    def test_same_volume_move_atomic(self):
        src = self.mkfile(self.volA, "a.txt")
        dst = os.path.join(self.volA, "sorted", "a.txt")
        rep = self.ex.execute("p1", [{"op_id": "o1", "kind": "move", "src": src, "dst": dst}])
        self.assertEqual(rep["done"], 1)
        self.assertFalse(os.path.exists(src))
        self.assertTrue(os.path.exists(dst))

    def test_cross_volume_copy_verify(self):
        src = self.mkfile(self.volA, "b.txt", b"payload" * 1000)
        dst = os.path.join(self.volB, "b.txt")
        rep = self.ex.execute("p2", [{"op_id": "o1", "kind": "move", "src": src, "dst": dst}])
        self.assertEqual(rep["done"], 1)
        self.assertFalse(os.path.exists(src))
        with open(dst, "rb") as f:
            self.assertEqual(f.read(), b"payload" * 1000)
        j = self.conn.execute("SELECT state,hash FROM journal WHERE plan_id='p2'").fetchone()
        self.assertEqual(j["state"], "committed")
        self.assertTrue(j["hash"])

    def test_space_pause_keeps_source(self):
        src = self.mkfile(self.volA, "c.txt", b"x" * 10000)
        dst = os.path.join(self.volB, "c.txt")
        ex = executor.Executor(self.conn, self.vols, self.data_dir, self.pol,
                               free_space_fn=lambda p: 100)  # not enough
        rep = ex.execute("p3", [{"op_id": "o1", "kind": "move", "src": src, "dst": dst}])
        self.assertTrue(rep["paused_space"])
        self.assertTrue(os.path.exists(src))       # source intact
        self.assertFalse(os.path.exists(dst))

    def test_hash_mismatch_aborts(self):
        src = self.mkfile(self.volA, "d.txt")
        dst = os.path.join(self.volB, "d.txt")
        rep = self.ex.execute("p4", [{"op_id": "o1", "kind": "move", "src": src,
                                      "dst": dst, "sha256": "deadbeef"}])
        self.assertEqual(rep["failed"], 1)
        self.assertTrue(os.path.exists(src))
        self.assertFalse(os.path.exists(dst + ".part"))

    def test_trash_and_restore(self):
        src = self.mkfile(self.volA, "junk.tmp")
        rep = self.ex.execute("p5", [{"op_id": "o1", "kind": "trash", "src": src}])
        self.assertEqual(rep["done"], 1)
        self.assertFalse(os.path.exists(src))
        row = self.conn.execute("SELECT * FROM auto_log").fetchone()
        self.assertTrue(os.path.exists(row["dst"]))
        ok, msg = quarantine.restore(self.conn, row["id"])
        self.assertTrue(ok, msg)
        self.assertTrue(os.path.exists(src))

    def test_resume_drops_unverified_part(self):
        src = self.mkfile(self.volA, "e.txt")
        dst = os.path.join(self.volB, "e.txt")
        with open(dst + ".part", "wb") as f:
            f.write(b"partial")
        self.conn.execute(
            "INSERT INTO journal(plan_id,op_id,state,kind,src,dst,bytes,hash,ts) "
            "VALUES('p6','o1','copying','move',?,?,0,'',0)", (src, dst))
        self.conn.commit()
        rep = self.ex.resume("p6")
        self.assertEqual(rep["requeued"], 1)
        self.assertFalse(os.path.exists(dst + ".part"))
        self.assertTrue(os.path.exists(src))

    def test_undo(self):
        src = self.mkfile(self.volA, "f.txt")
        dst = os.path.join(self.volA, "sorted", "f.txt")
        self.ex.execute("p7", [{"op_id": "o1", "kind": "move", "src": src, "dst": dst}])
        rep = self.ex.undo("p7")
        self.assertEqual(rep["reverted"], 1)
        self.assertTrue(os.path.exists(src))
        self.assertFalse(os.path.exists(dst))

    def test_dry_run_touches_nothing(self):
        src = self.mkfile(self.volA, "g.txt")
        dst = os.path.join(self.volB, "g.txt")
        ex = executor.Executor(self.conn, self.vols, self.data_dir, self.pol,
                               free_space_fn=self.free, dry_run=True)
        rep = ex.execute("p8", [{"op_id": "o1", "kind": "move", "src": src, "dst": dst}])
        self.assertEqual(rep["done"], 1)
        self.assertTrue(os.path.exists(src))
        self.assertFalse(os.path.exists(dst))

    def test_protected_never_executed(self):
        rep = self.ex.execute("p9", [{"op_id": "o1", "kind": "trash",
                                      "src": r"C:\Windows\System32\x.dll"}])
        self.assertEqual(rep["skipped"], 1)
        self.assertEqual(rep["done"], 0)


if __name__ == "__main__":
    unittest.main()


class TestOverwriteGuards(ExecutorBase):
    def test_move_refuses_occupied_destination(self):
        src = os.path.join(self.volA, "src.txt")
        dst = os.path.join(self.volB, "dst.txt")
        for p, c in ((src, b"new"), (dst, b"precious")):
            with open(p, "wb") as f:
                f.write(c)
        ops = [{"op_id": "m1", "kind": "move", "src": src, "dst": dst, "size": 3}]
        rep = self.ex.execute("pX", ops)
        self.assertEqual(rep["failed"], 1)
        self.assertTrue(os.path.exists(src))
        with open(dst, "rb") as f:
            self.assertEqual(f.read(), b"precious")

    def test_trash_same_basename_twice_keeps_both(self):
        d = os.path.join(self.volA, "sub")
        os.makedirs(d, exist_ok=True)
        a = os.path.join(self.volA, "same.txt")
        b = os.path.join(d, "same.txt")
        for p in (a, b):
            with open(p, "wb") as f:
                f.write(b"x")
        ops = [{"op_id": "t1", "kind": "trash", "src": a, "size": 1},
               {"op_id": "t2", "kind": "trash", "src": b, "size": 1}]
        rep = self.ex.execute("pT", ops)
        self.assertEqual(rep["done"], 2)
        rows = self.conn.execute("SELECT dst FROM auto_log").fetchall()
        self.assertEqual(len({r["dst"] for r in rows}), 2)
        for r in rows:
            self.assertTrue(os.path.exists(r["dst"]))
