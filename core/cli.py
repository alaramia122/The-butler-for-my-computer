"""No-agent CLI entry points (cron scripts call these). 0 LLM tokens."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def dispatch(sub: str, data_dir, conn) -> int:
    from . import mapdb, policy_config, reports, scanner, volumes

    pol = policy_config.load(data_dir)
    vols = [volumes.Volume(**{k: r[k] for k in
              ("id", "letter", "root", "fs", "media", "role", "capacity", "free",
               "free_target_pct")})
            for r in conn.execute("SELECT * FROM volumes")]

    if sub == "status":
        print(reports.status_text(conn, pol, data_dir))
    elif sub == "scan":
        if not vols:
            print("Диски не настроены. Запустите мастер: hermes fs-butler setup")
            return 1
        total = {}
        for v in vols:
            if v.role == "exclude":
                continue
            st = scanner.scan(v.root, conn, vols)
            for k, n in st.items():
                if isinstance(n, (int, float)):
                    total[k] = total.get(k, 0) + n
            mapdb.upsert_volume(conn, {**v.as_dict(),
                                       "free": __import__("shutil").disk_usage(v.root).free})
        print(reports.scan_summary(total or {"files": 0, "dirs": 0, "new": 0,
                                             "changed": 0, "llm_queue": 0,
                                             "errors": 0, "seconds": 0}))
    elif sub == "report":
        print(reports.daily_report(conn, pol))
    elif sub == "setup":
        from . import onboarding
        print(onboarding.render_step("welcome", {}))
        print("\nSTUB: полный мастер — фаза 0 интеграции на целевой машине (CLAUDE.md).")
    elif sub == "install-cron":
        tpl = Path(__file__).parent.parent / "cron" / "jobs.template.json"
        jobs = json.loads(tpl.read_text(encoding="utf-8"))["jobs"]
        print("# Выполните в интерактивной сессии Hermes (cron-сессии не создают задачи):")
        plugin_dir = Path(__file__).parent.parent
        for j in jobs:
            cmd = (j["create_command"].replace("{{PYTHON}}", sys.executable)
                   .replace("{{PLUGIN_DIR}}", str(plugin_dir)))
            print(cmd)
    else:
        print(f"unknown subcommand {sub}")
        return 1
    return 0
