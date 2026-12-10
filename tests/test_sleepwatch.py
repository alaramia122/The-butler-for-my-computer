import os
import tempfile
import time
import unittest
import _loader
_loader.ensure()

from fs_butler.core import sleepwatch


class TestSleepWatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dd = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_window_normal(self):
        h = {"from": 8, "to": 23}
        self.assertTrue(sleepwatch.in_active_window(h, 10))
        self.assertFalse(sleepwatch.in_active_window(h, 3))
        self.assertFalse(sleepwatch.in_active_window(h, 23))

    def test_window_overnight(self):
        h = {"from": 22, "to": 6}
        self.assertTrue(sleepwatch.in_active_window(h, 23))
        self.assertTrue(sleepwatch.in_active_window(h, 2))
        self.assertFalse(sleepwatch.in_active_window(h, 12))

    def test_tick_gap_detection(self):
        now = time.time()
        self.assertEqual(sleepwatch.record_tick(self.dd, now - 5 * 3600), 0)
        gap = sleepwatch.record_tick(self.dd, now)
        self.assertGreater(gap, sleepwatch.SLEEP_GAP_SEC)

    def test_learn_hours_daytime(self):
        base = time.time() - 4 * 86400
        p = os.path.join(self.dd, "ticks.jsonl")
        ticks = []
        for day in range(4):
            for hour in range(9, 23):  # awake 9..22
                ticks.append(base + day * 86400 + hour * 3600)
        with open(p, "w") as f:
            f.write("\n".join(str(t) for t in ticks))
        learned = sleepwatch.learn_active_hours(self.dd)
        self.assertIsNotNone(learned)
        self.assertLessEqual(learned["from"], 9)
        self.assertGreaterEqual(learned["to"], 22)
        self.assertEqual(learned["source"], "learned")

    def test_learn_needs_data(self):
        self.assertIsNone(sleepwatch.learn_active_hours(self.dd))

    def test_user_hours_never_overridden(self):
        sleepwatch.save_active_hours(self.dd, {"from": 7, "to": 21, "source": "user",
                                               "wake_timers": False})
        p = os.path.join(self.dd, "ticks.jsonl")
        base = time.time() - 86400
        with open(p, "w") as f:
            f.write("\n".join(str(base + h * 3600) for h in range(10, 20)) * 1)
        # duplicate ticks to exceed min_ticks
        lines = [str(base + h * 3600 + m * 60) for h in range(10, 20) for m in range(6)]
        with open(p, "w") as f:
            f.write("\n".join(lines))
        got = sleepwatch.maybe_update_hours(self.dd)
        self.assertEqual((got["from"], got["to"]), (7, 21))


if __name__ == "__main__":
    unittest.main()
