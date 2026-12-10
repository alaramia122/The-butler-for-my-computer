"""Tool handlers — thin wrappers over the deterministic core.

The LLM orchestrates; ALL safety decisions (zones, approvals, caps, hashes)
live in the core and are re-checked at execution time.
"""

from __future__ import annotations

import json
import time
from pathlib import Path


def _ok(**kw):
    return json.dumps({"success": True, **kw}, ensure_ascii=False, default=str)


def _err(msg):
    return json.dumps({"success": False, "error": str(msg)}, ensure_ascii=False)


VOL_FIELDS = ("id", "letter", "root", "fs", "media", "role", "capacity",
              "free", "free_target_pct")


def _volumes(conn):
    from .core.volumes import Volume
    return [Volume(**{k: r[k] for k in VOL_FIELDS})
            for r in conn.execute("SELECT * FROM volumes")]


def make_handlers(ctx, data_dir, conn):
    from .core import mapdb, policy_config, reports

    handlers = {}

    def _llm():
        fn = handlers.get("_llm_complete")
        if fn is None:
            raise RuntimeError("ctx.llm недоступен в этом контексте "
                               "(no-agent режим? используйте cron agent-задачи)")
        return fn

    # ------------------------------------------------------------- map/status
    def fs_map_query(params, **kwargs):
        mode = params.get("mode", "stats")
        limit = int(params.get("limit", 20))
        if mode == "digest":
            path = params.get("path")
            if not path:
                return _err("path required for digest")
            return _ok(digest=mapdb.digest(conn, path, limit))
        if mode == "search":
            return _ok(results=mapdb.search(conn, params.get("query", ""), limit))
        return _ok(stats=mapdb.stats(conn))

    def fs_status(params, **kwargs):
        pol = policy_config.load(data_dir)
        return _ok(status=reports.status_text(conn, pol, data_dir))

    def fs_policy(params, **kwargs):
        action = params.get("action", "get")
        if action == "get":
            return _ok(policy=policy_config.load(data_dir))
        if action == "preset":
            try:
                pol = policy_config.apply_preset(data_dir, params.get("preset", "balanced"))
            except (ValueError, FileNotFoundError) as e:
                return _err(e)
            return _ok(policy=pol)
        if action == "set":
            try:
                pol = policy_config.patch_policy(data_dir, params.get("patch") or {})
            except ValueError as e:
                return _err(e)
            return _ok(policy=pol)
        return _err(f"unknown action {action}")

    def fs_plan_show(params, **kwargs):
        return _ok(plans=mapdb.list_plans(conn, params.get("plan_id")))

    # ------------------------------------------------------------- LLM roles
    def fs_classify_pending(params, **kwargs):
        from .core import llm_bridge
        try:
            fn = _llm()
        except RuntimeError as e:
            return _err(e)
        stats = llm_bridge.classify_pending(
            conn, fn, budget=int(params.get("budget", 1500)))
        return _ok(**stats)

    def fs_plan_propose(params, **kwargs):
        from .core import llm_bridge
        try:
            fn = _llm()
        except RuntimeError as e:
            return _err(e)
        pol = policy_config.load(data_dir)
        res = llm_bridge.propose_plan(conn, fn, pol, data_dir,
                                      origin=params.get("origin", "weekly"))
        return _ok(**res)

    def fs_plan_patch(params, **kwargs):
        from .core import llm_bridge
        pid = params.get("plan_id")
        intent = params.get("intent") or {}
        if not pid:
            return _err("plan_id required")
        pol = policy_config.load(data_dir)
        res = llm_bridge.patch_plan(conn, pid, intent, pol)
        return json.dumps({"success": res.get("ok", False), **res}, ensure_ascii=False)

    # ------------------------------------------------------------- approvals
    def fs_approve(params, **kwargs):
        from .core import approvals
        pid = params.get("plan_id", "")
        if pid == "emergency":
            row = conn.execute(
                "SELECT id FROM plans WHERE origin='emergency' AND status='pending' "
                "ORDER BY created_at DESC LIMIT 1").fetchone()
            if row is None:
                return _err("нет активного emergency-плана")
            pid = row["id"]
        pol = policy_config.load(data_dir)
        res = approvals.approve(conn, pid, pol.get("hash", ""),
                                groups=params.get("groups"),
                                cloud_word=bool(params.get("cloud_word")))
        return json.dumps({"success": res["ok"], **res}, ensure_ascii=False)

    def fs_veto(params, **kwargs):
        from .core import approvals
        res = approvals.veto(conn, params.get("plan_id", ""), params.get("reason", ""))
        return json.dumps({"success": res["ok"], **res}, ensure_ascii=False)

    def fs_undo(params, **kwargs):
        from .core import quarantine
        from .core.executor import Executor
        entry_id = params.get("entry_id")
        if entry_id is not None:
            ok, msg = quarantine.restore(conn, int(entry_id))
            return json.dumps({"success": ok, "message": msg}, ensure_ascii=False)
        pid = params.get("plan_id")
        if not pid:
            return _err("plan_id или entry_id required")
        pol = policy_config.load(data_dir)
        ex = Executor(conn, _volumes(conn), data_dir, pol)
        rep = ex.undo(pid)
        conn.execute("UPDATE plans SET status='undone' WHERE id=?", (pid,))
        conn.commit()
        return _ok(**rep)

    # ------------------------------------------------------------- onboarding
    def fs_onboard(params, **kwargs):
        from .core import onboarding
        res = onboarding.advance(data_dir, conn, params.get("answer", ""))
        return _ok(**res)

    # ------------------------------------------------------------- os-tuner
    def os_tuner_tool(params, **kwargs):
        from .core import os_tuner
        from .core.executor import Executor
        action = params.get("action", "list")
        item_id = params.get("item_id")
        if action == "list":
            return _ok(items=os_tuner.list_items(params.get("scope")))
        if not item_id:
            return _err("item_id required")
        if os_tuner.describe(item_id) is None:
            return _err(f"not in allowlist: {item_id}")
        cfg = {}
        cfg_path = Path(data_dir) / "config.json"
        if cfg_path.exists():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        admin_level = int(cfg.get("admin_level", 0))
        if action == "read":
            return _ok(item=item_id, current=os_tuner.read_current(item_id),
                       kfm_conflict=os_tuner.onedrive_kfm_conflict(item_id))
        if action == "script":
            a, b = os_tuner.render_admin_script(item_id, params.get("target", ""),
                                                data_dir)
            return _ok(script=a, rollback=b,
                       note="запустите .ps1 от администратора; затем action=read "
                            "для проверки результата")
        if action == "apply":
            pol = policy_config.load(data_dir)
            ex = Executor(conn, _volumes(conn), data_dir, pol)
            try:
                res = os_tuner.apply(conn, item_id, params.get("target"), data_dir,
                                     admin_level=admin_level, executor=ex)
            except os_tuner.AdminRequired as e:
                return _ok(admin_required=True, script=e.script_path,
                           rollback=e.rollback_path,
                           note="уровень 0: запустите скрипт от администратора")
            except (RuntimeError, ValueError, OSError) as e:
                return _err(e)
            return _ok(**res)
        if action == "rollback":
            try:
                res = os_tuner.rollback(conn, item_id, data_dir, admin_level=admin_level)
            except os_tuner.AdminRequired as e:
                return _ok(admin_required=True, script=e.script_path)
            except (RuntimeError, ValueError, OSError) as e:
                return _err(e)
            return json.dumps({"success": res.get("ok", False), **res},
                              ensure_ascii=False)
        if action in ("grant", "revoke"):
            from admin_helper import protocol
            p = Path(data_dir) / "admin_permissions.json"
            perms = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            if action == "grant":
                perms = protocol.grant(perms, item_id, days=params.get("days"))
            else:
                perms = protocol.revoke(perms, item_id)
            p.write_text(json.dumps(perms, ensure_ascii=False, indent=2),
                         encoding="utf-8")
            return _ok(permissions=perms)
        return _err(f"unknown action {action}")

    # ------------------------------------------------------------- cloud
    def fs_cloud(params, **kwargs):
        from .cloud import ops as cloud_ops, tokens
        action = params.get("action", "status")
        service = params.get("service", "")
        if action == "status":
            connected = [s for s in ("onedrive", "gdrive", "yadisk")
                         if tokens.load(data_dir, s)]
            counts = {r["service"]: r["c"] for r in conn.execute(
                "SELECT service, COUNT(*) c FROM cloud_items GROUP BY service")}
            return _ok(connected=connected, items=counts)
        if service not in ("onedrive", "gdrive", "yadisk"):
            return _err("service: onedrive | gdrive | yadisk")
        if action == "connect_start":
            from .cloud.onedrive import OneDriveAdapter
            cid = params.get("client_id")
            if service != "onedrive" or not cid:
                return _err("connect_start: OneDrive + client_id "
                            "(Azure app, public client)")
            ad = OneDriveAdapter({})
            try:
                res = ad.device_code_start(cid)
            except Exception as e:
                return _err(e)
            pending = {"service": service, "client_id": cid,
                       "device_code": res["device_code"], "ts": time.time()}
            (Path(data_dir) / "cloud_pending.json").write_text(
                json.dumps(pending), encoding="utf-8")
            return _ok(verification_uri=res.get("verification_uri"),
                       user_code=res.get("user_code"),
                       message=f"Откройте {res.get('verification_uri')} и введите "
                               f"код {res.get('user_code')}, затем connect_poll")
        if action == "connect_poll":
            from .cloud.onedrive import OneDriveAdapter
            p = Path(data_dir) / "cloud_pending.json"
            if not p.exists():
                return _err("нет ожидающего подключения (connect_start)")
            pending = json.loads(p.read_text(encoding="utf-8"))
            ad = OneDriveAdapter({})
            try:
                tok = ad.device_code_poll(pending["client_id"], pending["device_code"])
            except Exception as e:
                return _ok(pending=True, message=f"ещё не подтверждено: {e}")
            tok["client_id"] = pending["client_id"]
            tokens.save(data_dir, "onedrive", tok)
            p.unlink()
            return _ok(connected="onedrive")
        if action == "connect_token":
            at = params.get("access_token")
            if not at:
                return _err("access_token required (gdrive: scripts/gdrive_auth.py; "
                            "yadisk: OAuth-приложение с правами Диска)")
            tokens.save(data_dir, service, {"access_token": at})
            return _ok(connected=service)
        if action == "disconnect":
            tokens.delete(data_dir, service)
            return _ok(disconnected=service)
        try:
            adapter = cloud_ops.get_adapter(service, data_dir)
        except ValueError as e:
            return _err(e)
        if action == "sync":
            n = cloud_ops.sync_inventory(conn, adapter)
            return _ok(synced=n)
        if action == "plan":
            candidates = params.get("candidates") or []
            plan = cloud_ops.build_plan(conn, service, candidates,
                                        params.get("rationale") or {})
            if plan is None:
                return _ok(plan_id=None, message="нет кандидатов")
            return _ok(plan_id=plan["id"], message=reports.plan_message(plan))
        if action == "execute":
            pid = params.get("plan_id")
            if not pid:
                return _err("plan_id required")
            res = cloud_ops.execute_plan(conn, pid, data_dir)
            return json.dumps({"success": res.get("ok", False), **res},
                              ensure_ascii=False)
        return _err(f"unknown action {action}")

    handlers.update({
        "fs_map_query": fs_map_query,
        "fs_status": fs_status,
        "fs_policy": fs_policy,
        "fs_plan_show": fs_plan_show,
        "fs_classify_pending": fs_classify_pending,
        "fs_plan_propose": fs_plan_propose,
        "fs_plan_patch": fs_plan_patch,
        "fs_approve": fs_approve,
        "fs_veto": fs_veto,
        "fs_undo": fs_undo,
        "fs_onboard": fs_onboard,
        "os_tuner": os_tuner_tool,
        "fs_cloud": fs_cloud,
    })
    return handlers
