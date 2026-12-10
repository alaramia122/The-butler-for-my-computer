"""Standalone entry for no-agent cron scripts: python run.py <sub> [args].

Loads the plugin package from its own directory (name has a hyphen, so we
register it as 'fs_butler' manually). No Hermes import needed for scan/watch/
execute/report/backup — that is the point of no-agent mode (0 tokens).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _load_package():
    if "fs_butler" in sys.modules:
        return sys.modules["fs_butler"]
    spec = importlib.util.spec_from_file_location(
        "fs_butler", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fs_butler"] = mod
    spec.loader.exec_module(mod)
    return mod


def main():
    # Windows pipes default to the ANSI code page — Russian/emoji output would
    # crash no-agent cron jobs. Force UTF-8 on our streams (product fix).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    _load_package()
    from fs_butler.core import mapdb, policy_config

    data_dir = Path.home() / ".hermes" / "plugin-data" / "fs-butler"
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = mapdb.connect(data_dir / "map.db")
    policy_config.ensure_policy(data_dir)

    sub = sys.argv[1] if len(sys.argv) > 1 else "status"
    if sub in ("watch", "auto", "execute", "backup", "retention"):
        from fs_butler.core import jobs
        return jobs.run(sub, data_dir, conn)
    from fs_butler.core import cli
    return cli.dispatch(sub, data_dir, conn, args=sys.argv[2:])


if __name__ == "__main__":
    sys.exit(main())
