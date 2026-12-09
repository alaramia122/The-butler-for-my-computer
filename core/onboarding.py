"""Onboarding wizard (§17.1) — templates + deterministic steps, ~0 tokens.

Phase 0: step definitions, disk-role cards (the semi-automatic part the user
asked for), state persistence. Telegram flow wiring = integration phase.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

STEPS = ["welcome", "language", "models", "telegram", "disks", "scope",
         "policy", "active_hours", "admin", "cloud", "start"]


def state_path(data_dir):
    return Path(data_dir) / "onboarding.json"


def load_state(data_dir):
    p = state_path(data_dir)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"step": "welcome"}


def save_state(data_dir, state):
    state_path(data_dir).write_text(json.dumps(state, ensure_ascii=False, indent=2),
                                    encoding="utf-8")


def disk_cards(vols) -> str:
    """Semi-automatic role proposal: human confirms or corrects in one message."""
    from .volumes import propose_role
    lines = ["💽 Найдено дисков: %d" % len(vols)]
    for v in vols:
        try:
            top = sorted(os.listdir(v.root))[:8]
        except OSError:
            top = []
        role = propose_role(v, top)
        gb = lambda n: f"{n / (1 << 30):.0f} ГБ"
        lines.append(
            f"{v.letter or v.root} {v.media} {gb(v.capacity)} "
            f"(свободно {gb(v.free)}) — {', '.join(top[:5]) or 'пусто'} "
            f"→ роль: {role.upper()} ✅?")
    lines.append("Ответьте «да» или поправьте, например: «D данные, E архив, F исключить»")
    return "\n".join(lines)


def render_step(step: str, data: dict) -> str:
    if step == "welcome":
        return ("👋 Я Дворецкий файловой системы. Наведу порядок: семантическая карта, "
                "планы с вашим согласованием, безопасное исполнение.\n"
                "Настройка займёт ~5 минут: модели → Telegram → диски → политика → часы.")
    if step == "disks":
        return disk_cards(data.get("vols", []))
    if step == "policy":
        return ("⚙️ Standing Policy — что агент делает сам (всё через корзину, undo 30 дней):\n"
                "1) Консервативный: дубликаты + пустые папки\n"
                "2) Сбалансированный: + мусор, загрузки старше 90 дней\n"
                "3) Активный: + загрузки 60 дней, temp\n"
                "Выберите 1/2/3. Потом всё настраивается: /policy или чат.")
    if step == "active_hours":
        return ("🌙 Когда ПК обычно включён? Ночью ничего не запускаю и не буду ПК "
                "(спальня). Дефолт: 08:00–23:00, скан 10:00 с catch-up при пробуждении. "
                "Подходит? Напишите свои часы, если нет.")
    texts = {
        "language": "Язык / Language: ru / en?",
        "models": ("🧠 Модели: оркестратор (нужны функции) → GigaChat Pro; классификатор "
                   "(дешёвая) → Lite; архитектор (сильная) → Max/Ultra. Подтвердите или "
                   "назначьте свои."),
        "telegram": ("🤖 Создайте бота: @BotFather → /newbot → имя → пришлите мне token. "
                     "Затем напишите боту /start — я запомню ваш chat id (бот отвечает только вам)."),
        "scope": "Области: по умолчанию все диски кроме исключённых. Системные папки каталогизируются мелко и не трогаются. Что-то исключить?",
        "admin": ("🔐 Админ-операции: уровень 0 — я готовлю .ps1 с rollback, вы запускаете "
                  "от администратора. Позже можно включить helper (уровень 1–2). Пока — уровень 0."),
        "cloud": ("☁️ Облака (опционально): OneDrive/Google Drive/Я.Диск. Синх-папки защищены "
                  "от локальных удалений сразу. Подключить API сейчас или позже?"),
        "start": "🚀 Готово! Запускаю первый скан (фон, 0 токенов). Прогресс — в отчётах. Команды: /butler /policy /auto off",
    }
    return texts.get(step, f"STUB step {step}")
