"""Yandex.Disk REST API — OAuth token, recursive listing, Trash, restore.

DELETE /v1/disk/resources moves to Trash (Корзина) by default — restorable via
PUT /v1/disk/trash/resources/restore. Download hrefs are short-lived.
"""

from __future__ import annotations

import hashlib

from .base import CloudAdapter

API = "https://cloud-api.yandex.net/v1/disk"


class YandexDiskAdapter(CloudAdapter):
    service = "yadisk"
    hash_algo = "md5"

    def _auth(self):
        return {"Authorization": f"OAuth {self.tokens['access_token']}"}

    def inventory(self) -> list[dict]:
        items = []
        stack = ["/"]
        while stack:
            path = stack.pop()
            offset = 0
            while True:
                page = self._request(
                    "GET",
                    f"{API}/resources?path={path}&limit=1000&offset={offset}",
                    self._auth())
                embedded = page.get("_embedded") or {}
                batch = embedded.get("items", [])
                for it in batch:
                    items.append({
                        "remote_id": it.get("resource_id") or it["path"],
                        "path": it["path"].replace("disk:", "", 1),
                        "size": it.get("size", 0) or 0,
                        "mtime": 0,
                        "hash": it.get("md5"),
                        "is_dir": it.get("type") == "dir",
                        "deleted": False,
                        "raw_mtime": it.get("modified"),
                    })
                    if it.get("type") == "dir":
                        stack.append(it["path"].replace("disk:", "", 1))
                offset += len(batch)
                if offset >= embedded.get("total", 0) or not batch:
                    break
        return items

    def trash_remote(self, item: dict):
        import urllib.parse
        path = urllib.parse.quote(item["path"], safe="/")
        return self._request("DELETE", f"{API}/resources?path={path}", self._auth())

    def restore_remote(self, item: dict):
        import urllib.parse
        name = item["path"].rsplit("/", 1)[-1]
        path = urllib.parse.quote(name)
        return self._request("PUT", f"{API}/trash/resources/restore?path={path}",
                             self._auth())

    def download(self, item: dict, dst: str) -> str:
        import urllib.parse
        path = urllib.parse.quote(item["path"], safe="/")
        link = self._request("GET", f"{API}/resources/download?path={path}", self._auth())
        status, raw = self.transport("GET", link["href"], None, None)
        if status >= 400:
            from .base import CloudError
            raise CloudError(status, "download failed")
        with open(dst, "wb") as f:
            f.write(raw)
        got = hashlib.md5(raw).hexdigest()
        if item.get("hash") and got != item["hash"]:
            raise ValueError(f"md5 mismatch: {got} != {item['hash']}")
        return got
