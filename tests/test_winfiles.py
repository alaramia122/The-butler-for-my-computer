import os
import sys
import tempfile
import unittest
import _loader
_loader.ensure()

from fs_butler.core import winfiles


class TestWinfiles(unittest.TestCase):
    def test_placeholder_masks(self):
        self.assertTrue(winfiles.is_placeholder(winfiles.FILE_ATTRIBUTE_OFFLINE))
        self.assertTrue(winfiles.is_placeholder(winfiles.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS))
        self.assertFalse(winfiles.is_placeholder(0x20))  # ARCHIVE

    def test_long_path_passthrough_posix(self):
        if sys.platform == "win32":
            self.skipTest("posix fallback test")
        self.assertEqual(winfiles.long_path("/tmp/x"), "/tmp/x")

    def test_stat_attrs_missing(self):
        self.assertEqual(winfiles.stat_attrs("/nonexistent/xyz"), 0)

    def test_copy_with_streams_posix_fallback(self):
        if sys.platform == "win32":
            self.skipTest("posix fallback test")
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "s"), os.path.join(d, "t")
            with open(src, "wb") as f:
                f.write(b"payload")
            winfiles.copy_with_streams(src, dst)
            with open(dst, "rb") as f:
                self.assertEqual(f.read(), b"payload")

    def test_is_locked_posix_false(self):
        if sys.platform == "win32":
            self.skipTest("posix fallback test")
        self.assertFalse(winfiles.is_locked(__file__))


if __name__ == "__main__":
    unittest.main()
