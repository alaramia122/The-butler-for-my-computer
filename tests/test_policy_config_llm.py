import json
import os
import tempfile
import unittest
import _loader
_loader.ensure()

from fs_butler.core import mapdb, policy_config, llm_bridge


class TestPolicyConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dd = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_presets_and_hash(self):
        p1 = policy_config.apply_preset(self.dd, "balanced")
        p2 = policy_config.apply_preset(self.dd, "conservative")
        self.assertEqual(p2["version"], 2)
        self.assertNotEqual(p1["hash"], p2["hash"])
        self.assertFalse(p2["classes"]["old_downloads"]["enabled"])

    def test_invariant_retention(self):
        with self.assertRaises(ValueError):
            policy_config.patch_policy(self.dd, {"retention_days": 3})

    def test_invariant_no_hard_delete(self):
        with self.assertRaises(ValueError):
            policy_config.patch_policy(self.dd, {
                "classes": {"duplicates": {"action": "delete"}}})

    def test_patch_class_params(self):
        policy_config.ensure_policy(self.dd)
        p = policy_config.patch_policy(self.dd, {
            "classes": {"old_downloads": {"age_days": 60}}})
        self.assertEqual(p["classes"]["old_downloads"]["age_days"], 60)
        self.assertEqual(p["classes"]["old_downloads"]["action"], "move")


class TestLLMBridge(unittest.TestCase):
    def test_batch_classification_and_promotion(self):
        conn = mapdb.connect(":memory:")
        nid, _ = mapdb.upsert_node(conn, "/x/report.weird", "file", size=10, ext=".weird")
        mapdb.set_semantics(conn, nid, "Неопознано", "", 0.0, "none")
        nid2, _ = mapdb.upsert_node(conn, "/x/photo.jpg", "file", size=10, ext=".jpg")
        mapdb.set_semantics(conn, nid2, "Неопознано", "", 0.0, "none")

        calls = []

        def fake_complete(prompt=None, **kw):
            calls.append(prompt)
            return json.dumps([
                {"id": nid, "cat": "Документы/Отчёты", "role": "отчёт за 2024", "conf": 0.95},
                {"id": nid2, "cat": "Медиа/Фото", "role": "фото", "conf": 0.9}])

        st = llm_bridge.classify_pending(conn, fake_complete, budget=100)
        self.assertEqual(st["classified"], 2)
        self.assertEqual(st["calls"], 1)
        self.assertGreaterEqual(st["promoted"], 1)  # .weird compiled into a rule
        sem = conn.execute("SELECT category FROM semantics WHERE node_id=?", (nid,)).fetchone()
        self.assertEqual(sem["category"], "Документы/Отчёты")

    def test_parse_garbage_safe(self):
        self.assertEqual(llm_bridge.parse_classify_response("no json here"), [])
        self.assertEqual(llm_bridge.parse_classify_response("[broken"), [])


if __name__ == "__main__":
    unittest.main()
