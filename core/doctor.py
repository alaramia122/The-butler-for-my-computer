"""doctor — self-check for the target machine (browser-only users run this).

Verifies environment, storage, policy invariants, Windows integration points
and prints exact fix commands. Exit code 0 = all critical checks pass.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path


def run(data_dir, conn) -> int:
    from . import mapdb, policy_config, sleepwatch

    ok_all = True
    lines = []

    def check(name, ok, detail="", critical=True, fix=""):
        nonlocal ok_all
        icon = "✅" if ok else ("❌" if critical else "⚠️")
        if not ok and critical:
            ok_all = False
        line = f"{icon} {name}" + (f" — {detail}" if detail else "")
        if not ok and fix:
            line += f"\n   → {fix}"
        lines.append(line)

    check("Python >= 3.10", sys.version_info >= (3, 10), sys.version.split()[0])
    check("Платформа", True,
          f"{sys.platform} ({'целевая Windows' if sys.platform == 'win32' else 'dev-режим'})",
          critical=False)

    # storage
    try:
        probe = Path(data_dir) / ".doctor_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        check("Каталог данных writable", True, str(data_dir))
    except OSError as e:
        check("Каталог данных writable", False, str(e))
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    check("SQLite WAL", str(mode).lower() == "wal", str(mode))
    st = mapdb.stats(conn)
    check("Карта", True, f"{st['nodes']} узлов", critical=False)

    # policy invariants
    pol = policy_config.load(data_dir)
    errs = policy_config.validate(pol)
    check("Политика валидна", not errs, "; ".join(errs) or f"v{pol.get('version')}",
          fix="hermes fs-butler setup (шаг политики) или /policy preset balanced")
    vols = conn.execute("SELECT COUNT(*) c FROM volumes WHERE role != 'exclude'").fetchone()["c"]
    check("Диски настроены", vols > 0, f"{vols} активных томов", critical=False,
          fix="hermes fs-butler setup")

    hours = sleepwatch.load_active_hours(data_dir)
    check("Активные часы", True, f"{hours['from']}:00–{hours['to']}:00 "
          f"({hours.get('source')})", critical=False)

    # Windows integration points
    if sys.platform == "win32":
        try:
            import winreg  # noqa: F401
            check("winreg", True)
        except ImportError as e:
            check("winreg", False, str(e))
        ps = shutil.which("powershell")
        check("PowerShell", bool(ps), ps or "не найден",
              fix="установите PowerShell 5.1+ (встроен в Windows 10)")
        if ps:
            import subprocess
            try:
                r = subprocess.run([ps, "-NoProfile", "-Command",
                                    "(Get-Volume | Measure-Object).Count"],
                                   capture_output=True, text=True, timeout=60)
                check("Get-Volume доступен", r.returncode == 0,
                      (r.stdout or r.stderr).strip()[:80])
            except (OSError, subprocess.TimeoutExpired) as e:
                check("Get-Volume доступен", False, str(e))
        try:
            import ctypes
            check("ctypes/DPAPI", hasattr(ctypes, "windll"))
        except ImportError as e:
            check("ctypes/DPAPI", False, str(e))
        from . import os_tuner
        for kf in ("known_folder.Downloads", "known_folder.Documents"):
            cur = os_tuner.read_current(kf)
            kfm = os_tuner.onedrive_kfm_conflict(kf)
            check(f"{kf}", True, f"{cur}" + (" ⚠️ OneDrive KFM активен" if kfm else ""),
                  critical=False)
        from . import volumes
        roots = volumes.detect_cloud_roots()
        check("Облачные корни", True, ", ".join(roots) or "не найдены", critical=False)
        lp = os_tuner.read_current("long_paths.enable")
        check("Long paths", bool(lp), "включены" if lp else "выключены",
              critical=False, fix="os_tuner: long_paths.enable (admin-скрипт)")
    else:
        check("Windows-слой", True, "пропущен (не Windows) — проверяется на целевой ПК",
              critical=False)

    # quarantine writability
    from . import quarantine
    from .volumes import Volume
    vlist = [Volume(**{k: r[k] for k in
             ("id", "letter", "root", "fs", "media", "role", "capacity", "free",
              "free_target_pct")}) for r in conn.execute("SELECT * FROM volumes")]
    qroot = quarantine.quarantine_root_for(vlist[0] if vlist else None, vlist, data_dir)
    try:
        Path(qroot).mkdir(parents=True, exist_ok=True)
        check("Корзина writable", True, qroot)
    except OSError as e:
        check("Корзина writable", False, str(e))

    # cron guidance (cannot query hermes from a no-agent process)
    lines.append("ℹ️ Cron: hermes cron list — задачи butler-* должны быть активны "
                 "(shipped приходят paused: hermes cron resume butler-classify-queue "
                 "butler-weekly-plan)")
    lines.append("ℹ️ Telegram: напишите боту /start; отчёты приходят в origin-чат")

    print("\n".join(lines))
    print("🩺 Итог: " + ("всё критичное в порядке ✅" if ok_all else "есть проблемы ❌"))
    return 0 if ok_all else 1
