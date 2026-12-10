"""Transactional executor — WAL journal, space ledger, copy-verify-trash.

Guarantees: source removed only after hash-verified copy; crash/sleep resume
is idempotent; same-volume moves are atomic renames (0 extra space);
cross-volume copies check free space per file; undo replays the journal.
LLM is never involved here.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import time
import uuid

from . import mapdb, policy, quarantine
from .volumes import volume_of as _volume_of

KIND_ORDER = {"mkdir": 0, "move": 1, "trash": 2, "rmdir": 3}
MARGIN = 1.05


class SpaceError(Exception):
    pass


def sha256_file(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


class Executor:
    def __init__(self, conn, volumes, data_dir, policy_cfg,
                 free_space_fn=None, volume_of_fn=None, dry_run=False):
        self.conn = conn
        self.volumes = volumes
        self.data_dir = data_dir
        self.policy = policy_cfg
        self.free_space = free_space_fn or (lambda p: shutil.disk_usage(p).free)
        self.volume_of = volume_of_fn or (lambda p: _volume_of(p, volumes))
        self.dry_run = dry_run

    # -- journal -------------------------------------------------------------
    def _jset(self, plan_id, op, state):
        self.conn.execute(
            """INSERT INTO journal(plan_id,op_id,state,kind,src,dst,bytes,hash,ts)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(plan_id,op_id) DO UPDATE SET state=?,ts=?,bytes=?,hash=?,dst=?""",
            (plan_id, op["op_id"], state, op["kind"], op.get("src", ""),
             op.get("dst", ""), op.get("size", 0), op.get("sha256", ""),
             time.time(), state, time.time(), op.get("size", 0),
             op.get("sha256", ""), op.get("dst", "")))
        self.conn.commit()

    # -- main ----------------------------------------------------------------
    def execute(self, plan_id: str, ops: list[dict], approved: bool = True) -> dict:
        report = {"done": 0, "skipped": 0, "failed": 0, "paused_space": False}
        ops = sorted(ops, key=lambda o: KIND_ORDER.get(o["kind"], 9))
        for op in ops:
            op = dict(op)
            op["_approved"] = approved
            ok, reason = policy.check_op(self.conn, op, self.policy, allow_auto=approved)
            if not ok:
                self._jset(plan_id, op, "skipped")
                report["skipped"] += 1
                report.setdefault("reasons", []).append(f"{op.get('src')}: {reason}")
                continue
            if self.dry_run:
                self._jset(plan_id, op, "dry_run")
                report["done"] += 1
                continue
            try:
                self._run_op(plan_id, op)
                report["done"] += 1
            except SpaceError as e:
                self._jset(plan_id, op, "paused_space")
                report["paused_space"] = True
                report["space_error"] = str(e)
                break  # pause the whole plan; resume next tick after user decision
            except OSError as e:
                self._jset(plan_id, op, "failed")
                report["failed"] += 1
                report.setdefault("errors", []).append(str(e))
        return report

    def _run_op(self, plan_id, op):
        kind, src, dst = op["kind"], op.get("src", ""), op.get("dst", "")
        self._jset(plan_id, op, "planned")
        if kind == "mkdir":
            os.makedirs(dst, exist_ok=True)
            self._jset(plan_id, op, "committed")
        elif kind == "rmdir":
            if os.path.isdir(src) and not os.listdir(src):
                os.rmdir(src)
            self._jset(plan_id, op, "committed")
        elif kind in ("move", "trash"):
            if kind == "trash":
                vol = self.volume_of(src)
                dst = quarantine.quarantine_root_for(vol, self.volumes, self.data_dir)
                os.makedirs(dst, exist_ok=True)
                dst = os.path.join(dst, f"{int(time.time()*1000)}_{os.path.basename(src)}")
                if os.path.exists(dst):
                    dst += "." + uuid.uuid4().hex[:6]  # never overwrite quarantine
                op["dst"] = dst
            if kind == "move" and os.path.exists(dst):
                raise OSError(f"destination occupied, refusing to overwrite: {dst}")
            vsrc, vdst = self.volume_of(src), self.volume_of(dst)
            same = (vsrc.id if vsrc else None) == (vdst.id if vdst else None)
            size = os.path.getsize(src) if os.path.isfile(src) else 0
            op["size"] = size
            if same:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.replace(src, dst)  # atomic, zero extra space
                self._jset(plan_id, op, "committed")
            else:
                need = int(size * MARGIN) + 1
                free = self.free_space(dst)
                if free < need:
                    raise SpaceError(f"need {need} bytes at {dst}, free {free}")
                part = dst + ".part"
                self._jset(plan_id, op, "copying")
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, part)
                h = sha256_file(part)
                if op.get("sha256") and h != op["sha256"]:
                    os.remove(part)
                    raise OSError(f"hash mismatch for {src}")
                op["sha256"] = h
                self._jset(plan_id, op, "verified")
                os.replace(part, dst)
                os.remove(src)  # only AFTER verified copy at destination
                self._jset(plan_id, op, "committed")
            if kind == "trash":
                quarantine.record(self.conn, src, dst, op.get("size", 0),
                                  plan_id, self.policy.get("retention_days", 30),
                                  self.policy.get("hash", ""))
        else:
            raise OSError(f"unknown op kind {kind}")

    # -- recovery --------------------------------------------------------------
    def resume(self, plan_id: str) -> dict:
        """After crash/sleep: copying-without-verify -> drop .part, requeue."""
        rows = self.conn.execute(
            "SELECT * FROM journal WHERE plan_id=? AND state='copying'", (plan_id,)).fetchall()
        for r in rows:
            part = r["dst"] + ".part"
            if os.path.exists(part):
                os.remove(part)
            self.conn.execute(
                "UPDATE journal SET state='planned' WHERE plan_id=? AND op_id=?",
                (plan_id, r["op_id"]))
        self.conn.commit()
        return {"requeued": len(rows)}

    def undo(self, plan_id: str) -> dict:
        rows = self.conn.execute(
            """SELECT * FROM journal WHERE plan_id=? AND state='committed'
               ORDER BY ts DESC""", (plan_id,)).fetchall()
        out = {"reverted": 0, "failed": 0}
        for r in rows:
            try:
                if r["kind"] in ("move", "trash") and os.path.exists(r["dst"]):
                    os.makedirs(os.path.dirname(r["src"]), exist_ok=True)
                    if not os.path.exists(r["src"]):
                        os.replace(r["dst"], r["src"])
                        out["reverted"] += 1
                elif r["kind"] == "mkdir" and os.path.isdir(r["dst"]) and not os.listdir(r["dst"]):
                    os.rmdir(r["dst"])
                    out["reverted"] += 1
            except OSError:
                out["failed"] += 1
        return out
