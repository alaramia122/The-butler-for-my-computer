"""Quarantine (trash) — two-phase deletion, manifests, retention, restore.

C: trash lives on the data volume so junk physically frees C:.
Hard-delete never happens from plans; only expired-retention purge under
standing policy, and only via this module.
"""

from __future__ import annotations

import os
import time

from . import mapdb


def quarantine_root_for(vol, volumes, data_dir) -> str:
    """System volume -> data volume quarantine; others -> own volume."""
    if vol is not None and getattr(vol, "role", "") == "system":
        for v in volumes:
            if v.role == "data":
                return os.path.join(v.root, "Hermes", "Quarantine")
    if vol is not None and getattr(vol, "root", ""):
        return os.path.join(vol.root, "Hermes", "Quarantine")
    return os.path.join(str(data_dir), "quarantine")


def record(conn, src, dst, size, plan_id, retention_days=30, policy_hash=""):
    undo_until = time.time() + retention_days * 86400
    conn.execute(
        """INSERT INTO auto_log(ts,class,action,src,dst,bytes,undo_until,policy_hash)
           VALUES(?,?,?,?,?,?,?,?)""",
        (time.time(), "trash", "trash", src, dst, size, undo_until, policy_hash))
    conn.commit()


def restore(conn, entry_id: int) -> tuple[bool, str]:
    row = conn.execute("SELECT * FROM auto_log WHERE id=?", (entry_id,)).fetchone()
    if row is None:
        return False, "entry not found"
    if row["restored"]:
        return False, "already restored"
    if not os.path.exists(row["dst"]):
        return False, "quarantined file missing"
    if os.path.exists(row["src"]):
        return False, f"original path occupied: {row['src']}"
    os.makedirs(os.path.dirname(row["src"]), exist_ok=True)
    os.replace(row["dst"], row["src"])
    conn.execute("UPDATE auto_log SET restored=1 WHERE id=?", (entry_id,))
    conn.commit()
    return True, "restored"


def purge_expired(conn, now=None) -> dict:
    """Retention purge — standing-policy sanctioned, irreversible, audited."""
    now = now or time.time()
    rows = conn.execute(
        "SELECT * FROM auto_log WHERE undo_until < ? AND restored=0", (now,)).fetchall()
    purged = 0
    for r in rows:
        try:
            if os.path.isfile(r["dst"]):
                os.remove(r["dst"])
                purged += 1
            conn.execute("DELETE FROM auto_log WHERE id=?", (r["id"],))
        except OSError:
            pass
    conn.commit()
    return {"purged": purged}
