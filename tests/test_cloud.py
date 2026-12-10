import base64
import json
import os
import sys
import tempfile
import unittest
from unittest import mock
import _loader
_loader.ensure()

from fs_butler.cloud import base, ops, quickxor, tokens
from fs_butler.cloud.gdrive import GoogleDriveAdapter
from fs_butler.cloud.onedrive import OneDriveAdapter
from fs_butler.cloud.yadisk import YandexDiskAdapter
from fs_butler.core import approvals, mapdb


class TestQuickXor(unittest.TestCase):
    def test_empty_vector(self):
        h = quickxor.QuickXorHash()
        self.assertEqual(h.digest_b64(), "AAAAAAAAAAAAAAAAAAAAAAAAAAA=")

    def test_chunked_equals_oneshot(self):
        data = bytes(range(256)) * 37
        a = quickxor.QuickXorHash()
        a.update(data)
        b = quickxor.QuickXorHash()
        for i in range(0, len(data), 97):
            b.update(data[i:i + 97])
        self.assertEqual(a.digest_b64(), b.digest_b64())

    def test_length_matters(self):
        a, b = quickxor.QuickXorHash(), quickxor.QuickXorHash()
        a.update(b"\x00")
        b.update(b"\x00\x00")
        self.assertNotEqual(a.digest_b64(), b.digest_b64())

    def test_digest_is_20_bytes(self):
        h = quickxor.QuickXorHash()
        h.update(b"hello world")
        self.assertEqual(len(base64.b64decode(h.digest_b64())), 20)


