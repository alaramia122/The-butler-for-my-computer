"""OneDrive (Microsoft Graph) — device code flow, delta inventory, recycle bin.

Public client (no secret): Azure app registration with 'Allow public client
flows' = yes, scopes Files.ReadWrite offline_access. Device code works on any
plan incl. personal accounts.
"""

from __future__ import annotations

import urllib.parse

from .base import CloudAdapter
from .quickxor import quickxorhash_file

GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com/consumers/oauth2/v2.0"
DEFAULT_CLIENT_ID = ""  # user registers an app; wizard stores client_id in tokens


class OneDriveAdapter(CloudAdapter):
    service = "onedrive"
    hash_algo = "quickxor"

    def _auth(self):
        return {"Authorization": f"Bearer {self.tokens['access_token']}"}

    def refresh(self):
        form = urllib.parse.urlencode({
            "client_id": self.tokens["client_id"],
            "grant_type": "refresh_token",
            "refresh_token": self.tokens["refresh_token"],
            "scope": "Files.ReadWrite offline_access",
        }).encode()
        data = self._request("POST", f"{LOGIN}/token",
                             {"Content-Type": "application/x-www-form-urlencoded"}, form)
        self.tokens.update(data)
        return data

    def device_code_start(self, client_id: str) -> dict:
        form = urllib.parse.urlencode({
            "client_id": client_id,
            "scope": "Files.ReadWrite offline_access",
        }).encode()
        return self._request("POST", f"{LOGIN}/devicecode",
                             {"Content-Type": "application/x-www-form-urlencoded"}, form)

    def device_code_poll(self, client_id: str, device_code: str) -> dict:
        form = urllib.parse.urlencode({
            "client_id": client_id,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device_code,
        }).encode()
        return self._request("POST", f"{LOGIN}/token",
                             {"Content-Type": "application/x-www-form-urlencoded"}, form)

    def inventory(self) -> list[dict]:
        url = self.tokens.get("delta_link") or f"{GRAPH}/me/drive/root/delta"
        items = []
        while url:
            page = self._request("GET", url, self._auth())
            for it in page.get("value", []):
                parent = (it.get("parentReference") or {}).get("path", "")
                parent = parent.split("/root:", 1)[-1]
                items.append({
                    "remote_id": it["id"],
                    "path": f"{parent}/{it['name']}",
                    "size": it.get("size", 0),
                    "mtime": 0,  # parsed by ops from lastModifiedDateTime if needed
                    "hash": (it.get("file", {}).get("hashes") or {}).get("quickXorHash"),
                    "is_dir": "folder" in it,
                    "deleted": "deleted" in it,
                    "raw_mtime": it.get("lastModifiedDateTime"),
                })
            url = page.get("@odata.nextLink")
            if page.get("@odata.deltaLink"):
                self.tokens["delta_link"] = page["@odata.deltaLink"]
        return items

    def trash_remote(self, item: dict):
        # DELETE moves to the OneDrive recycle bin (93 days personal) — restorable.
        return self._request("DELETE", f"{GRAPH}/me/drive/items/{item['remote_id']}",
                             self._auth())

    def restore_remote(self, item: dict):
        return self._request("POST",
                             f"{GRAPH}/me/drive/items/{item['remote_id']}/restore",
                             self._auth())

    def download(self, item: dict, dst: str) -> str:
        meta = self._request("GET", f"{GRAPH}/me/drive/items/{item['remote_id']}",
                             self._auth())
        url = meta.get("@microsoft.graph.downloadUrl")
        if not url:
            raise ValueError("no downloadUrl (folder or placeholder?)")
        status, raw = self.transport("GET", url, None, None)
        if status >= 400:
            from .base import CloudError
            raise CloudError(status, "download failed")
        with open(dst, "wb") as f:
            f.write(raw)
        got = quickxorhash_file(dst)
        want = (meta.get("file", {}).get("hashes") or {}).get("quickXorHash")
        if want and got != want:
            raise ValueError(f"quickxor mismatch: {got} != {want}")
        return got
