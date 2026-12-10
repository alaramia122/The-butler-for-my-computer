"""Google Drive API v3 — bearer token (obtained via scripts/gdrive_auth.py),
files.list inventory, trash/untrash (restorable), alt=media download + md5.
"""

from __future__ import annotations

import hashlib

from .base import CloudAdapter

API = "https://www.googleapis.com/drive/v3"


class GoogleDriveAdapter(CloudAdapter):
    service = "gdrive"
    hash_algo = "md5"

    def _auth(self):
        return {"Authorization": f"Bearer {self.tokens['access_token']}"}

    def inventory(self) -> list[dict]:
        items, token = [], None
        while True:
            url = (f"{API}/files?pageSize=1000&fields=nextPageToken,"
                   "files(id,name,mimeType,size,md5Checksum,modifiedTime,parents,trashed)"
                   "&q=trashed=false")
            if token:
                url += f"&pageToken={token}"
            page = self._request("GET", url, self._auth())
            for it in page.get("files", []):
                items.append({
                    "remote_id": it["id"],
                    "path": "/" + it["name"],  # full paths resolved lazily via parents
                    "size": int(it.get("size", 0) or 0),
                    "mtime": 0,
                    "hash": it.get("md5Checksum"),
                    "is_dir": it.get("mimeType") == "application/vnd.google-apps.folder",
                    "deleted": False,
                    "raw_mtime": it.get("modifiedTime"),
                })
            token = page.get("nextPageToken")
            if not token:
                break
        return items

    def trash_remote(self, item: dict):
        return self._request("PATCH", f"{API}/files/{item['remote_id']}",
                             self._auth(), {"trashed": True})

    def restore_remote(self, item: dict):
        return self._request("PATCH", f"{API}/files/{item['remote_id']}",
                             self._auth(), {"trashed": False})

    def download(self, item: dict, dst: str) -> str:
        status, raw = self.transport(
            "GET", f"{API}/files/{item['remote_id']}?alt=media", self._auth(), None)
        if status >= 400:
            from .base import CloudError
            raise CloudError(status, "download failed")
        with open(dst, "wb") as f:
            f.write(raw)
        got = hashlib.md5(raw).hexdigest()
        if item.get("hash") and got != item["hash"]:
            raise ValueError(f"md5 mismatch: {got} != {item['hash']}")
        return got