class FakeTransport:
    """Scripted (status, bytes) responses; records calls."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers=None, body=None):
        self.calls.append((method, url, headers, body))
        return self.responses.pop(0)


def jresp(obj, status=200):
    return status, json.dumps(obj).encode()


class TestBase(unittest.TestCase):
    def test_retry_on_429(self):
        sleeps = []
        t = FakeTransport([(429, b"slow"), (429, b"slow"), jresp({"ok": 1})])
        ad = base.CloudAdapter(transport=t, sleep=sleeps.append)
        out = ad._request("GET", "https://x")
        self.assertEqual(out, {"ok": 1})
        self.assertEqual(len(sleeps), 2)

    def test_error_raises(self):
        t = FakeTransport([(403, b"denied")])
        ad = base.CloudAdapter(transport=t)
        with self.assertRaises(base.CloudError):
            ad._request("GET", "https://x")


class TestOneDrive(unittest.TestCase):
    def test_inventory_delta_paging(self):
        page1 = {"value": [{"id": "i1", "name": "a.txt", "size": 3,
                            "parentReference": {"path": "/drive/root:/Docs"},
                            "file": {"hashes": {"quickXorHash": "QQ=="}}}],
                 "@odata.nextLink": "https://next"}
        page2 = {"value": [{"id": "i2", "name": "Sub", "folder": {},
                            "parentReference": {"path": "/drive/root:"}}],
                 "@odata.deltaLink": "https://delta"}
        t = FakeTransport([jresp(page1), jresp(page2)])
        ad = OneDriveAdapter({"access_token": "tok"}, transport=t)
        items = ad.inventory()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["path"], "/Docs/a.txt")
        self.assertTrue(items[1]["is_dir"])
        self.assertEqual(ad.tokens["delta_link"], "https://delta")

    def test_trash_delete(self):
        t = FakeTransport([(204, b"")])
        ad = OneDriveAdapter({"access_token": "tok"}, transport=t)
        ad.trash_remote({"remote_id": "i1"})
        self.assertEqual(t.calls[0][0], "DELETE")
        self.assertIn("/me/drive/items/i1", t.calls[0][1])

    def test_download_verifies_quickxor(self):
        payload = b"cloud payload"
        h = quickxor.QuickXorHash()
        h.update(payload)
        good = h.digest_b64()
        with tempfile.TemporaryDirectory() as d:
            dst = os.path.join(d, "f.bin")
            meta = {"@microsoft.graph.downloadUrl": "https://dl",
                    "file": {"hashes": {"quickXorHash": good}}}
            t = FakeTransport([jresp(meta), (200, payload)])
            ad = OneDriveAdapter({"access_token": "tok"}, transport=t)
            got = ad.download({"remote_id": "i1"}, dst)
            self.assertEqual(got, good)
            t2 = FakeTransport([jresp(meta), (200, b"corrupted!!")])
            ad2 = OneDriveAdapter({"access_token": "tok"}, transport=t2)
            with self.assertRaises(ValueError):
                ad2.download({"remote_id": "i1"}, dst)


class TestGDrive(unittest.TestCase):
    def test_inventory_paging_and_trash(self):
        p1 = {"files": [{"id": "f1", "name": "a.zip", "size": "10",
                         "mimeType": "application/zip", "md5Checksum": "m"}],
              "nextPageToken": "n"}
        p2 = {"files": [{"id": "d1", "name": "Dir",
                         "mimeType": "application/vnd.google-apps.folder"}]}
        t = FakeTransport([jresp(p1), jresp(p2), jresp({"id": "f1", "trashed": True})])
        ad = GoogleDriveAdapter({"access_token": "tok"}, transport=t)
        items = ad.inventory()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["size"], 10)
        ad.trash_remote({"remote_id": "f1"})
        self.assertEqual(t.calls[2][0], "PATCH")
        self.assertIn(b'"trashed": true', t.calls[2][3])


class TestYandex(unittest.TestCase):
    def test_recursive_inventory_and_restore(self):
        root = {"_embedded": {"total": 2, "items": [
            {"path": "disk:/Docs", "type": "dir"},
            {"path": "disk:/a.mp3", "type": "file", "size": 5, "md5": "m"}]}}
        docs = {"_embedded": {"total": 0, "items": []}}
        t = FakeTransport([jresp(root), jresp(docs), jresp({})])
        ad = YandexDiskAdapter({"access_token": "tok"}, transport=t)
        items = ad.inventory()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[1]["path"], "/a.mp3")
        ad.restore_remote({"path": "/a.mp3"})
        self.assertEqual(t.calls[2][0], "PUT")
        self.assertIn("/trash/resources/restore", t.calls[2][1])


class TestTokensAndOps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dd = self.tmp.name
        self.conn = mapdb.connect(":memory:")

    def tearDown(self):
        self.tmp.cleanup()

    def test_token_roundtrip(self):
        tokens.save(self.dd, "yadisk", {"access_token": "secret"})
        self.assertEqual(tokens.load(self.dd, "yadisk")["access_token"], "secret")
        if sys.platform != "win32":
            mode = os.stat(os.path.join(self.dd, "cloud_tokens", "yadisk.bin")).st_mode
            self.assertEqual(mode & 0o777, 0o600)
        tokens.delete(self.dd, "yadisk")
        self.assertIsNone(tokens.load(self.dd, "yadisk"))

    def test_sync_and_plan_and_execute(self):
        t = FakeTransport([jresp({"files": [
            {"id": "f1", "name": "junk.zip", "size": "100", "mimeType": "application/zip"},
            {"id": "f2", "name": "photo.jpg", "size": "200", "mimeType": "image/jpeg"}]})])
        ad = GoogleDriveAdapter({"access_token": "tok"}, transport=t)
        n = ops.sync_inventory(self.conn, ad)
        self.assertEqual(n, 2)
        row = self.conn.execute("SELECT semantic FROM cloud_items WHERE remote_id='f2'").fetchone()
        self.assertEqual(row["semantic"], "Медиа/Фото")
        plan = ops.build_plan(self.conn, "gdrive",
                              [{"remote_id": "f1", "path": "/junk.zip", "size": 100,
                                "action": "trash"}], {"g1": "мусор из облака"})
        self.assertEqual(plan["origin"], "cloud")
        self.assertEqual(plan["status"], "pending")
        # unapproved execute refused
        res = ops.execute_plan(self.conn, plan["id"], self.dd)
        self.assertFalse(res["ok"])
        # plain approve insufficient; cloud word works
        self.assertFalse(approvals.approve(self.conn, plan["id"], "h")["ok"])
        self.assertTrue(approvals.approve(self.conn, plan["id"], "h", cloud_word=True)["ok"])

        class FakeAdapter:
            service = "gdrive"

            def __init__(self):
                self.trashed = []

            def trash_remote(self, op):
                self.trashed.append(op["remote_id"])

        fake = FakeAdapter()
        with mock.patch.object(ops, "get_adapter", return_value=fake):
            res = ops.execute_plan(self.conn, plan["id"], self.dd)
        self.assertTrue(res["ok"])
        self.assertEqual(fake.trashed, ["f1"])
        st = self.conn.execute("SELECT status FROM cloud_items WHERE remote_id='f1'").fetchone()
        self.assertEqual(st["status"], "trashed")
        log = self.conn.execute("SELECT class, src FROM auto_log").fetchone()
        self.assertEqual(log["class"], "cloud")


if __name__ == "__main__":
    unittest.main()
