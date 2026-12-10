"""No-agent CLI entry points (cron scripts call these). 0 LLM tokens."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path


def dispatch(sub: str, data_dir, conn, args=None) -> int:
    from . import mapdb, policy_config, reports, scanner, volumes

    args = args or []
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
                                       "free": shutil.disk_usage(v.root).free})
        print(reports.scan_summary(total or {"files": 0, "dirs": 0, "new": 0,
                                             "changed": 0, "llm_queue": 0,
                                             "errors": 0, "seconds": 0}))
    elif sub == "report":
        print(reports.daily_report(conn, pol))
    elif sub == "doctor":
        from . import doctor
        return doctor.run(data_dir, conn)
    elif sub == "setup":
        from . import onboarding
        if not sys.stdin.isatty():
            print(onboarding.render_step("welcome", {}))
            print("\nИнтерактивный мастер: запустите в терминале "
                  "(hermes fs-butler setup) или /setup в чате.")
            return 0
        state = onboarding.load_state(data_dir)
        if state.get("done"):
            print("Мастер уже завершён. Повторный запуск сбросит прогресс? (да/нет)")
            if input("> ").strip().casefold() not in ("да", "yes"):
                return 0
            onboarding.save_state(data_dir, {"step": "welcome"})
        res = onboarding.advance(data_dir, conn, "")
        print(res["reply"])
        while not res["done"]:
            try:
                answer = input("> ")
            except EOFError:
                break
            res = onboarding.advance(data_dir, conn, answer)
            print(res["reply"])
    elif sub == "install-cron":
        tpl = Path(__file__).parent.parent / "cron" / "jobs.template.json"
        jobs = json.loads(tpl.read_text(encoding="utf-8"))["jobs"]
        print("# Выполните в интерактивной сессии Hermes (cron-сессии не создают задачи):")
        plugin_dir = Path(__file__).parent.parent
        for j in jobs:
            cmd = (j["create_command"].replace("{{PYTHON}}", sys.executable)
                   .replace("{{PLUGIN_DIR}}", str(plugin_dir)))
            print(cmd)
        print("# shipped agent-задачи приходят paused — включите:")
        print("hermes cron resume butler-classify-queue butler-weekly-plan")
    elif sub == "admin-install":
        from admin_helper import install
        plugin_dir = str(Path(__file__).parent.parent)
        a, b = install.render_install(plugin_dir, sys.executable, str(data_dir))
        print(f"Установщик: {a}\nУдаление: {b}\n"
              "Запустите install_helper.ps1 В PowerShell ОТ АДМИНИСТРОРА (один раз).\n"
              "Затем выдавайте разрешения поэлементно: "
              "hermes fs-butler admin-grant <item_id> [--days N]")
    elif sub in ("admin-grant", "admin-revoke"):
        from admin_helper import protocol
        if not args:
            print("usage: admin-grant <item_id> [days] | admin-revoke <item_id>")
            return 1
        p = Path(data_dir) / "admin_permissions.json"
        perms = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        try:
            if sub == "admin-grant":
                days = float(args[1]) if len(args) > 1 else None
                perms = protocol.grant(perms, args[0], days=days)
            else:
                perms = protocol.revoke(perms, args[0])
        except ValueError as e:
            print(f"❌ {e}")
            return 1
        p.write_text(json.dumps(perms, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"✅ {sub}: {args[0]}")
    else:
        print(f"unknown subcommand {sub}")
        return 1
    return 0
