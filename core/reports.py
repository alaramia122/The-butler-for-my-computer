"""Template reports — 0 tokens. Russian primary; English mirrors for key texts."""

from __future__ import annotations

import time


def _gb(n):
    return f"{n / (1 << 30):.1f} ГБ"


def status_text(conn, policy, data_dir=None) -> str:
    from . import mapdb
    st = mapdb.stats(conn)
    lines = [f"🗂 Карта: {st['nodes']} узлов, {_gb(st['bytes'])} "
             f"({st['semantic_coverage']} с семантикой)"]
    for v in conn.execute("SELECT * FROM volumes ORDER BY letter"):
        pct = (v["free"] / v["capacity"] * 100) if v["capacity"] else 0
        flag = "⚠️" if pct < v["free_target_pct"] else "✅"
        lines.append(f"{flag} {v['letter'] or v['root']} [{v['role']}/{v['media']}] "
                     f"свободно {_gb(v['free'])} ({pct:.0f}%, цель {v['free_target_pct']:.0f}%)")
    q = conn.execute("SELECT COUNT(*) c, COALESCE(SUM(bytes),0) b FROM auto_log "
                     "WHERE restored=0").fetchone()
    lines.append(f"🗑 Корзина: {q['c']} файлов, {_gb(q['b'])}")
    pending = conn.execute("SELECT COUNT(*) c FROM plans WHERE status='pending'").fetchone()["c"]
    lines.append(f"📋 Планов на согласовании: {pending}")
    lines.append(f"⚙️ Политика: {policy.get('preset', '?')} v{policy.get('version')} "
                 f"({policy.get('hash')}), kill_switch={policy.get('kill_switch')}")
    u = mapdb.usage_today(conn)
    lines.append(f"🪙 Токены за сутки: {u['tokens_in'] + u['tokens_out']} "
                 f"({u['calls']} вызовов)")
    return "\n".join(lines)


def scan_summary(stats: dict) -> str:
    return (f"🔍 Скан: {stats.get('files', 0)} файлов, {stats.get('dirs', 0)} папок "
            f"за {stats.get('seconds', '?')} с; новых {stats.get('new', 0)}, "
            f"изменённых {stats.get('changed', 0)}, в LLM-очередь {stats.get('llm_queue', 0)}, "
            f"ошибок {stats.get('errors', 0)}")


def auto_summary(summary: dict) -> str:
    if not summary.get("plan_id"):
        return "🤖 AUTO: нет действий, прошедших guards и лимиты."
    parts = ", ".join(f"{k}: {v}" for k, v in summary["classes"].items())
    return (f"🤖 AUTO-план {summary['plan_id']}: {summary['ops']} операций, "
            f"{_gb(summary['bytes'])} ({parts}). Исполнение после "
            f"{time.strftime('%d.%m %H:%M', time.localtime(summary['not_before']))} "
            f"— окно veto: «veto {summary['plan_id']}»")


def plan_message(plan: dict) -> str:
    ops = plan.get("ops", [])
    groups = {}
    for op in ops:
        g = op.get("group", "g?")
        groups.setdefault(g, {"n": 0, "b": 0})
        groups[g]["n"] += 1
        groups[g]["b"] += op.get("size", 0)
    cloud = " ☁️ ОБЛАЧНЫЙ — затронет все устройства!" if plan.get("origin") == "cloud" else ""
    lines = [f"🧹 План {plan['id']} (hash {plan.get('hash', '?')}){cloud} · "
             f"{len(groups)} групп · {len(ops)} операций"]
    for g, info in groups.items():
        why = (plan.get("rationale") or {}).get(g, "")
        lines.append(f"{g}: {info['n']} файлов, {_gb(info['b'])} — {why}")
    word = "approve cloud" if plan.get("origin") == "cloud" else "approve"
    lines.append(f"Ответьте: «{word} {plan['id']}» · «approve {plan['id']} g1 g3» · "
                 f"«why {plan['id']} g1» · «veto {plan['id']}»")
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
        (time.time() - 86400,)).fetchone()
    u = mapdb.usage_today(conn)
    return "\n".join([
        "🌙 Вечерний отчёт Дворецкого",
        f"Карта: {st['nodes']} узлов ({_gb(st['bytes'])})",
        f"AUTO за сутки: {auto['c']} действий, {_gb(auto['b'])}",
        f"Токены за сутки: {u['tokens_in'] + u['tokens_out']} ({u['calls']} вызовов)",
        status_text(conn, policy),
    ])


def emergency_message(conn, vol_letter, free, capacity) -> str:
    q = conn.execute("SELECT COALESCE(SUM(bytes),0) b FROM auto_log "
                     "WHERE restored=0 AND undo_until < ?", (time.time(),)).fetchone()["b"]
    return "\n".join([
        f"🚨 {vol_letter}: свободно {_gb(free)} из {_gb(capacity)} — критично.",
        "Быстрые кандидаты (по согласованию):",
        f"1) Просроченная корзина: {_gb(q)} — «approve emergency» очистит по retention",
        "2) Перенос Downloads на data-том (redirect + move)",
        "3) Гибернация/DISM — admin-скрипты (уровень 0)",
        "Ответьте «approve emergency» для п.1 или опишите, что сделать.",
    ])
