import unittest
import _loader
_loader.ensure()

from fs_butler.core import policy, mapdb


class TestZones(unittest.TestCase):
    def test_windows_protected(self):
        for p in [r"C:\Windows\System32\drivers\etc\hosts",
                  r"C:\Program Files\App\app.exe",
                  r"C:\ProgramData\X\y", r"C:\pagefile.sys",
                  r"D:\proj\.git\config", r"C:\Users\X\.ssh\id_rsa"]:
            zone, _ = policy.classify_path(p)
            self.assertEqual(zone, policy.PROTECTED, p)

    def test_cloud_synced(self):
        for p in [r"C:\Users\X\OneDrive\docs\a.docx",
                  r"D:\Google Drive\archive.zip",
                  r"D:\YandexDisk\photo.jpg",
                  r"C:\Users\X\OneDrive - Company\shared\x.pdf"]:
            zone, _ = policy.classify_path(p)
            self.assertEqual(zone, policy.CLOUD_SYNCED, p)

    def test_app_managed(self):
        zone, _ = policy.classify_path(r"C:\Users\X\AppData\Local\Telegram\tdata\a")
        self.assertEqual(zone, policy.APP_MANAGED)

    def test_default_deny(self):
        zone, _ = policy.classify_path(r"D:\MyFiles\unknown.xyz")
        self.assertEqual(zone, policy.ASK)

    def test_user_override_wins(self):
        ov = [{"path_pattern": r"d:\myfiles\archive", "directive": policy.PROTECTED,
               "note": "не трогать"}]
        zone, _ = policy.classify_path(r"D:\MyFiles\Archive\a.jpg", ov)
        self.assertEqual(zone, policy.PROTECTED)


class TestCheckOp(unittest.TestCase):
    def setUp(self):
        self.conn = mapdb.connect(":memory:")
        self.pol = {"retention_days": 30, "kill_switch": False}

    def test_protected_blocked(self):
        ok, reason = policy.check_op(self.conn, {
            "kind": "trash", "src": r"C:\Windows\System32\x.dll", "_approved": True}, self.pol)
        self.assertFalse(ok)
        self.assertIn("PROTECTED", reason)

    def test_cloud_local_mutation_blocked(self):
        ok, reason = policy.check_op(self.conn, {
            "kind": "move", "src": r"C:\Users\X\OneDrive\a.docx",
            "dst": r"D:\Archive\a.docx", "_approved": True}, self.pol)
        self.assertFalse(ok)
        self.assertIn("CLOUD_SYNCED", reason)

    def test_ask_requires_approval(self):
        op = {"kind": "move", "src": r"D:\Files\a.jpg", "dst": r"D:\Sorted\a.jpg"}
        ok, _ = policy.check_op(self.conn, op, self.pol)
        self.assertFalse(ok)
        ok, _ = policy.check_op(self.conn, {**op, "_approved": True}, self.pol)
        self.assertTrue(ok)

    def test_kill_switch(self):
        ok, reason = policy.check_op(self.conn, {
            "kind": "move", "src": r"D:\a", "dst": r"D:\b", "_approved": True},
            {**self.pol, "kill_switch": True})
        self.assertFalse(ok)
        self.assertIn("kill", reason)


class TestGuardBlob(unittest.TestCase):
    def test_json_escaped_protected(self):
        import json
        blob = json.dumps({"path": r"C:\Windows\System32\x.dll"})
        zone, _ = policy.classify_text_paths(blob)
        self.assertEqual(zone, policy.PROTECTED)

    def test_benign_blob(self):
        import json
        blob = json.dumps({"path": r"D:\MyFiles\a.jpg"})
        zone, _ = policy.classify_text_paths(blob)
        self.assertNotEqual(zone, policy.PROTECTED)

class TestWindowsUserTempArea(unittest.TestCase):
    """User %TEMP% under AppData is a sanctioned user area, not APP_MANAGED.

    Regression: on Windows CI (and real PCs) temp dirs live in
    AppData\Local\Temp; the broad appdata pattern must not block the
    user_temp AUTO class or temp-dir-based tests.
    """

    def test_user_temp_is_ask(self):
        zone, _ = policy.classify_path(r"C:\Users\x\AppData\Local\Temp\t1\f.txt")
        self.assertEqual(zone, policy.ASK)

    def test_other_appdata_still_app_managed(self):
        for p in (r"C:\Users\x\AppData\Roaming\App\data.db",
                  r"C:\Users\x\AppData\Local\App\cache"):
            zone, _ = policy.classify_path(p)
            self.assertEqual(zone, policy.APP_MANAGED)

    def test_system_temp_still_protected(self):
        zone, _ = policy.classify_path(r"C:\Windows\Temp\sys.tmp")
        self.assertEqual(zone, policy.PROTECTED)

if __name__ == "__main__":
    unittest.main()
