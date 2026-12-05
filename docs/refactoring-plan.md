# План рефакторинга ядра Parser Registry

> **Статус: выполнен полностью, включая Фазы 0–5.** Фактическая архитектура описана в
> `docs/architecture-map.md`, решение — в `docs/adr/0001-onion-architecture.md`.
> Фаза 5 выполнена в режиме «перемещать, не удалять» с внешним хранилищем
> `C:\Users\aa.bezkrovnyy\Downloads\test_agent_artifacts`. Этот документ сохранён как
> исходный план миграции и не является описанием оставшейся работы.

Принципы: **strangler, а не big-bang**; сохранять поведение; сначала тесты,
потом перемещения; контракт LLM (tools + prompt) менять только отдельным PR.

## 0. Что считаем целью

Сделать parser core и agent core:

- с явным направлением зависимостей и без циклов;
- с модулями по 150–250 строк вместо 400–800;
- с типизированными контрактами (issues/results/tools) вместо строк и `dict`;
- с быстрыми unit-тестами без PostgreSQL;
- с воспроизводимой сборкой (`uv sync` → тесты → replay).

Не цель: переписывание на Rust, микросервисы, изменение семантики dispatch.

## 1. Целевая структура

```
src/parser_registry/
  domain/
    primitives.py        # canonical_hash, RegistryModel, NAME, PARSER_ID
    models.py            # Literal/Atom/Composite/Layer/ParserDefinition/Snapshot
    issues.py            # IssueKind, Issue, ExecutionResult, DispatchResult
  engine/
    build.py             # build_snapshot, merge_parser_evidence, near-miss
    execute.py           # execute_parser, layers, pointers, captures
    dispatch.py          # dispatch, execute_observation
    validate.py          # validate_components, validate_snapshot, report
    matchers/
      grok.py
      tree.py
      codecs.py          # cef/csv/kv/json
  storage/
    db.py                # engine/session factory, init
    models.py            # ORM-таблицы
    drafts.py
    releases.py
    feedback.py
    research.py
    semantic_index.py
  services/
    publication.py       # publish: stale -> validate -> release -> index
    semantic.py          # EmbeddingProvider + lexical fallback
    websearch.py         # SearXNG
    workbench.py         # preview/next/probe/analyze (для UI)
  agent/
    model.py
    limits.py
    metrics.py
    loop.py              # run_step
    observation.py       # run_observation
    middleware.py        # checkpoint + tool errors
    prompts/             # registry_research.md, registry_system.md
    tools.py             # 7 tools
  config.py              # pydantic-settings
  entrypoints/
    cli.py
    corpus.py
```

Направление зависимостей:

```
entrypoints → services → (engine, storage) → domain
agent       → engine + storage + services
```

`engine` **не знает** про storage. `domain` не знает ни про кого.
Корневые `agent.py`/`corpus.py` остаются тонкими shim-ами для совместимости.

## 2. Фазы

### Фаза 0 — страховка и гигиена (≈1–2 дня)

1. Добавить `ruff` (lint+format), `pyright`/`mypy`, `pytest-cov`, pre-commit.
2. Починить зависимость `httpx2`: сейчас импортируется в `agent.py`, но отсутствует
   в `pyproject.toml` (есть только в `.venv`) → добавить или заменить на `httpx`.
3. Убрать mutable default args в `registry_tools.py` (`=[]` → `=None`).
4. Characterization-тесты до любых перемещений:
   - snapshot-фикстура в памяти (2–3 парсера, composite/atom/literal);
   - golden JSON для `execute_parser`, `dispatch`, `validate_snapshot`;
   - golden JSON для ответов tools (`inspect`/`execute`/`save_draft`/`validate_draft`/`publish_draft`);
   - replay фиксированного корпуса с `PARSER_SEMANTIC_MODE=lexical`.
5. Разделить тесты: `pytest -m "not db"` (чистое ядро) vs `-m db`.
6. CI: PR → lint + type + fast tests; nightly → DB + replay.

**Готово, когда:** свежий клон + `uv sync` + `pytest -m "not db"` зелёный без Postgres.

### Фаза 1 — скелет и развязка зависимостей (≈2–3 дня)

1. Создать `src/parser_registry/` и перенести модули по одной группе, оставив re-export.
2. Свести дубли: `registry_base.py` и `registry_schemas.py` → `domain/primitives.py` + `domain/models.py`.
   Сейчас `registry_base` используют normalization-модули, `registry_schemas` — parser;
   это один и тот же базис, продублированный.
3. **Разорвать цикл `storage → runtime`.**
   Сейчас `registry_storage` импортирует `ensure_near_miss_evidence`, `merge_parser_evidence`,
   `validate_snapshot`, а также локально `index_snapshot`.
   Storage должен стать репозиторием: только CRUD и транзакции.
   Оркестрация публикации (`stale → near-miss → validate → release → index`)
   уезжает в `services/publication.py`.
4. Убрать «локальные импорты для обхода циклов»: после развязки они не нужны.
5. Ввести composition root: `Settings`, `SessionFactory`, явная передача зависимостей.
   Убрать module-level `engine()`/`database_url()`.
6. Добавить `import-linter` контракт: `engine` не импортирует `storage`, `domain` — никого.

**Готово, когда:** граф импортов ацикличен; publication покрыт тестами; engine-тесты без БД.

### Фаза 2 — распилить крупные модули (≈3–5 дней)

