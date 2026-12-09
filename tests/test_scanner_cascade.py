import os
import tempfile
import time
import unittest
import _loader
_loader.ensure()

from fs_butler.core import mapdb, scanner, cascade


class TestScanner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.conn = mapdb.connect(":memory:")
        os.makedirs(os.path.join(self.root, "sub"))
        for name in ("a.jpg", "b.pdf", "unknown.xyz", "Thumbs.db"):
            with open(os.path.join(self.root, name), "wb") as f:
                f.write(b"x" * 100)
        with open(os.path.join(self.root, "sub", "c.mp4"), "wb") as f:
            f.write(b"y" * 50)
        os.symlink(os.path.join(self.root, "a.jpg"), os.path.join(self.root, "link.jpg"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_scan_and_classify(self):
        st = scanner.scan(self.root, self.conn)
        self.assertEqual(st["files"], 5)
        self.assertEqual(st["links"], 1)
        self.assertGreaterEqual(st["llm_queue"], 1)  # unknown.xyz
        node = mapdb.get_node(self.conn, os.path.join(self.root, "a.jpg"))
        sem = self.conn.execute("SELECT * FROM semantics WHERE node_id=?",
                                (node["id"],)).fetchone()
        self.assertEqual(sem["category"], "Медиа/Фото")

    def test_incremental_diff(self):
        scanner.scan(self.root, self.conn)
        st2 = scanner.scan(self.root, self.conn)
        self.assertEqual(st2["changed"], 0)
        p = os.path.join(self.root, "a.jpg")
        with open(p, "wb") as f:
            f.write(b"z" * 200)
        st3 = scanner.scan(self.root, self.conn)
        self.assertEqual(st3["changed"], 1)

    def test_symlink_not_followed(self):
        scanner.scan(self.root, self.conn)
        link = mapdb.get_node(self.conn, os.path.join(self.root, "link.jpg"))
        self.assertEqual(link["kind"], "link")


class TestCascade(unittest.TestCase):
    def test_rule_stage(self):
        r = cascade.classify({"path": "/x/a.JPG", "ext": ".jpg", "size": 10})
        self.assertEqual(r["stage"], 1)
        self.assertGreaterEqual(r["conf"], 0.9)
        self.assertFalse(cascade.needs_llm(r))

    def test_unknown_needs_llm(self):
        r = cascade.classify({"path": "/x/a.xyz", "ext": ".xyz", "size": 10})
        self.assertTrue(cascade.needs_llm(r))

    def test_peek_magic(self):
        with tempfile.NamedTemporaryFile(suffix=".xyz", delete=False) as f:
            f.write(b"%PDF-1.4 fake")
            p = f.name
        try:
            r = cascade.classify({"path": p, "ext": ".xyz", "size": 13}, peek=True)
            self.assertEqual(r["stage"], 2)
            self.assertEqual(r["category"], "Документы/PDF")
        finally:
            os.unlink(p)

    def test_promotion(self):
        conn = mapdb.connect(":memory:")
        self.assertTrue(cascade.promote_rule(conn, ".weird", "ext", "Код/Данные", 0.95))
        r = cascade.classify({"path": "/x/a.weird", "ext": ".weird", "size": 1},
                             mapdb.load_rules(conn))
        self.assertEqual(r["category"], "Код/Данные")
        self.assertFalse(cascade.promote_rule(conn, ".low", "ext", "X", 0.5))


if __name__ == "__main__":
    unittest.main()
