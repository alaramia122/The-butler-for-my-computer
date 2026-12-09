# CONFIG.md — параметры fs-butler

Состояние плагина: `~/.hermes/plugin-data/fs-butler/` (или каталог, который
вернёт `ctx.plugin_data_dir()`): `map.db`, `policy.json`, `onboarding.json`,
`active_hours.json`, `quarantine/`.

## Standing Policy (`policy.json`, версия + hash)

Каналы правки: чат (`fs_policy`), `/policy`, пресеты, прямое редактирование
файла (валидация при загрузке). Инварианты: действия только trash/move/rmdir;
retention_days ≥ 7; дневные лимиты > 0; kill_switch всегда доступен.

| Параметр | Дефолт (balanced) | Смысл |
|---|---|---|
| `preset` | balanced | conservative / balanced / active |
| `kill_switch` | false | мгновенная остановка AUTO (`/auto off`) |
| `max_ops_per_day` | 500 | лимит AUTO-операций в сутки |
| `max_bytes_per_day` | 5 ГБ | лимит AUTO-объёма в сутки |
| `retention_days` | 30 | корзина до purge (undo-окно) |
| `delay_hours` | 24 | задержка AUTO-исполнения (окно veto); первые 2 недели |
| `active_window` | [8, 23] | часы активности; ночью ничего не запускается |
| `guard_all_agents` | false | хук-вето встроенных инструментов для всех агентов |
| `classes.duplicates` | enabled, trash | точные дубликаты (полный SHA-256, живой оригинал) |
| `classes.empty_dirs` | enabled, rmdir | пустые папки (повторная проверка при исполнении) |
| `classes.junk_files` | enabled, trash, 30д | закрытый список: Thumbs.db, .DS_Store, *.tmp, ~$* |
| `classes.old_downloads` | enabled, move, 90д | conf ≥ 0.95, не exe/lnk; dst_template |
| `classes.user_temp` | **disabled**, 7д | %TEMP% — включать осознанно |
| `llm_budget.classify_per_day` | 1500 | кап LLM-очереди (steady-state) |
| `llm_budget.initial_per_day` | 10000 | кап на первичном скане |

Каждый класс: `enabled, action, scope (тома/папки), age_days, ...` — см. пресеты
в `presets/policy.*.json`.

## Тома и роли

`volumes` в map.db: role = system | data | archive | backup | exclude | cloud.
Целевое свободное место: system 30 %, data 15 %, archive/backup 10 %
(`free_target_pct`, настраивается). Роли назначаются мастером полуавтоматически
(автоопределение SSD/HDD + предложение, человек подтверждает).

## Часы активности (`active_hours.json`)

`{from: 8, to: 23, source: default|user|learned, wake_timers: false}`.
wake_timers=true разрешает будить ПК для скана — по умолчанию ВЫКЛ (спальня).

## Модели (`presets/models.*.json`)

Роли: orchestrator (function calling), classifier (cheap/fast), architect
(strong reasoning, one-shot JSON — функции не нужны). Маппинг на модели
пользователя делает мастер; cron-задачи пиннят модели per-job.
