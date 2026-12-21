# Storage — слой персистентности parser_agent

Storage — единственное место, где доменные объекты становятся строками БД.
Зависит только от domain и config («Storage does not depend on application
layers» сторожит import-linter). О смысле парсинга он не знает ничего: хранит
то, что дали, и читает обратно через `model_validate` доменных моделей.
Форма данных живёт в моделях, не в схеме таблиц: payload'ы лежат JSON'ом, и
кривая строка обнаружится при чтении валидатором, а не SQL-констрейнтом. Это
сознательный обмен: схема таблиц даёт только идентичность и уникальность,
смысловую корректность даёт домен.
Описание каждой функции — в коде; здесь — суть слоя; как менять — `AGENTS.md`
рядом.

## Зона ответственности

1. **Соединение и схема.** `db.py`: `engine_for` (кэш движков, `pool_pre_ping`),
   `SessionFactory` (`session` / `session_scope` с commit-или-rollback),
   `ensure_schema` — прогон alembic-миграций до `head` плюс seed metadata
   (`active_release=0`, `registry_format`). Подключаться к Postgres умеет
   только этот модуль.
2. **Таблицы** (`models.py`) — перечислены ниже; у каждой один хозяин-репозиторий.
3. **Репозитории по темам** (`releases`, `drafts`, `research`, `feedback`,
   `localization`, `semantic_index`) — функции, берущие `Session` первым
   аргументом. Транзакцию диктует вызывающий: репозитории делают `flush`,
   но никогда не `commit`.

### Кто зовёт storage

Только `services` (внешний контур ходит через фасад `runtime`).
Publication — единственный потребитель `FOR UPDATE`-гонок; web и
normalization_agent до таблиц не доходят, их путь обрывается на facade.

## Таблицы

| Таблица | Хранит | Целостность даёт схема |
|---|---|---|
| `parser_metadata` | kv-служебку: `active_release` (указатель версии), `registry_format`, `semantic_index:<model>` | PK по key |
| `parser_releases` | релиз = payload снапшота | `content_hash` UNIQUE — идемпотентность публикации держится на БД, не на проверке |
| `parser_drafts` | черновик + статус и отчёт | `draft_id` = `canonical_hash(base_release, payload)` — тот же черновик это та же строка, повторный save не плодит сущностей |
| `parser_feedback` | жалобы агентов | partial unique `WHERE status='open'` по `dedup_key` — двух открытых копий одной жалобы не бывает даже при конкурентной записи |
| `parser_semantic_embeddings` | векторы документов индекса | PK `(entity_kind, entity_id, model_name)` + `content_hash` — инкрементальность upsert |
| `parser_localized_descriptions` | английские зеркала описаний | PK `(kind, id, field)` + content_hash |
| `parser_research` | ответы исследования (+ локализованные `_ru`) | PK id |
| `parser_cases` | формы наблюдения: слоты + собранный submit-ом ответ | PK `case_id`; форма при чтении проходит `CaseForm.model_validate` |
| `parser_observation_traces` | полные observation JSONL, gzip+base64 + SHA-256 | PK `trace_id`; retention 5 succeeded + 5 failed |
| `parser_analysis_runs` | read-only runs, входной evidence snapshot, metrics | PK `analysis_id`; baseline продвигается только после succeeded |
| `parser_analysis_findings` | typed findings с trace/feedback evidence | UNIQUE `(analysis_id, finding_id)`; content ID вычисляет домен |

## Форма и границы

- **Чтение валидирует.** `load_active`/`load_release`/`get_draft` прогоняют
  payload через `RegistrySnapshot.model_validate`; `get_research` — через
  доменные модели ответа. Мусор в JSON — исключение при чтении, а не тихая
  порча; публикация — единственный путь, где строки появляются, и она
  стоит после гейта движка.
- **Исключения — только про сломанный инвариант, и всегда кодом:**
  `draft_version_must_be_zero`, `active_release_metadata_missing`,
  `active_release_missing:<version>`, `draft_not_found:<id>`,
  `research_not_found`, `english_description_empty`, закрытые множества
  `feedback_agent_must_be_parser_or_normalization` /
  `feedback_target_agent_must_be_parser_or_normalization`. Часть кодов —
  публичный контракт (`just error-codes`), `RuntimeError`'ы наружу сериализовать
  не принято — это «БД не инициализирована», не recoverable-подсказка.
- **Feedback-дедуп** — подпись `canonical_hash(agent, target, category,
  summary)`: повторная жалоба не создаёт строку, а мержится в открытую
  (`evidence` — объединение без повторов, `blocking` — OR,
  `occurrences++`, details — слияние). Разрешилась — `resolve` с текстом
  решения; после этого новая волна — уже новая строка.
- **Время** — только `DateTime(timezone=True)` и `utc_datetime()` (aware);
  миграция 0002 — памятник тому, что было иначе.

## Миграции

`migrations/` (alembic) исполняются из `ensure_schema`, то есть схема
поднимается сама при первом обращении. `env.py` умеет принимать готовое
соединение (`config.attributes["connection"]`) — `migrate()` гоняет alembic
в транзакции вызывающего, без второго подключения. Ревизии:

| Rev | Суть |
|---|---|
| 0001 | `create_all` по моделям + seed metadata |
| 0002 | timestamps String→timestamptz; partial unique индекс feedback |
| 0003 | research `_ru`-колонки + таблица локализованных описаний |
| 0004–0007 | cases, exchange, Dream runs/artifacts, ingestion и model-aware embeddings |
| 0008 | observation traces + analysis runs/findings |

Round-trip (вверх/вниз/вверх) — тестируемый контракт (`test_migrations.py`),
поэтому `downgrade` у ревизий не декоративный.

## Карта файлов

| Файл | Что в нём |
|---|---|
| `db.py` | движки (кэш), `SessionFactory`, `session_scope`, `utc_datetime` |
| `models.py` | все таблицы; `JSON_VALUE` = JSON с JSONB-вариантом для Postgres |
| `migrations.py` | alembic из кода: upgrade head / downgrade до ревизии |
| `releases.py` | активный указатель, загрузка снапшотов, история, поиск по hash |
| `drafts.py` | save (хэш=id), get, update статуса, чистка опубликованных |
| `feedback.py` | дедуп-репорт, список с фильтрами/inbox/query, resolve |
| `research.py` | сохранение/чтение/локализация исследований, счётчик |
| `localization.py` | upsert/english_texts описаний (content_hash — skip unchanged) |
| `semantic_index.py` | эмбеддинги + состояние индекса; re-export `Session`/`engine` — их зовёт services/semantic |
| `observation_traces.py` | compressed traces, чтение и retention 5+5 |
| `trace_analysis.py` | analysis runs и отдельные typed finding rows |

## Тесты слоя

Пути — от `src/parser_agent`: `test_migrations.py` (round-trip вверх-вниз),
`test_registry.py` + `test_registry_pack.py` (drafts→release через фасад:
stale, rejection, идемпотентность, evidence-история),
`test_feedback_agents.py` (дедуп и маршруты жалоб), `test_error_codes.py`
(guard-коды репозиториев), `test_semantic.py` (таблица индекса через
services), `test_trace_analysis.py` (trace retention и findings).
