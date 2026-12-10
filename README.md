# fs-butler ☤🗂 — Дворецкий файловой системы для Hermes Agent

Семантический стюард вашего компьютера: строит карту «что где лежит и зачем»,
планирует порядок, согласует изменения в Telegram и исполняет их безопасно.
**LLM — аналитик и планировщик; всё остальное — детерминированный код.**
Расход токенов не зависит от объёма дисков.

Архитектура: [`docs/architecture.md`](docs/architecture.md) (v3.0, product edition).

## Возможности (v1.0.0 — реализовано полностью)

- **Семантическая карта** (SQLite WAL, миллионы узлов): инкрементальный скан
  без LLM, каскад классификации (правила → эвристики → LLM-пакеты по 40 →
  промоушен в правила), «где мой файл X?» мгновенно из карты.
- **Зоны безопасности**: PROTECTED / APP_MANAGED / CLOUD_SYNCED / ASK / AUTO,
  default-deny; Windows deny-паттерны; хук-вето встроенных инструментов.
- **Планы с согласованием**: Архитектор (сильная модель, one-shot JSON) →
  селекторы раскрывает код → валидация → hash-привязанное утверждение
  (approve / partial groups / why / veto / свободные правки → новый hash),
  TTL 72 ч, drift-check (mtime + size).
- **AUTO по Standing Policy**: дубликаты (полный SHA-256, живой оригинал),
  пустые папки, мусор (закрытый список), старые загрузки (move-only),
  user_temp; дневные лимиты, задержка-veto, kill-switch, привязка к версии
  политики. 3 пресета + точная настройка.
- **Безопасное исполнение**: WAL-журнал, same-volume rename, cross-volume
  copy → SHA-256-verify → удаление источника, space ledger (пауза при
  дефиците), resume после сна/краша, undo, корзина с retention (C: → data-том).
- **Windows-слой**: длинные пути, placeholder'ы облаков не читаются,
  reparse/junction не следуются, занятые файлы пропускаются, ADS сохраняются,
  инвентаризация SSD/HDD, обучение активных часов (ночью ничего и не будим ПК).
- **Настройки ОС (os-tuner)**: allowlist-каталог, redirect известных папок
  (детект OneDrive KFM), браузеры, Storage Sense; снимки до/после + rollback;
  admin-операции — .ps1 с rollback для пользователя (уровень 0) или
  admin-helper с точечными разрешениями (уровни 1–2).
- **Облака**: OneDrive / Google Drive / Яндекс.Диск — API-инвентаризация,
  ASK-планы с «approve cloud», облачная корзина; локальные синх-папки защищены
  от мутаций с первого дня. Токены — в DPAPI, не в конфигах.
- **Мастер настройки** (9 шагов, ~0 токенов): язык → модели → Telegram →
  роли дисков → области → политика → часы → admin → облака.
- **Отчёты и диагностика**: шаблонные отчёты (0 токенов), учёт расхода токенов,
  emergency-планы при дефиците места, бэкап «мозга» (7 поколений),
  `hermes fs-butler doctor` — самодиагностика машины.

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
| `/butler` | статус: карта, диски, корзина, политика, токены |
| `/policy` | текущая Standing Policy |
| `/auto off` / `/auto on` | kill-switch AUTO-зоны |
| `/setup` | мастер настройки (в чате) |
| `/doctor` | самодиагностика этой машины |
| `hermes fs-butler scan\|status\|report\|setup\|doctor\|install-cron` | CLI |
| `hermes fs-butler admin-install\|admin-grant\|admin-revoke` | admin-helper |
| `python run.py scan\|watch\|auto\|execute\|report\|backup\|retention` | no-agent cron-скрипты (0 токенов) |

## Безопасность (кратко)

Пять эшелонов: узкий toolset агента → Policy Engine в каждом инструменте →
хук `pre_tool_call` + deny-правила → hash-привязанные согласования + WAL +
корзина вместо удаления → аудит/отчёты/undo. Удаление всегда двухфазное
(корзина 30 дней → retention-purge по политике). Локальные move/delete внутри
корней синхронизации облаков запрещены. Агент работает без админ-прав.
Подробно: [`SAFETY.md`](SAFETY.md).

## Разработка

```bash
python3 -m unittest discover -s tests -v   # 135 тестов, stdlib-only, любой OS
```

Ядро кроссплатформенно и не требует зависимостей. CI гоняет тесты на
ubuntu-latest и windows-latest (Python 3.11/3.12); конфиг — `ci/tests.yml`,
включается за 2 клика через GitHub UI (инструкция: `ci/README.md`). Windows-runtime пути
(winreg, ctypes/DPAPI/named pipe, ADS, PowerShell) покрыты mock-тестами и
CI, но живой прогон — на целевом ПК: начните с `hermes fs-butler doctor`.
Контекст разработки и чеклист живой интеграции: [`QWEN.md`](QWEN.md)
(CLAUDE.md/AGENTS.md указывают туда же). Конфигурация: [`CONFIG.md`](CONFIG.md).
История версий: [`CHANGELOG.md`](CHANGELOG.md).

## Лицензия

MIT
