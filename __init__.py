"""fs-butler — semantic filesystem steward for Hermes Agent.

Phase 0 scaffold: working core (map, policy, scanner, cascade, executor,
quarantine, policy presets, reports) + plugin wiring. Windows-specific and
LLM/cloud/onboarding integrations are marked STUB and completed on the target
machine (see CLAUDE.md).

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

    ctx.register_command("butler", cmd_butler, "Filesystem steward status")
    ctx.register_command("policy", cmd_policy, "Show standing policy")
    ctx.register_command("auto", cmd_auto, "AUTO zone on/off (kill switch)")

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
        sub.add_parser("install-cron", help="Create cron jobs A-F via hermes cron CLI")

    def cli_handler(args):
        from .core import cli

        return cli.dispatch(getattr(args, "subcommand", None) or "status",
                            data_dir, conn)

    try:
        ctx.register_cli_command("fs-butler", "Filesystem steward", cli_setup, cli_handler)
    except Exception:
        pass  # older Hermes without plugin CLI commands: tools still work

    # --- LLM bridge wiring (used by later phases) -----------------------------
    llm = getattr(ctx, "llm", None)
    if llm is not None:
        handlers["_llm_complete"] = lambda **kw: llm.complete(**kw)
