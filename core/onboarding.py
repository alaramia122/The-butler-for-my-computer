"""Onboarding wizard — 9 steps, templates + deterministic parsing (~0 tokens).

The agent (Pro) routes free-text answers into advance(); slash /setup starts.
State persists in onboarding.json; every step is re-runnable.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

STEPS = ["welcome", "language", "models", "telegram", "disks", "scope",
         "policy", "active_hours", "admin", "cloud", "start"]

ROLE_WORDS = {
    "система": "system", "system": "system", "системный": "system",
    "данные": "data", "data": "data", "активные": "data",
    "архив": "archive", "archive": "archive", "медиа": "archive",
    "бэкап": "backup", "бэкапы": "backup", "backup": "backup",
    "исключить": "exclude", "exclude": "exclude", "пропустить": "exclude",
    "облако": "cloud", "cloud": "cloud",
}
TOKEN_RE = re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b")


def state_path(data_dir):
    return Path(data_dir) / "onboarding.json"


def load_state(data_dir):
    p = state_path(data_dir)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"step": "welcome"}


def save_state(data_dir, state):
    state_path(data_dir).write_text(json.dumps(state, ensure_ascii=False, indent=2),
                                    encoding="utf-8")


def load_config(data_dir):
    p = Path(data_dir) / "config.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def save_config(data_dir, cfg):
    p = Path(data_dir) / "config.json"
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(p, 0o600)  # may contain the bot token before gateway setup
    except OSError:
        pass


def disk_cards(vols) -> str:
    from .volumes import propose_role
    lines = [f"💽 Найдено дисков: {len(vols)}"]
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
    lines.append("Ответьте «да» или поправьте: «D данные, E архив, F исключить»")
    return "\n".join(lines)


def parse_roles(answer: str, vols) -> dict:
    """'D данные, E архив, F исключить' -> {volume_id: role}. 'да' -> None."""
    text = answer.strip().casefold()
    if text in ("да", "yes", "ок", "ok", "подтверждаю"):
        return None
    roles = {}
    for part in re.split(r"[,;\n]+", text):
        m = re.match(r"\s*([a-z])\s*[:\-]?\s*(.+)", part)
        if not m:
            continue
        letter, word = m.group(1), m.group(2).strip()
        role = ROLE_WORDS.get(word)
        if role is None:
            for key, val in ROLE_WORDS.items():
                if word.startswith(key):
                    role = val
                    break
        if role:
            for v in vols:
                if (v.letter or "").casefold().rstrip(":") == letter:
                    roles[v.id] = role
    return roles


def parse_hours(answer: str):
    m = re.search(r"(\d{1,2})\s*[-–:]\s*(\d{1,2})", answer)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if 0 <= a < b <= 24:
            return {"from": a, "to": b, "source": "user", "wake_timers": False}
    return None


def render_step(step: str, data: dict) -> str:
    texts = {
        "welcome": ("👋 Я Дворецкий файловой системы. Наведу порядок: семантическая "
                    "карта, планы с вашего согласования, безопасное исполнение.\n"
                    "Настройка ~5 минут: язык → модели → Telegram → диски → политика "
                    "→ часы. Начнём? (любой ответ)"),
        "language": "Язык / Language: ru / en?",
        "models": ("🧠 Модели. Роли: оркестратор (нужны функции) → GigaChat Pro; "
                   "классификатор (дешёвая) → Lite; архитектор (сильная) → Max/Ultra.\n"
                   "«да» — принять этот маппинг, или напишите свой "
                   "(например: «оркестратор Pro, классификатор Lite, архитектор Ultra»)."),
        "telegram": ("🤖 Telegram: @BotFather → /newbot → имя «Дворецкий» → пришлите "
                     "сюда token (вида 123456789:AA...). Затем напишите боту /start — "
                     "я запомню ваш chat id, бот будет отвечать только вам."),
        "disks": None,  # rendered from inventory
        "scope": ("Области: по умолчанию все диски кроме исключённых. Системные папки "
                  "каталогизируются мелко и не трогаются. Что-то исключить? "
                  "(«нет» или список папок/дисков)"),
        "policy": ("⚙️ Standing Policy — что агент делает сам (всё через корзину, "
                   "undo 30 дней, лимиты, отчёты):\n"
                   "1) Консервативный: дубликаты + пустые папки, задержка 48 ч\n"
                   "2) Сбалансированный: + мусор, загрузки старше 90 дней, задержка 24 ч\n"
                   "3) Активный: + загрузки 60 дней, temp, без задержки\n"
                   "Выберите 1/2/3. Потом всё настраивается: /policy или чат."),
        "active_hours": ("🌙 Когда ПК обычно включён? Ночью ничего не запускаю и не "
                         "бужу ПК. Дефолт 08:00–23:00, скан 10:00 с catch-up при "
                         "пробуждении. «да» или свои часы («9-22»)."),
        "admin": ("🔐 Админ-операции: уровень 0 — я готовлю .ps1 с rollback, вы "
                  "запускаете от администратора, я проверяю результат. Позже можно "
                  "включить helper (уровни 1–2). Пока уровень 0. («ок»)"),
        "cloud": ("☁️ Облака (опционально): OneDrive / Google Drive / Яндекс.Диск. "
                  "Синх-папки защищены от локальных удалений сразу. Подключить API "
                  "сейчас или позже? («позже» / название сервиса)"),
        "start": None,  # rendered at finalize
    }
    if step == "disks":
        return disk_cards(data.get("vols", []))
    return texts.get(step, f"Шаг {step}")


def advance(data_dir, conn, answer: str, inventory_fn=None) -> dict:
    """Process one wizard answer. Returns {reply, step, done}.

    inventory_fn injectable for tests; default: Windows inventory on win32,
    generic fallback elsewhere (dev).
    """
    from . import mapdb, policy_config, sleepwatch, volumes

    state = load_state(data_dir)
    step = state.get("step", "welcome")
    cfg = load_config(data_dir)
    ans = (answer or "").strip()
    low = ans.casefold()

    def goto(next_step, reply=None):
        state["step"] = next_step
        save_state(data_dir, state)
        data = {}
        if next_step == "disks":
            inv = inventory_fn or (volumes.inventory_windows
                                   if os.name == "nt" else volumes.inventory_generic)
            try:
                state["vols"] = [v.as_dict() for v in inv()]
            except Exception as e:
                state["vols"] = []
                reply = f"Не удалось прочитать диски ({e}). Запустите шаг заново: /setup disks"
            save_state(data_dir, state)
            data["vols"] = [volumes.Volume(**v) for v in state.get("vols", [])]
        return {"reply": reply or render_step(next_step, data),
                "step": next_step, "done": next_step == "start"}

    if step == "welcome":
        return goto("language")
    if step == "language":
        cfg["lang"] = "en" if low.startswith("en") else "ru"
        save_config(data_dir, cfg)
        return goto("models")
    if step == "models":
        cfg["models"] = {"preset": "gigachat" if low in ("да", "yes", "ок") else "custom",
                         "raw": ans}
        save_config(data_dir, cfg)
        return goto("telegram")
    if step == "telegram":
        if low in ("пропустить", "skip", "позже", "later"):
            return goto("disks")
        m = TOKEN_RE.search(ans)
        if not m:
            return {"reply": "Не вижу token (формат 123456789:AA...). Пришлите token "
                             "или «пропустить» — настроите позже через hermes gateway.",
                    "step": step, "done": False}
        cfg["telegram_token"] = m.group(0)
        save_config(data_dir, cfg)
        res = goto("disks")
        res["reply"] = ("✅ Token принят. Примените его в gateway: "
                        "`hermes config set platforms.telegram.token <token>` "
                        "(или через hermes setup), затем /start боту.\n" + res["reply"])
        return res
    if step == "disks":
        vols = [volumes.Volume(**v) for v in state.get("vols", [])]
        if not vols:
            return goto("disks")
        roles = parse_roles(ans, vols)
        from .volumes import propose_role, apply_role
        for v in vols:
            role = (roles or {}).get(v.id)
            if role is None:
                try:
                    top = sorted(os.listdir(v.root))[:8]
                except OSError:
                    top = []
                role = propose_role(v, top)
            apply_role(v, role)
            mapdb.upsert_volume(conn, v.as_dict())
        # roots for AUTO classes
        dl = None
        try:
            from . import os_tuner
            dl = os_tuner.read_current("known_folder.Downloads")
        except Exception:
            pass
        cfg["downloads_root"] = dl or str(Path.home() / "Downloads")
        arch = next((v.root for v in vols if v.role == "archive"),
                    next((v.root for v in vols if v.role == "data"), None))
        cfg["archive_root"] = arch
        cfg["temp_root"] = os.environ.get("TEMP") or os.environ.get("TMP")
        save_config(data_dir, cfg)
        # cloud sync roots are protected from local mutations immediately
        for root in volumes.detect_cloud_roots():
            conn.execute(
                "INSERT INTO overrides(path_pattern,directive,note,created_at) "
                "VALUES(?,?,?,?)",
                (root, "CLOUD_SYNCED", "cloud sync root (wizard)", time.time()))
        conn.commit()
        return goto("scope")
    if step == "scope":
        if low not in ("нет", "no", "-", ""):
            for part in re.split(r"[,;\n]+", ans):
                part = part.strip()
                if part:
                    conn.execute(
                        "INSERT INTO overrides(path_pattern,directive,note,created_at) "
                        "VALUES(?,?,?,?)", (part, "PROTECTED", "scope exclusion (wizard)",
                                           time.time()))
            conn.commit()
        return goto("policy")
    if step == "policy":
        preset = {"1": "conservative", "2": "balanced", "3": "active"}.get(low, "balanced")
        policy_config.apply_preset(data_dir, preset)
        return goto("active_hours")
    if step == "active_hours":
        hours = parse_hours(ans) or sleepwatch.load_active_hours(data_dir)
        sleepwatch.save_active_hours(data_dir, hours)
        return goto("admin")
    if step == "admin":
        cfg["admin_level"] = 0
        save_config(data_dir, cfg)
        return goto("cloud")
    if step == "cloud":
        cfg["cloud_pending"] = [] if low in ("позже", "later", "нет", "пропустить") \
            else [s.strip() for s in re.split(r"[,;\s]+", low) if s]
        save_config(data_dir, cfg)
        return goto("start")
    # start / done
    summary = ("🚀 Настройка завершена!\n"
               "1) hermes fs-butler install-cron — создайте задачи A/A2/D/E/F\n"
               "2) hermes cron resume butler-classify-queue butler-weekly-plan "
               "(shipped-задачи приходят paused) + запиньте модели per-job\n"
               "3) hermes fs-butler scan — первый скан (фон, 0 токенов)\n"
               "Команды: /butler /policy /auto off · «где файл X?» · approve/why/veto")
    state["done"] = True
    save_state(data_dir, state)
    return {"reply": summary, "step": "start", "done": True}