`registry_runtime.py` (817) →

- `engine/build.py` — `build_snapshot`, `resolved_composites`, `merge_parser_evidence`,
  `normalize_parser_metadata`, `enrich_record_schemas`;
- `engine/execute.py` — `execute_parser`, `execute_grok`, `ordered_layers`, `layer_input`,
  `pointer_value`, `probe_json`, `merge_captures`, `failure`;
- `engine/dispatch.py` — `dispatch`, `execute_observation`;
- `engine/validate.py` — `validate_components`, `validate_snapshot`, `field_contract_issues`,
  `unreachable_components`, `atom_pattern_issues`, `grok_example_issues`;
- `engine/matchers/` — `grok.py`, `tree.py`, `codecs.py` за протоколом `Matcher`/`Codec`.

`registry_storage.py` (396) → `storage/{db,models,drafts,releases,feedback,research,semantic_index}.py`.

`agent.py` (330) → `agent/{model,limits,metrics,loop,observation,cli}.py`.

`registry_semantic.py` → `services/semantic.py` + `storage/semantic_index.py`,
протокол `EmbeddingProvider` + `LexicalFallback`.

Промпты → `agent/prompts/*.md` + загрузчик + версия/хэш в траектории.

Legacy `schemas.py` (используется `grok.py`/`pipeline.py`) — мигрировать matchers
на `domain`-типы и удалить.

**Готово, когда:** новые модули < ~250 строк, поведение идентично golden-тестам.

### Фаза 3 — типизированные контракты (≈2–3 дня)

1. `domain/issues.py`: `IssueKind` (enum), `Issue`, `ValidationReport`,
   `ExecutionResult`, `DispatchResult`.
   Заменить строковые коды и ad-hoc dict; убрать классификацию по `set[str]`.
2. Pydantic-модели ответов tools: `InspectResult`, `ExecuteResult`, `SaveDraftResult`,
   `ValidateResult`, `PublishResult`, `FeedbackResult`, `WebSearchResult`.
   Имена полей сохранить совместимыми с промптом; добавить `schema_version`.
3. `config.py` на pydantic-settings: убрать разбросанный `os.getenv` и дубли
   `config_value` в `registry_semantic`/`registry_web`.
4. Alembic вместо `ensure_schema()` с `ALTER TABLE ... IF NOT EXISTS` на каждом вызове.
   Добавить partial unique index для дедупа feedback; миграция timestamps → `timestamptz`.
5. Сделать `ensure_near_miss_evidence` чистой (compute vs apply).

**Готово, когда:** type-check чист на `domain`/`engine`; миграции up/down работают;
контрактные тесты tools зелёные.

### Фаза 4 — производительность и корректность (≈2–4 дня)

1. Кэш `dispatch` по `(release_content_hash, raw)`; переиспользовать в validation и corpus.
2. `ensure_near_miss_evidence` сейчас гоняет cross-product parsers × evidence;
   заменить на выборку ближайших + memoized execution.
3. `validate_snapshot` дважды исполняет evidence (near-miss + проверка) → один проход с кэшем.
4. Semantic: инкрементальный индекс, batch embeddings, не пересобирать все документы
   на каждый поиск; исправить опечатку `EMBED_API_BASE_UR`.
5. `checkpoint_for_messages` O(n²) → счётчик tool calls в state.
6. Траектория: буферизованная запись.

**Готово, когда:** замеры publish/replay до/после, без регрессий.

### Фаза 5 — гигиена репозитория (≈1–2 дня)

- Убрать из git/рабочей копии `rust/log-data-plane/target`, `.tmp_logicore*`, `.kimi-code`.
- `research/*` (782 файла) → LFS или внешнее artifact-хранилище.
- Переместить `registry_base.py` и `schemas.py` в `legacy/` после консолидации, не удаляя их.
- `CONTRIBUTING.md`, ADR на ключевые решения, актуализировать README.

## 3. Порядок PR-ов

1. `chore: pin httpx2, add ruff/pyright, fix mutable defaults`
2. `test: characterization tests for engine + tool contracts`
3. `refactor: extract domain primitives, remove registry_base duplication`
4. `refactor: break storage→runtime cycle, add publication service`
5. `refactor: split runtime into build/execute/dispatch/validate`
6. `refactor: split agent into loop/model/limits/prompts`
7. `refactor: typed issue/result contracts + settings`
8. `perf: dispatch cache + single-pass validation`
9. `chore: repo hygiene (research/rust/tmp)`

## 4. Что не трогать в первом заходе

- `normalization_*` — отдельная подсистема, рефакторить после parser core.
- `webui/*` — витрина; менять только адаптеры к новым сервисам.
- Семантику `covered/ambiguous/unknown` и формат `ParserResponse`.
- Текст промптов и имена полей tools — это контракт с моделью.

## 5. Главные риски

1. **Неявный контракт LLM.** Промпт + tools завязаны друг на друга.
   Любое переименование полей ломает research. Поэтому golden-тесты tool-ответов и
   replay-регрессия обязательны.
2. **Storage как «сервис публикации».** Перенос оркестрации в `services/publication.py`
   должен сохранить атомарность и `with_for_update`.
3. **Миграции БД.** Сначала Alembic, потом смена типов; на проде/фикстурах проверить up/down.
4. **Скрытые зависимости.** `registry_workbench`/`registry_dream` тянут internals runtime;
   их лучше перевести на публичные функции engine, а не на приватные хелперы.
