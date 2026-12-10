"""Pure validation logic for the helper protocol — unit-testable anywhere.

Security model: the pipe is ACL-restricted to the installing user; requests
are JSON with a fixed schema; only admin catalog items are executable; each
item needs an explicit standing permission; daily rate limit; full audit.
The helper executes FIXED catalog code — never agent-generated scripts.
"""

from __future__ import annotations

import re
import time

PROTOCOL_VERSION = 1
SAFE_TARGET = re.compile(r"^[A-Za-z]:\\[^\x00-\x1f\"';|&<>]*$")
MAX_OPS_PER_DAY = 20
ADMIN_ITEMS = {
    "hibernation.off", "pagefile.move", "dism.component_cleanup",
    "delivery_optimization.cache", "long_paths.enable",
}


def validate_request(req: dict, permissions: dict, audit_today: int,
                     now=None) -> tuple[bool, str]:
    """(ok, reason). Fail-closed on anything malformed."""
    now = now or time.time()
    if not isinstance(req, dict):
        return False, "request must be an object"
    if req.get("v") != PROTOCOL_VERSION:
        return False, "protocol version mismatch"
    op = req.get("op")
    if op not in ADMIN_ITEMS:
        return False, f"not in admin allowlist: {op}"
    if not isinstance(req.get("rollback", False), bool):
        return False, "rollback must be bool"
    target = req.get("target")
    if target is not None and not isinstance(target, (str, dict)):
        return False, "bad target type"
    if op == "pagefile.move" and isinstance(target, str) and not SAFE_TARGET.match(target):
        return False, "unsafe pagefile target"
    perm = permissions.get(op)
    if not isinstance(perm, dict) or not perm.get("allowed"):
        return False, f"no standing permission for {op}"
    expires = perm.get("expires_at")
    if expires and now > expires:
        return False, f"permission for {op} expired"
    if audit_today >= MAX_OPS_PER_DAY:
        return False, "daily rate limit reached"
    return True, "ok"


def grant(permissions: dict, item_id: str, days: float | None = None,
          now=None) -> dict:
    """User consent recorded as a standing permission (chat: admin-grant)."""
    if item_id not in ADMIN_ITEMS:
        raise ValueError(f"not in admin allowlist: {item_id}")
    now = now or time.time()
    permissions[item_id] = {"allowed": True, "granted_at": now,
                            "expires_at": now + days * 86400 if days else None}
    return permissions


def revoke(permissions: dict, item_id: str) -> dict:
    permissions.pop(item_id, None)
    return permissions
