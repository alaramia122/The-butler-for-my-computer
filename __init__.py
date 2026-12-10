"""fs-butler v1.0.0 — semantic filesystem steward for Hermes Agent.

Full loop: semantic map (SQLite, never in LLM context) -> deterministic AUTO
under standing policy -> architect plans with hash-bound approvals ->
transactional executor (copy-verify-trash, undo) -> template reports.
Windows layer (long paths, placeholders, ADS, locks), os-tuner allowlist,
admin-helper trust ladder, cloud API plane (OneDrive/GDrive/Yandex).

register(ctx) is the Hermes plugin entry point.
"""

from __future__ import annotations

import json
from pathlib import Path


def _data_dir(ctx) -> Path:
    """Resolve the plugin's durable data directory.

    TODO(integration): verify the exact ctx API on the installed Hermes
    (docs mention plugin_data_dir()/plugin_db()). Fallback keeps us working
    regardless; state lives in one sqlite file + json manifests.
    """
    fn = getattr(ctx, "plugin_data_dir", None)
    if callable(fn):
        try:
            return Path(fn())
        except Exception:
            pass
    d = Path.home() / ".hermes" / "plugin-data" / "fs-butler"
    d.mkdir(parents=True, exist_ok=True)
    return d


def register(ctx):
    from . import schemas, tools
    from .core import mapdb, policy_config

    data_dir = _data_dir(ctx)
    (data_dir / "quarantine").mkdir(parents=True, exist_ok=True)
    conn = mapdb.connect(data_dir / "map.db")
    policy_config.ensure_policy(data_dir)

    handlers = tools.make_handlers(ctx, data_dir, conn)

    # --- tools -------------------------------------------------------------
    for name in schemas.TOOL_SCHEMAS:
        ctx.register_tool(
            name=name,
            toolset="fs_butler",
            schema=schemas.TOOL_SCHEMAS[name],
            handler=handlers[name],
        )

    # --- safety hook (echelon 3) -------------------------------------------
    def guard(tool_name, args, **kwargs):
        """Veto built-in file tools aimed at PROTECTED paths.

        Phase 0: applies when the calling agent is 'butler' (if detectable),
        or when butler.guard_all_agents is enabled in plugin config.
        TODO(integration): confirm which kwargs identify the agent/session.
        Fails closed on timeout per Hermes hook semantics.
        """
        try:
            from .core import policy

            cfg = policy_config.load(data_dir)
            agent = kwargs.get("agent_name") or kwargs.get("profile") or ""
            guard_all = bool(cfg.get("guard_all_agents", False))
            if not guard_all and agent and agent != "butler":
                return None
            if tool_name not in ("write_file", "patch", "terminal"):
                return None
            blob = json.dumps(args, ensure_ascii=False, default=str)
            zone, reason = policy.classify_text_paths(blob)
            if zone == policy.PROTECTED:
                return {"block": True,
                        "reason": f"fs-butler guard: PROTECTED target ({reason})"}
        except Exception:
            return None  # guard must never break unrelated tool calls
        return None

    ctx.register_hook("pre_tool_call", guard)

    # --- slash commands ------------------------------------------------------
    def cmd_butler(*a, **kw):
        return handlers["fs_status"]({})

    def cmd_policy(*a, **kw):
        return handlers["fs_policy"]({"action": "get"})

    def cmd_auto(*a, **kw):
        text = (a[0] if a else "").strip().lower()
        if text in ("off", "on"):
            return handlers["fs_policy"]({"action": "set", "patch": {"kill_switch": text == "off"}})
        return handlers["fs_policy"]({"action": "get"})

    def cmd_setup(*a, **kw):
        return handlers["fs_onboard"]({"answer": " ".join(str(x) for x in a)})

    def cmd_doctor(*a, **kw):
        import io
        import contextlib
        from .core import doctor
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            doctor.run(data_dir, conn)
        return buf.getvalue()

    ctx.register_command("butler", cmd_butler, "Filesystem steward status")
    ctx.register_command("policy", cmd_policy, "Show standing policy")
    ctx.register_command("auto", cmd_auto, "AUTO zone on/off (kill switch)")
    ctx.register_command("setup", cmd_setup, "Run the onboarding wizard")
    ctx.register_command("doctor", cmd_doctor, "Self-check on this machine")

    # --- bundled skills ------------------------------------------------------
    skills_dir = Path(__file__).parent / "skills"
    for skill in ("fs-steward", "fs-approval-dialog", "os-tuner-dialog", "fs-incident"):
        p = skills_dir / skill / "SKILL.md"
        if p.exists():
            try:
                ctx.register_skill(skill, str(p))
            except TypeError:
                ctx.register_skill(name=skill, path=str(p))

    # --- CLI: hermes fs-butler <subcommand> ----------------------------------
    def cli_setup(parser):
        sub = parser.add_subparsers(dest="subcommand")
        sub.add_parser("setup", help="Run the onboarding wizard")
        sub.add_parser("scan", help="Run incremental scan now (no LLM)")
        sub.add_parser("status", help="Show map/volume/policy status")
        sub.add_parser("report", help="Render daily report")
        sub.add_parser("doctor", help="Self-check this machine")
        sub.add_parser("install-cron", help="Print cron create commands")
        g = sub.add_parser("admin-install", help="Generate helper install scripts")
        g = sub.add_parser("admin-grant", help="Grant a helper standing permission")
        g.add_argument("item_id")
        g.add_argument("--days", type=float, default=None)
        g = sub.add_parser("admin-revoke", help="Revoke a helper permission")
        g.add_argument("item_id")

    def cli_handler(args):
        from .core import cli

        extra = [getattr(args, "item_id", None)]
        if getattr(args, "days", None) is not None:
            extra.append(str(args.days))
        return cli.dispatch(getattr(args, "subcommand", None) or "status",
                            data_dir, conn, args=[x for x in extra if x])

    try:
        ctx.register_cli_command("fs-butler", "Filesystem steward", cli_setup, cli_handler)
    except Exception:
        pass  # older Hermes without plugin CLI commands: tools still work

    # --- LLM bridge wiring -----------------------------------------------------
    llm = getattr(ctx, "llm", None)
    if llm is not None:
        def _complete(prompt=None, **kw):
            return llm.complete(prompt=prompt, **kw)
        handlers["_llm_complete"] = _complete

    return conn  # host/tests may close it explicitly (Windows file locks)
