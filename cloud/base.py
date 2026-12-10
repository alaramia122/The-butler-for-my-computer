"""Cloud adapter base — stdlib HTTP with retries, injectable transport.

Two-plane safety (§16): local sync folders are CLOUD_SYNCED (no local
mutations); cloud mutations go through API plans, ASK-only, cloud trash.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request


class CloudError(Exception):
    def __init__(self, status, message):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


def default_transport(method: str, url: str, headers=None, body=None):
    req = urllib.request.Request(url, data=body, method=method,
                                 headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class CloudAdapter:
    service = "base"
    hash_algo = "sha256"

    def __init__(self, tokens: dict | None = None, transport=None, sleep=time.sleep):
        self.tokens = tokens or {}
        self.transport = transport or default_transport
        self.sleep = sleep

    def _request(self, method, url, headers=None, body=None, retries=3):
        hdrs = dict(headers or {})
        data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
        if data is not None and "Content-Type" not in hdrs:
            hdrs["Content-Type"] = "application/json"
        for attempt in range(retries + 1):
            status, raw = self.transport(method, url, hdrs, data)
            if status in (429, 503) and attempt < retries:
                self.sleep(2 ** attempt)
                continue
            if status >= 400:
                raise CloudError(status, raw[:500].decode("utf-8", errors="replace"))
            return json.loads(raw) if raw else {}
        raise CloudError(429, "rate limited after retries")

    # --- interface -----------------------------------------------------------
    def inventory(self) -> list[dict]:
        """Normalized items: {remote_id, path, size, mtime, hash, is_dir}."""
        raise NotImplementedError

    def trash_remote(self, item: dict):
        raise NotImplementedError

    def restore_remote(self, item: dict):
        raise NotImplementedError

    def download(self, item: dict, dst: str) -> str:
        """Download + return verified hash (adapter algo)."""
        raise NotImplementedError
