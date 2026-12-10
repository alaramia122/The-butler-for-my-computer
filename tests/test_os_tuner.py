import json
import os
import sys
import tempfile
import time
import unittest
import _loader
_loader.ensure()

from fs_butler.core import mapdb, os_tuner
from fs_butler.admin_helper import install, protocol, service


class TestOsTuner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dd = self.tmp.name
        self.conn = mapdb.connect(":memory:")

    def tearDown(self):
        self.tmp.cleanup()

    def test_allowlist_only(self):
        self.assertIsNone(os_tuner.describe("registry.arbitrary"))
        with self.assertRaises(ValueError):
            os_tuner.apply(self.conn, "registry.arbitrary", "x", self.dd)

    def test_catalog_scopes(self):
        admin = os_tuner.list_items("admin")
        self.assertTrue(all(i["scope"] == "admin" for i in admin))
        self.assertIn("hibernation.off", [i["id"] for i in admin])

    def test_admin_script_real_content(self):
        a, b = os_tuner.render_admin_script("hibernation.off", "", self.dd)
        body = open(a, encoding="utf-8-sig").read()
        rb = open(b, encoding="utf-8-sig").read()
        self.assertIn("powercfg /h off", body)
        self.assertIn("powercfg /h on", rb)
        self.assertIn("ОТ АДМИНИСТРОРА", body)

    def test_pagefile_target_substituted(self):
        a, _ = os_tuner.render_admin_script("pagefile.move", "D:\\", self.dd)
        body = open(a, encoding="utf-8-sig").read()
        self.assertIn("D:\\pagefile.sys", body)

    def test_unsafe_target_rejected(self):
        with self.assertRaises(ValueError):
            os_tuner.render_admin_script("pagefile.move", 'D:\\x"; Remove-Item C:\\', self.dd)
        self.assertTrue(os_tuner.SAFE_TARGET.match("C:\\Users\\x\\Downloads"))
        self.assertFalse(os_tuner.SAFE_TARGET.match("C:\\x\nmore"))

    def test_non_windows_guards(self):
        if sys.platform == "win32":
            self.skipTest("posix guard test")
        self.assertIsNone(os_tuner.read_current("known_folder.Downloads"))
        with self.assertRaises(RuntimeError):
            os_tuner.apply(self.conn, "known_folder.Downloads", "D:\\Downloads", self.dd)

    def test_admin_apply_level0_raises_with_scripts(self):
        with self.assertRaises(os_tuner.AdminRequired) as cm:
            os_tuner.apply(self.conn, "hibernation.off", "", self.dd, admin_level=0)
        self.assertTrue(os.path.exists(cm.exception.script_path))
        self.assertTrue(os.path.exists(cm.exception.rollback_path))


class TestAdminProtocol(unittest.TestCase):
    def test_grant_validate_revoke(self):
        perms = {}
        now = time.time()
        protocol.grant(perms, "hibernation.off", now=now)
        ok, _ = protocol.validate_request(
            {"v": 1, "op": "hibernation.off"}, perms, 0, now=now)
        self.assertTrue(ok)
        protocol.revoke(perms, "hibernation.off")
        ok, reason = protocol.validate_request(
            {"v": 1, "op": "hibernation.off"}, perms, 0, now=now)
        self.assertFalse(ok)

    def test_fail_closed(self):
        perms = protocol.grant({}, "hibernation.off")
        for req in (None, {}, {"v": 2, "op": "hibernation.off"},
                    {"v": 1, "op": "format_c"}, {"v": 1, "op": "hibernation.off",
                                                 "rollback": "yes"}):
            ok, _ = protocol.validate_request(req, perms, 0)
            self.assertFalse(ok)

    def test_expiry_and_rate_limit(self):
        now = time.time()
        perms = protocol.grant({}, "hibernation.off", days=1, now=now)
        ok, _ = protocol.validate_request({"v": 1, "op": "hibernation.off"},
                                          perms, 0, now=now + 2 * 86400)
        self.assertFalse(ok)
        ok, _ = protocol.validate_request({"v": 1, "op": "hibernation.off"},
                                          perms, protocol.MAX_OPS_PER_DAY, now=now)
        self.assertFalse(ok)

    def test_grant_unknown_item(self):
        with self.assertRaises(ValueError):
            protocol.grant({}, "anything.goes")

    def test_service_handler_audits(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            perms_p = os.path.join(d, "perms.json")
            audit_p = os.path.join(d, "audit.jsonl")
            with open(perms_p, "w") as f:
                json.dump(protocol.grant({}, "hibernation.off"), f)
            # mock the executor: tests must NEVER run real admin commands
            with mock.patch.object(service, "execute_admin",
                                   return_value={"ok": True}) as ex:
                res = service.handle_request({"v": 1, "op": "hibernation.off"},
                                             perms_p, audit_p)
            self.assertTrue(res["ok"])
            ex.assert_called_once_with("hibernation.off", None, False)
            lines = open(audit_p).read().splitlines()
            self.assertEqual(len(lines), 1)
            res = service.handle_request({"v": 1, "op": "nope"}, perms_p, audit_p)
            self.assertFalse(res["ok"])
            self.assertEqual(len(open(audit_p).read().splitlines()), 2)

    def test_pagefile_target_injection_blocked(self):
        perms = protocol.grant({}, "pagefile.move")
        ok, reason = protocol.validate_request(
            {"v": 1, "op": "pagefile.move",
             "target": "D:\\x'; Remove-Item C:\\ -Recurse; '"}, perms, 0)
        self.assertFalse(ok)
        ok, _ = protocol.validate_request(
            {"v": 1, "op": "pagefile.move", "target": "D:\\"}, perms, 0)
        self.assertTrue(ok)

    def test_install_scripts(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = install.render_install("/plugin", "/python", d)
            body = open(a, encoding="utf-8-sig").read()
            self.assertIn("/plugin", body)
            self.assertIn("Register-ScheduledTask", body)
            self.assertIn("SYSTEM", body)
            self.assertTrue(os.path.exists(os.path.join(d, "admin_permissions.json")))
            self.assertIn("Unregister-ScheduledTask", open(b, encoding="utf-8-sig").read())


if __name__ == "__main__":
    unittest.main()
