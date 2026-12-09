"""Tool handlers — thin wrappers over the deterministic core."""

from __future__ import annotations

import json


def _ok(**kw):
    return json.dumps({"success": True, **kw}, ensure_ascii=False, default=str)


def _err(msg):
    return json.dumps({"success": False, "error": msg}, ensure_ascii=False)


def make_handlers(ctx, data_dir, conn):
    from .core import mapdb, policy_config, reports

    def fs_map_query(params, **kwargs):
        mode = params.get("mode", "stats")
        limit = int(params.get("limit", 20))
        if mode == "digest":
            path = params.get("path")
            if not path:
                return _err("path required for digest")
            return _ok(digest=mapdb.digest(conn, path, limit))
        if mode == "search":
            q = params.get("query", "")
            return _ok(results=mapdb.search(conn, q, limit))
        return _ok(stats=mapdb.stats(conn))

    def fs_status(params, **kwargs):
        pol = policy_config.load(data_dir)
        return _ok(status=reports.status_text(conn, pol, data_dir))

    def fs_policy(params, **kwargs):
        action = params.get("action", "get")
        if action == "get":
            return _ok(policy=policy_config.load(data_dir))
        if action == "preset":
            name = params.get("preset", "balanced")
            try:
                pol = policy_config.apply_preset(data_dir, name)
            except (ValueError, FileNotFoundError) as e:
                return _err(str(e))
            return _ok(policy=pol)
        if action == "set":
            try:
                pol = policy_config.patch_policy(data_dir, params.get("patch") or {})
            except ValueError as e:
                return _err(str(e))
            return _ok(policy=pol)
        return _err(f"unknown action {action}")

    def fs_plan_show(params, **kwargs):
        pid = params.get("plan_id")
        plans = mapdb.list_plans(conn, pid)
        return _ok(plans=plans)

    return {
        "fs_map_query": fs_map_query,
        "fs_status": fs_status,
        "fs_policy": fs_policy,
        "fs_plan_show": fs_plan_show,
    }
