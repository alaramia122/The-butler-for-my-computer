# fs-butler ☤🗂 — Дворецкий файловой системы для Hermes Agent

Семантический стюард вашего компьютера: строит карту «что где лежит и зачем»,
планирует порядок, согласует изменения в Telegram и исполняет их безопасно.
**LLM — аналитик и планировщик; всё остальное — детерминированный код.**
Расход токенов не зависит от объёма дисков.

Архитектура: [`docs/architecture.md`](docs/architecture.md) (v3.0, product edition).

## Возможности (по фазам)

- **Фаза 0 (этот репозиторий, работает):** SQLite-карта, зоны безопасности
  (PROTECTED/APP_MANAGED/CLOUD_SYNCED/ASK/AUTO, default-deny), инкрементальный
  скан без LLM, каскад классификации (правила → эвристики → LLM-пакеты),
  транзакционный исполнитель (WAL-журнал, same-volume rename, cross-volume
  copy→SHA-256-verify→удаление источника, space ledger, undo), корзина с
  retention и restore, конфигурируемая Standing Policy (3 пресета, инварианты),
  шаблонные отчёты (0 токенов), no-agent cron-точки входа, навыки, мастер
  настройки (каркас), каталог настроек ОС (данные).
- **Фаза 1–3 (интеграция на целевой машине):** Windows-инвентаризация
  SSD/HDD, полный мастер в Telegram, LLM-волны через `ctx.llm`, недельные
  планы, redirect известных папок, os-tuner apply/rollback.
- **Фаза 4–5:** облачные адаптеры (OneDrive/Google Drive/Я.Диск), admin-helper
  (лестница доверия 0→1→2), температурные перемещения SSD→HDD.

## Установка (Hermes)

Репозиторий двойного назначения: **плагин** (plugin.yaml) и **агент-дистрибутив**
(distribution.yaml + SOUL.md + config.yaml + skills/ + cron/jobs.json).

```bash
# Вариант A — агент целиком (рекомендуется): плагин + профиль одной связкой
hermes plugins install alaramia122/The-butler-for-my-computer
hermes plugins enable fs-butler
hermes profile install github.com/alaramia122/The-butler-for-my-computer --alias
# Обновления: hermes profile update fs-butler && hermes plugins update

# Вариант B — только плагин в существующий профиль:
hermes plugins install alaramia122/The-butler-for-my-computer
hermes plugins enable fs-butler

# настройка (мастер: модели → Telegram → диски/роли → политика → часы):
hermes fs-butler setup

# первый скан и cron-задачи A–F (создаются один раз из интерактивной сессии):
hermes fs-butler scan
hermes fs-butler install-cron   # печатает команды hermes cron create — проверьте и выполните
```

Gateway должен работать как служба (Telegram-доставка и cron). Бот создаётся
в @BotFather за 2 минуты — шаг мастера.

**Перенос файлом:** обкатали агента на одной машине — `/export` в чате даст
`.tar.gz` (SOUL, конфиг, скиллы, cron, даже тема Desktop; креды и память
исключаются), на другой машине — `/import` (или `hermes profile export/import`).
Shipped cron-задачи приходят в состоянии paused — мастер включит их после настройки.

## Команды

| Команда | Что делает |
|---|---|
| `/butler` | статус: карта, диски, корзина, политика |
| `/policy` | текущая Standing Policy |
| `/auto off` / `/auto on` | kill-switch AUTO-зоны |
| `hermes fs-butler scan\|status\|report\|setup\|install-cron` | CLI |
| `python run.py scan\|watch\|execute\|report\|backup\|retention` | no-agent cron-скрипты (0 токенов) |

## Безопасность (кратко)

Пять эшелонов: узкий toolset агента → Policy Engine в каждом инструменте →
хук `pre_tool_call` + deny-правила → hash-привязанные согласования + WAL +
корзина вместо удаления → аудит/отчёты/undo. Удаление всегда двухфазное
(корзина 30 дней → retention-purge по политике). Локальные move/delete внутри
корней синхронизации облаков запрещены. Агент работает без админ-прав.
Подробно: [`SAFETY.md`](SAFETY.md).

## Разработка

```bash
python3 -m unittest discover -s tests -v   # 37 тестов, stdlib-only, любой OS
```

Ядро кроссплатформенно и не требует зависимостей. Windows-специфика и
интеграция с Hermes помечены `STUB(integration)` — чеклист в [`QWEN.md`](QWEN.md)
(handoff для Qwen Coder и любого coding-агента; CLAUDE.md/AGENTS.md указывают туда же).
Конфигурация: [`CONFIG.md`](CONFIG.md).

## Лицензия

MIT
