"""Template reports — 0 tokens. ru/en (i18n phase: extend dicts)."""

from __future__ import annotations

import os


def _gb(n):
    return f"{n / (1 << 30):.1f} ГБ"


def status_text(conn, policy, data_dir) -> str:
    from . import mapdb
    st = mapdb.stats(conn)
    lines = ["🗂 Карта: {nodes} узлов, {bytes} ({sem} с семантикой)".format(
        nodes=st["nodes"], bytes=_gb(st["bytes"]), sem=st["semantic_coverage"])]
    for v in conn.execute("SELECT * FROM volumes ORDER BY letter"):
        pct = (v["free"] / v["capacity"] * 100) if v["capacity"] else 0
        flag = "⚠️" if pct < v["free_target_pct"] else "✅"
        lines.append(f"{flag} {v['letter'] or v['root']} [{v['role']}/{v['media']}] "
                     f"свободно {_gb(v['free'])} ({pct:.0f}%, цель {v['free_target_pct']:.0f}%)")
    q = conn.execute("SELECT COUNT(*) c, COALESCE(SUM(bytes),0) b FROM auto_log WHERE restored=0").fetchone()
    lines.append(f"🗑 Корзина: {q['c']} файлов, {_gb(q['b'])}")
    pending = conn.execute("SELECT COUNT(*) c FROM plans WHERE status='pending'").fetchone()["c"]
    lines.append(f"📋 Планов на согласовании: {pending}")
    lines.append(f"⚙️ Политика: {policy.get('preset', '?')} v{policy.get('version')} "
                 f"({policy.get('hash')}), kill_switch={policy.get('kill_switch')}")
    return "\n".join(lines)


def scan_summary(stats: dict) -> str:
    return (f"🔍 Скан: {stats['files']} файлов, {stats['dirs']} папок за {stats.get('seconds', '?')} с; "
            f"новых {stats['new']}, изменённых {stats['changed']}, "
            f"в LLM-очередь {stats['llm_queue']}, ошибок {stats['errors']}")


def plan_message(plan: dict) -> str:
    ops = plan.get("ops", [])
    groups = {}
    for op in ops:
        g = op.get("group", "g?")
        groups.setdefault(g, {"n": 0, "b": 0})
        groups[g]["n"] += 1
        groups[g]["b"] += op.get("size", 0)
    lines = [f"🧹 План {plan['id']} · {len(groups)} групп · {len(ops)} операций"]
    for g, info in groups.items():
        why = (plan.get("rationale") or {}).get(g, "")
        lines.append(f"{g}: {info['n']} файлов, {_gb(info['b'])} — {why}")
    lines.append(f"Ответьте: «approve {plan['id']}» · «why {plan['id']} g1» · «veto {plan['id']}»")
    return "\n".join(lines)


def alert_space(letter, free, capacity, critical=False) -> str:
    pct = free / capacity * 100 if capacity else 0
    icon = "🚨" if critical else "⚠️"
    return (f"{icon} Диск {letter}: свободно {_gb(free)} ({pct:.0f}%). "
            + ("Критично! Emergency-план готов к согласованию." if critical
               else "Ниже целевого порога."))


def daily_report(conn, policy) -> str:
    from . import mapdb
    st = mapdb.stats(conn)
    auto = conn.execute(
        "SELECT COUNT(*) c, COALESCE(SUM(bytes),0) b FROM auto_log WHERE ts > ?",
        (__import__("time").time() - 86400,)).fetchone()
    return "\n".join([
        "🌙 Вечерний отчёт Дворецкого",
        f"Карта: {st['nodes']} узлов ({_gb(st['bytes'])})",
        f"AUTO за сутки: {auto['c']} действий, {_gb(auto['b'])}",
        status_text(conn, policy, None),
    ])
