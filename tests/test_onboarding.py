import json
import os
import tempfile
import unittest
import _loader
_loader.ensure()

from fs_butler.core import mapdb, onboarding, policy_config
from fs_butler.core.volumes import Volume

TOKEN = "123456789:AAH" + "a" * 33


class OnboardingBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dd = os.path.join(self.tmp.name, "data")
        os.makedirs(self.dd)
        self.c = os.path.join(self.tmp.name, "C")
        self.d = os.path.join(self.tmp.name, "D")
        os.makedirs(self.c)
        os.makedirs(self.d)
        self.conn = mapdb.connect(":memory:")
        self.vols = [Volume(id="C", letter="C:", root=self.c, media="SSD",
                            capacity=1 << 38, free=1 << 36),
                     Volume(id="D", letter="D:", root=self.d, media="HDD",
                            capacity=1 << 40, free=1 << 39)]
        self.inv = lambda: list(self.vols)

    def tearDown(self):
        self.tmp.cleanup()

    def adv(self, answer):
        return onboarding.advance(self.dd, self.conn, answer, inventory_fn=self.inv)

    def test_parse_roles_russian(self):
        roles = onboarding.parse_roles("D данные, E архив, F исключить", self.vols)
        self.assertEqual(roles.get("D"), "data")
        self.assertIsNone(onboarding.parse_roles("да", self.vols))

    def test_parse_hours(self):
        self.assertEqual(onboarding.parse_hours("9-22")["from"], 9)
        self.assertEqual(onboarding.parse_hours("9–22")["to"], 22)
        self.assertIsNone(onboarding.parse_hours("да"))
        self.assertIsNone(onboarding.parse_hours("25-30"))

    def test_full_flow(self):
        r = self.adv("")
        self.assertEqual(r["step"], "language")
        self.assertEqual(self.adv("ru")["step"], "models")
        self.assertEqual(self.adv("да")["step"], "telegram")
        r = self.adv(TOKEN)
        self.assertEqual(r["step"], "disks")
        self.assertIn("D:", r["reply"])
        r = self.adv("да")
        self.assertEqual(r["step"], "scope")
        self.assertEqual(self.adv("нет")["step"], "policy")
        self.assertEqual(self.adv("2")["step"], "active_hours")
        self.assertEqual(self.adv("9-22")["step"], "admin")
        self.assertEqual(self.adv("ок")["step"], "cloud")
        r = self.adv("позже")
        self.assertTrue(r["done"])
        cfg = onboarding.load_config(self.dd)
        self.assertEqual(cfg["lang"], "ru")
        self.assertEqual(cfg["telegram_token"], TOKEN)
        self.assertEqual(cfg["archive_root"], self.d)
        self.assertEqual(cfg["admin_level"], 0)
        pol = policy_config.load(self.dd)
        self.assertEqual(pol["preset"], "balanced")
        hours = json.loads(open(os.path.join(self.dd, "active_hours.json")).read())
        self.assertEqual(hours["source"], "user")
        rows = {r["id"]: r["role"] for r in self.conn.execute("SELECT id, role FROM volumes")}
        self.assertEqual(rows["C"], "system")
        self.assertEqual(rows["D"], "archive")

    def test_telegram_bad_token(self):
        self.adv("")
        self.adv("ru")
        self.adv("да")
        r = self.adv("не токен")
        self.assertEqual(r["step"], "telegram")
        self.assertFalse(r["done"])

    def test_telegram_skip(self):
        self.adv("")
        self.adv("ru")
        self.adv("да")
        r = self.adv("пропустить")
        self.assertEqual(r["step"], "disks")

    def test_role_correction(self):
        self.adv("")
        self.adv("ru")
        self.adv("да")
        self.adv("пропустить")
        self.adv("C система, D данные")
        rows = {r["id"]: r["role"] for r in self.conn.execute("SELECT id, role FROM volumes")}
        self.assertEqual(rows["D"], "data")

    def test_scope_exclusion_override(self):
        self.adv("")
        self.adv("ru")
        self.adv("да")
        self.adv("пропустить")
        self.adv("да")
        self.adv(self.d + "/Secret")
        row = self.conn.execute("SELECT directive FROM overrides").fetchone()
        self.assertEqual(row["directive"], "PROTECTED")

    def test_state_persists(self):
        self.adv("")
        self.adv("ru")
        state = onboarding.load_state(self.dd)
        self.assertEqual(state["step"], "models")


if __name__ == "__main__":
    unittest.main()
