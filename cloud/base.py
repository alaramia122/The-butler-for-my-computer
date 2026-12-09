"""Cloud adapters (§16) — optional module, local-first.

Two planes: LOCAL (sync folders: inventory, copy-out, dehydrate, selective
sync guidance — never local move/delete) and CLOUD (API plans, ASK-only,
cloud trash). Phase 0: interfaces + stubs; OAuth flows in integration phase.
Tokens go to OS protected storage (Windows Credential Manager/DPAPI), never
to config files.
"""

from __future__ import annotations


class CloudAdapter:
    service = "base"
    hash_algo = "sha256"

    def connect(self):
        raise NotImplementedError("STUB: OAuth flow (device code / installed-app)")

    def inventory(self, delta_token=None):
        raise NotImplementedError("STUB: paginated/delta inventory -> cloud_items")

    def trash_remote(self, remote_id):
        raise NotImplementedError("STUB: delete -> CLOUD trash (never permanent)")

    def restore_remote(self, remote_id):
        raise NotImplementedError("STUB: restore from cloud trash")

    def download(self, remote_id, dst):
        raise NotImplementedError("STUB: copy-out to local archive + hash verify")

    def dehydrate_local(self, path):
        raise NotImplementedError("STUB: online-only (OneDrive: attrib +U -P)")


class OneDriveAdapter(CloudAdapter):
    service = "onedrive"
    hash_algo = "quickXorHash"   # Graph uses QuickXorHash — local side must match


class GoogleDriveAdapter(CloudAdapter):
    service = "gdrive"
    hash_algo = "md5"


class YandexDiskAdapter(CloudAdapter):
    service = "yadisk"
    hash_algo = "md5"            # API also exposes sha256 for some ops


ADAPTERS = {"onedrive": OneDriveAdapter, "gdrive": GoogleDriveAdapter,
            "yadisk": YandexDiskAdapter}
