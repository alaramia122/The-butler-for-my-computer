"""Incremental scanner — metadata only, streaming, per-volume cursors.

Never follows symlinks/junctions/reparse points. PROTECTED/APP_MANAGED trees
are cataloged shallowly (1 level). Zero LLM involvement.
"""

from __future__ import annotations

import os
import stat
import time

from . import cascade, mapdb, policy

SKIP_NAMES = {"$recycle.bin", "system volume information", ".git",
              "node_modules", "__pycache__"}


def _is_link(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        attrs = getattr(st, "st_file_attributes", 0)
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if attrs & reparse_flag:
            return True
        return bool(getattr(st, "st_reparse_tag", 0))
    except OSError:
        return False


def scan(root, conn, volumes=None, max_files=None, protected_depth=1,
         peek_unknown=True) -> dict:
    """Walk root, upsert nodes, classify via cascade stages 0-2.

    Returns stats dict. Resumable cursor is stored in volumes.scan_cursor
    (phase 0: full walk each run; diff makes it cheap).
    """
    from .volumes import volume_of

    stats = {"files": 0, "dirs": 0, "links": 0, "skipped": 0,
             "new": 0, "changed": 0, "llm_queue": 0, "errors": 0}
    rules = mapdb.load_rules(conn)
    overrides = [dict(r) for r in conn.execute("SELECT * FROM overrides")]
    root = os.path.abspath(root)
    stack = [(root, 0)]
    t0 = time.time()
    while stack:
        path, depth = stack.pop()
        try:
            entries = list(os.scandir(path))
        except OSError:
            stats["errors"] += 1
            continue
        zone, reason = policy.classify_path(path, overrides)
        shallow = zone in (policy.PROTECTED, policy.APP_MANAGED) and depth >= protected_depth
        for e in entries:
            try:
                if e.name.casefold() in SKIP_NAMES:
                    stats["skipped"] += 1
                    continue
                if _is_link(e):
                    stats["links"] += 1
                    target = os.readlink(e.path) if e.is_symlink() else ""
                    nid, _ = mapdb.upsert_node(conn, e.path, "link",
                                               symlink_target=target)
                    mapdb.set_zone(conn, nid, policy.classify_path(e.path, overrides)[0],
                                   "link: never followed")
                    continue
                st = e.stat(follow_symlinks=False)
                vol = volume_of(e.path, volumes or [])
                vid = vol.id if vol else None
                if e.is_dir(follow_symlinks=False):
                    stats["dirs"] += 1
                    nid, changed = mapdb.upsert_node(conn, e.path, "dir",
                                                     mtime=st.st_mtime, volume_id=vid)
                    z, r = policy.classify_path(e.path, overrides)
                    mapdb.set_zone(conn, nid, z, r)
                    if not shallow:
                        stack.append((e.path, depth + 1))
                else:
                    stats["files"] += 1
                    ext = os.path.splitext(e.name)[1].casefold()
                    nid, changed = mapdb.upsert_node(
                        conn, e.path, "file", size=st.st_size, mtime=st.st_mtime,
                        volume_id=vid, ext=ext)
                    z, r = policy.classify_path(e.path, overrides)
                    mapdb.set_zone(conn, nid, z, r)
                    if changed or conn.execute(
                            "SELECT 1 FROM semantics WHERE node_id=?", (nid,)).fetchone() is None:
                        if changed:
                            stats["changed"] += 1
                        else:
                            stats["new"] += 1
                        res = cascade.classify(
                            {"path": e.path, "ext": ext, "size": st.st_size},
                            rules, peek=peek_unknown and z == policy.ASK)
                        mapdb.set_semantics(conn, nid, res["category"], res.get("role", ""),
                                            res["conf"], res["source"])
                        if cascade.needs_llm(res):
                            stats["llm_queue"] += 1
                    if max_files and stats["files"] >= max_files:
                        stack.clear()
                        break
            except OSError:
                stats["errors"] += 1
        conn.commit()
    stats["seconds"] = round(time.time() - t0, 2)
    return stats
