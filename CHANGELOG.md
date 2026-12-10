# Changelog

## 1.0.0 — финальная версия

Полный агентный цикл реализован в этом репозитории (без локального handoff).

### Добавлено
- **Согласования** (`core/approvals.py`): hash-привязка утверждения к версии
  плана, TTL 72 ч, drift-ревизии (mtime + size), частичные согласия по группам
  (дочерний план), облачное слово «approve cloud», expire/stale sweeps.
- **AUTO-движок** (`core/auto.py`): дубликаты (полный SHA-256, живой старший
  оригинал, исключение проектных деревьев и placeholder'ов), пустые папки,
  мусор по закрытому списку (desktop.ini неприкосновенен), старые загрузки
  (move-only, блок-лист исполняемых), user_temp; дневные лимиты учитывают
  очередь, delay_hours-окно veto, привязка к hash политики.
- **Архитектор планов** (`core/llm_bridge.py`, `core/planner.py`): компактный
  digest → one-shot JSON → раскрытие селекторов кодом → валидация → pending;
  патчи намерений (exclude/only/change_dst/change_age/override) → новый hash.
- **Мастер настройки** (`core/onboarding.py`): 9 шагов, парсинг ролей дисков и
  часов, Telegram-токен, запись config.json (0600), защита облачных корней.
- **Windows-слой** (`core/winfiles.py`): длинные пути (\\?\, UNC), placeholder-
  атрибуты, reparse, is_locked, копирование ADS; инвентаризация томов через
  PowerShell; обучение активных часов по tick-истории (`core/sleepwatch.py`).
- **os-tuner** (`core/os_tuner.py`): winreg readers/apply/rollback со снимками,
  Known Folder redirect с детектом OneDrive KFM, реальные admin-.ps1 + rollback.
- **Admin-helper** (`admin_helper/`): лестница доверия 0→1→2, named pipe с ACL
  по SID пользователя, fail-closed протокол, точечные standing-разрешения с
  TTL, rate limit, аудит; install/uninstall скрипты.
- **Облака** (`cloud/`): OneDrive (device code, delta-инвентаризация,
  QuickXorHash), Google Drive (loopback OAuth, md5), Яндекс.Диск (REST,
  Корзина); токены в DPAPI/0600; двухплоскостная безопасность: локальные
  синх-папки не мутируются, облачные планы — ASK + «approve cloud».
- **Исполнение по расписанию** (`core/jobs.py`): гейты часов/idle/kill-switch/
  TTL/stale/not_before в коде; emergency-планы при критическом дефиците места;
  бэкап «мозга» (7 поколений), retention.
- **doctor** (`core/doctor.py`): самодиагностика целевой машины.
- 13 инструментов агента, 5 slash-команд, CLI admin-install/grant/revoke.
- CI: ubuntu-latest + windows-latest, Python 3.11/3.12 (`.github/workflows/tests.yml`).
- 99 новых тестов (всего 138).

### Изменено
- Standing Policy: `old_downloads.conf_threshold` 0.95 → 0.9 (правиловые
  категории надёжны на 0.9); пресеты обновлены.
- Id планов уникальны (суффикс uuid) — повторная генерация не воскрешает
  снятые/отклонённые планы.
- drift-check сравнивает и размер (устойчив к грубой гранулярности mtime).

### Исправлено по итогам живого CI windows-latest
- Пользовательский %TEMP% (AppData\Local\Temp) — зона ASK, а не APP_MANAGED:
  класс user_temp теперь работоспособен на Windows; C:\Windows\Temp остаётся
  PROTECTED, остальные внутренности AppData — APP_MANAGED (+3 регрессионных теста).
- `run.py`: принудительный UTF-8 для stdout/stderr — кириллица и emoji больше
  не роняют no-agent cron на Windows (cp1252 в пайпах).
- Бэкап map.db — через sqlite online-backup API (консистентный снимок живой
  WAL-базы, безопасно на Windows).
- `register()` возвращает conn для явного закрытия (файловые блокировки Windows).
- Тесты изолированы от состояния ввода машины (is_idle) и закрывают соединения
  перед очисткой temp-каталогов.
- CI: диагностика падений аннотациями (учтены `-eo pipefail` и лимит 10/шаг).

### Известные ограничения (честно)
- Windows-runtime пути (winreg, ctypes/DPAPI, PowerShell) проверены CI
  windows-latest (вся матрица зелёная, включая CLI-дым); именованный канал
  helper'а и ADS требуют живого прогона на целевом ПК: первый шаг —
  `hermes fs-butler doctor`.
- Точные kwargs ctx API / флаги hermes cron сверяются на установленной версии
  Hermes (чеклист в QWEN.md).

## 0.1.0 — фаза 0
Каркас + работающее ядро: карта, зоны, скан, каскад, исполнитель, корзина,
пресеты политики, отчёты, no-agent контур, дистрибутив. 39 тестов.
