# Инструкции для parser-only документации

## Область

Документируй только Parser Registry и Parser Agent в текущей ветке
`refactor/parser-core`. Не включай Normalization Registry, Normalizer, Mapper,
Web UI, Rust, historical research или старые реализации. Не описывай их как части
Parser Registry.

Основные источники:

- `src/parser_registry/domain/`, `engine/`, `storage/`, `services/`, `agent/`,
  `entrypoints/` и `migrations/`;
- parser-specific `grok.py`, `tree_grok.py`, `pipeline.py`, `validation.py`,
  `feedback.py`, `examples/cisco_registry.py`;
- parser tests в `tests/`, исключая `test_normalization*` и
  `test_extraction_requirements.py`;
- `README.md`, `CONTRIBUTING.md`, `docs/architecture-map.md`, `docs/core-map.md`,
  `docs/dag-v1-*.md`, `docs/parser-bricks-spec.md`,
  `docs/parser-implementation-contract.md`, `docs/parser-tools-contract.md`,
  `docs/parser-pack-yaml.md`, `docs/adr/0001-onion-architecture.md`.

Корневые `registry_*.py`, `agent.py` и `corpus.py` описывай только как
backward-compatible shim-ы. `legacy/` не используй как источник текущего runtime.

## Центральная страница

Первой темой сделай единый Parser lifecycle на одной странице и на одной общей
Mermaid-диаграмме:

`Observation → dispatch → ParserDefinition → Layer DAG → captures →
covered/unknown/ambiguous → agent research → draft → validation → publish →
deterministic replay`.

Добавь отдельную sequence-диаграмму взаимодействия agent, tools, engine,
publication service, PostgreSQL и semantic index. Объясни луковичную архитектуру
и направление зависимостей: domain независим, engine не знает storage, storage —
только repositories, services — оркестрация, agent/entrypoints — внешние адаптеры.

## Обязательные темы

- Модель данных: `RegistrySnapshot`, Literal, Atom, Composite, `Layer`,
  `SourceRef`, `ParserDefinition`, `FieldSpec`, Evidence, `ParserResponse`.
- Algorithms: build, execute, dispatch, validate, publication, replay, near-miss
  compute/apply и dispatch/execution caches.
- Publication: stale/evidence/validation/content hash/with_for_update/immutable
  release/semantic index/rollback/unchanged.
- Agent: system/research prompts, семь model tools, runner limits, checkpoint,
  trajectory, validation и recovery. Tool responses содержат `schema_version`;
  `ParserResponse` и prompt text не изменились.
- Storage: `Settings`, `SessionFactory`, repositories и Alembic migrations,
  включая partial unique index и `timestamptz`.
- Semantic: provider protocol, batch embeddings, incremental index state и lexical
  fallback. Semantic score не является acceptance.
- Несколько минимальных обезличенных примеров RAW → Layers → captures и failure
  diagnosis с `failed_stage`, `failed_layer`, residual и trace.
- Проверки: fast tests без PostgreSQL, marker `db`, characterization golden JSON,
  replay 1763/1763 без model calls, import contracts и wheel resources.

## Требования к доказательности

Источник истины — реализация и актуальные parser tests. Ссылайся на конкретные
файлы, функции, модели и тесты. Явно разделяй текущее поведение, целевые
спецификации и исторические материалы. Не заявляй запуск проверок, если он не
выполнялся в текущем run. Указывай фактические ограничения и расхождения
спецификаций с кодом.

Не включай RAW-логи из `data/`, credentials, traces, большие generated fixtures,
`research/`, Normalization и Web UI. Используй `.openwikiignore` и только короткие
синтетические примеры, необходимые для объяснения. Документация должна быть на
русском языке; технические имена, API, код и значения ошибок оставляй без перевода.
