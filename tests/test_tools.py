import json
import os
import tempfile
import unittest
import _loader
_loader.ensure()

import fs_butler
from fs_butler import tools
from fs_butler.core import mapdb, os_tuner, policy_config, quarantine


class FakeCtx:
    def __init__(self, data_dir):
        self._dd = data_dir
        self.tools = {}
        self.hooks = []
        self.commands = {}
        self.skills = []
        self.cli = []
        self.llm = None

    def plugin_data_dir(self):
        return self._dd

    def register_tool(self, name, toolset, schema, handler):
        self.tools[name] = handler

    def register_hook(self, event, fn):
        self.hooks.append((event, fn))

    def register_command(self, name, fn, help=""):
        self.commands[name] = fn

    def register_skill(self, name, path=None, **kw):
        self.skills.append(name)

    def register_cli_command(self, name, help, setup, handler):
        self.cli.append(name)


class ToolsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dd = self.tmp.name
        self.conn = mapdb.connect(":memory:")
        self.ctx = FakeCtx(self.dd)
        self.h = tools.make_handlers(self.ctx, self.dd, self.conn)

    def tearDown(self):
        conn = getattr(self, "_reg_conn", None)
        if conn is not None:
            conn.close()
        self.tmp.cleanup()

    def call(self, name, **params):
        return json.loads(self.h[name](params))

    def test_policy_invariant_rejected(self):
        res = self.call("fs_policy", action="set", patch={"retention_days": 3})
        self.assertFalse(res["success"])

    def test_policy_preset(self):
        res = self.call("fs_policy", action="preset", preset="conservative")
        self.assertTrue(res["success"])
        self.assertEqual(res["policy"]["preset"], "conservative")

    def test_onboard_advances(self):
        res = self.call("fs_onboard", answer="")
        self.assertTrue(res["success"])
        self.assertEqual(res["step"], "language")

    def test_os_tuner_list_and_script(self):
        res = self.call("os_tuner", action="list", scope="admin")
        self.assertTrue(res["success"])
        res = self.call("os_tuner", action="script", item_id="hibernation.off")
        self.assertTrue(res["success"])
        self.assertTrue(os.path.exists(res["script"]))

    def test_os_tuner_allowlist(self):
        res = self.call("os_tuner", action="apply", item_id="anything.goes")
        self.assertFalse(res["success"])

    def test_os_tuner_grant_revoke(self):
        res = self.call("os_tuner", action="grant", item_id="hibernation.off", days=7)
        self.assertTrue(res["success"])
        self.assertIn("hibernation.off", res["permissions"])
        res = self.call("os_tuner", action="revoke", item_id="hibernation.off")
        self.assertNotIn("hibernation.off", res["permissions"])

    def test_cloud_status(self):
        res = self.call("fs_cloud", action="status")
        self.assertTrue(res["success"])
        self.assertEqual(res["connected"], [])

    def test_approve_emergency_alias_empty(self):
        res = self.call("fs_approve", plan_id="emergency")
        self.assertFalse(res["success"])

    def test_undo_entry(self):
        src = os.path.join(self.dd, "orig.txt")
        dst = os.path.join(self.dd, "q", "orig.txt")
        os.makedirs(os.path.dirname(dst))
        with open(dst, "w") as f:
            f.write("data")
        quarantine.record(self.conn, src, dst, 4, "p1")
        entry = self.conn.execute("SELECT id FROM auto_log").fetchone()["id"]
        res = self.call("fs_undo", entry_id=entry)
        self.assertTrue(res["success"])
        self.assertTrue(os.path.exists(src))

    def test_llm_tools_fail_without_ctx_llm(self):
        res = self.call("fs_classify_pending")
        self.assertFalse(res["success"])
        res = self.call("fs_plan_propose")
        self.assertFalse(res["success"])

    def test_register_full_surface(self):
        self._reg_conn = fs_butler.register(self.ctx)
        self.assertEqual(len(self.ctx.tools), 13)
        for name in ("fs_approve", "fs_plan_propose", "os_tuner", "fs_cloud",
                     "fs_onboard", "fs_undo"):
            self.assertIn(name, self.ctx.tools)
        self.assertIn("pre_tool_call", [e for e, _ in self.ctx.hooks])
        for cmd in ("butler", "policy", "auto", "setup", "doctor"):
            self.assertIn(cmd, self.ctx.commands)
        self.assertEqual(len(self.ctx.skills), 4)
        self.assertIn("fs-butler", self.ctx.cli)


if __name__ == "__main__":
    unittest.main()
