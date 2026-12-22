# Factory Lakehouse — согласованные решения и точка продолжения

Дата фиксации: 2026-12-22.

Документ записывает итоговые архитектурные решения владельца, а не утверждает, что вся целевая система уже
реализована. Он нужен для компакта сессии и продолжения работы без смены архитектуры между итерациями.

## 1. Что уже доказано и опубликовано

- `3861ec3` — durable reverse requirements: Taxonomy → Normalization → Parser, bundles, revisions,
  checkpoints, protected resume и replay-only closing.
- `8867022` — conservative semantic discovery только по exact historical evidence для той же RAW.
- `825bb89` — Factory domain и pure deterministic executor.
- `88d7167` — Factory control plane: model-authored genesis, releases/drafts, scope guards и typed runtime.
- `c8567ec` — изолированный default-Factory Docker acceptance: genesis, typed `/v1/process` и replay после restart.
- `4563369` — immutable archive, migration 0008 и девять Core-полей в ClickHouse. Benchmark на 50k rows
  выбрал `ORDER BY (tenant_id, record_id)`. Isolated acceptance подтвердил `core_ready`, dedup/restart,
  post-insert crash recovery, identity conflict и cross-tenant denial.

Полный fast на этих срезах включал Parser, Normalization, Taxonomy, Gateway, vendored converter и Logicore Export.
MP Docker smoke и MP upgrade/read acceptance были зелёными. Подробные доказательства находятся в
`AUTONOMOUS_FACTORY_PLAN.md` и ignored `tmp/*.report.json`.

## 2. Semantic Registry и Core

Core стабилен и содержит ровно девять плоских полей:

1. `record_id`;
2. `tenant_id`;
3. `schema_version`;
4. `received_timestamp`;
5. `raw_reference`;
6. `event_timestamp` (nullable);
7. `event_type`;
8. `event_severity` (nullable);
9. `message` (nullable).

Правила:

- `event_type` — `Array(String)` с уникальными canonical dictionary values; при отсутствии доказанного типа — `[]`.
- Одно событие может иметь несколько типов. Executor объединяет `module_refs` всех типов и удаляет дубликаты.
- Severity — только закрытый словарь `debug/info/warning/error/critical`.
- `received_timestamp` не подменяет доказанное `event_timestamp`.
- Неизвестные значения не выдумываются; Core и schema не меняются моделью под отдельный vendor или RAW.
- `event_type` dictionary модель расширяет сама: новые canonical values, aliases/descriptions и `module_refs`.
  Изменения идут через draft → reuse review → exact evidence/regression → publication. Dangling refs запрещены.
- `origin_v1` обязан существовать в Factory Registry как первая предметная extension для данных об источнике,
  но его схема полностью model-authored. Это обычный модуль без специального executor и без `FactoryResult.origin`.
- Все extensions исполняются одним generic declarative engine; per-module Python, EAV и произвольные DDL запрещены.

`FactoryResult` содержит только:

```text
core
applied_modules
lineage
releases
```

Отдельного `FactoryResult.origin` нет.

## 3. MP и Factory — разные режимы

- Основной default — `TAXONOMY_MODE=factory` и `RUNTIME_TAXONOMY_MODE=factory`.
- MP включается только явным `TAXONOMY_MODE=mp`; MP reference и XP behavior при этом сохраняются.
- Одна физическая БД имеет один active semantic registry. Nonempty MP/Factory scope отклоняется с
  `config_mode_mismatch` до mutations.
- Существующий persistent MP stack явно настроен на `TAXONOMY_MODE=mp`; его нельзя молча открывать как Factory.
- Logicore Export и vendored converter — независимые контуры. Не импортировать их в Factory/Gateway и не менять
  их contracts в рамках Factory work.

## 4. Runtime и persistence

- `/v1/map` и `apply_factory` остаются side-effect free.
- `persist=none` — default, без archive/ClickHouse/Parquet/catalog writes.
- `persist=runtime` разрешён только для Factory `target=event`; normalized target и MP mode отклоняются до agent calls.
- `authoring=never` запрещает LLM, agent cases, drafts и registry releases, но не явно запрошенные operational writes.
- Persistence failure никогда не маскируется под `persist=none`.
- Archive envelope — canonical JSON+gzip с exact FactoryInput, complete NormalizationResult, expected FactoryResult,
  schema version и content hash. `raw_reference` — opaque identity, не файловый путь.

## 5. Целевой Module Lake

Финальное решение владельца:

```text
SeaweedFS (S3 API)      — Parquet bytes
Apache Iceberg          — module tables, schemas и commits
Apache Polaris (REST)   — table/catalog metadata и metadata resolution
ClickHouse DataLakeCatalog(catalog_type='rest') — module queries
ClickHouse MergeTree    — девять Core-полей и общий поиск
PostgreSQL              — Registry, semantic readiness, source_set_hash, releases и failures
```

MinIO не использовать.

Polaris не дублирует наш PostgreSQL:

- Polaris хранит table/schema/manifest/current metadata/snapshots;
- PostgreSQL хранит только Factory-owned `source_set_hash`, exact release/schema identities,
  `iceberg_table + snapshot_id`, `writing|ready|failed` и sanitized failure;
- собственный per-file S3-key registry для target contour не требуется — materializer работает через Iceberg
  writer/commit protocol;
- snapshots нужны как commit metadata для consistent current state, а не как обязательный user-facing time travel.

Core в Iceberg не переносится.

## 6. S3 layout и projections

Одно событие пишется один раз в Core и затем в любое количество подходящих projections. Например:

```text
Core:
  record_id = R
  tenant_id = T
  event_type = ["network", "origin"]

origin_v1:
  source_ip, source_fqdn, source_product

network_v1:
  src_ip, dst_ip, src_port, dst_port, protocol
```

Связь между Core и projections — `record_id + tenant_id`.

Table location:

```text
s3://factory-modules/<namespace>/<module_name>/
```

Внутри таблицы Iceberg writer управляет `metadata/` и `data/` сам. Не формируем вручную каждый S3 key.

Неправильно делать одну директорию с сырым массивом `event_type=["network","origin"]`. Вместо этого каждая
projection материализуется под своим собственным domain/module name:

```text
s3://factory-modules/factory/origin_v1/
s3://factory-modules/factory/network_v1/
```

Партиционирование — кандидат, а не окончательный hardcode:

```text
bucket(tenant_id, N) + day(received_timestamp)
```

`hour(received_timestamp)` добавлять только после benchmarks, чтобы не создать массу мелких файлов.

Пример логического data layout, который writer может создать:

```text
origin_v1/data/
  tenant_id_bucket=17/
    received_timestamp_day=2026-12-22/
      received_timestamp_hour=14/
        <source_set_hash>-<uuid>.parquet
```

Правила:

- `event_type` остаётся `Array(String)` и используется в фильтре `has(event_type, value)`, а не как один физический ключ.
- `module_content_hash` и `source_set_hash` живут в нашем catalog и связаны с `iceberg_table + snapshot_id`.
- Имя Parquet файла генерирует writer (UUID или аналог), а не модель.
- Сырые tenant strings и `raw_reference` в путях не используются.
- Партиции и layout выбираются после фактических query benchmarks, не ради красивой структуры.

## 7. Materialization и correctness

- `materialize=never`: читает только exact ready current coverage; иначе `materialization_required`/stale и zero writes.
- `materialize=auto`: синхронно строит недостающие projections и затем читает их; Core/ingestion archive не перезаписывает.
- Одинаковый `source_set_hash` — reuse ready table/snapshot после проверки.
- Late arrival меняет `source_set_hash`: новые Parquet + новый Iceberg commit + новое semantic readiness.
  Старое покрытие нельзя молча выдать за полное.
- Read-back обязателен: bytes/hash, schema, row count и logical content. `failed`/partial/corrupt никогда не `ready`.
- Одинаковая materialization идемпотентна по release/range/source_set и не создаёт дубли или второй executor.
- `origin_v1` использует тот же generic materializer, что `backup`, `network` и остальные модули.
- Hot/promoted/retention/partition tuning не вводить до фактических query metrics.

## 8. Полный ответ пользователю и frontend

Backend обязан отдать собранное событие целиком, а не заставлять frontend сшивать projections:

1. Найти запись в Core по `tenant_id + record_id`.
2. Прочитать массив `event_type` и union `module_refs`.
3. Проверить exact current coverage каждой projection.
4. При `materialize=auto` построить недостающее через существующий `apply_factory`.
5. Прочитать projections через ClickHouse/Polaris.
6. Собрать `core + applied_modules + lineage + releases` и только потом вернуть результат.

Правила ответа:

- `materialize=never` — полное событие только при готовом покрытии.
- `materialize=auto` — сначала достроить, затем отдать.
- Отсутствие обязательной projection — `materialization_required`/`materialization_incomplete`, а не молчаливая
  урезанная выдача.
- Negative applicability — явная причина, а не ошибка и не фиктивные значения.
- Frontend использует только наш HTTP API; прямого доступа к Polaris/SeaweedFS/ClickHouse у него нет.
- Tenant predicates и allowlisted filters остаются на backend. S3/Polaris credentials и внутренние paths не отдаются.

## 9. Текущее состояние после local Stage 4B

Local Parquet Stage 4B реализован и принят. Migration 0009, deterministic source-set catalog, typed module search,
`materialize=never|auto`, archived-result replay и physical/logical read-back работают через существующий generic
`apply_factory`. Corrupt archive и replay mismatch не пропускаются; valid Parquet с другими logical rows не
перезаписывается; naive ClickHouse timestamps декодируются как UTC.

Проверки включают focused unit/API tests, полный fast и PostgreSQL DB/migration gate. Изолированный Docker acceptance
дополнительно подтвердил cold `auto` → warm `never` → restart `never`, неизменные source-set/generation/SHA256,
typed `origin_v1` read-back, archive/Core recovery и cross-tenant denial без LLM/cases/MP artifacts. Report —
`src/runtime_gateway/tmp/factory_runtime_docker.report.json`.

Это acceptance только local Parquet среза. SeaweedFS + Iceberg + Polaris, autonomous Factory research, Taxonomy Dream,
Factory reverse requirements, полное assembled-event query API и финальная интеграционная приёмка ещё не реализованы.
Перед последующими изменениями по-прежнему проверять `git status -sb` и diff: working tree общий с другой работой
владельца, reset/overwrite чужих файлов запрещены.

## 10. Порядок продолжения

1. Реализовать SeaweedFS + Iceberg + Polaris integration отдельным этапом, сначала доказав совместимость ClickHouse.
   Текущий pinned `24.8.14` нельзя автоматически считать совместимым с актуальной `DataLakeCatalog` документацией.
2. Принять на реальном isolated stack: SeaweedFS upload/Range/List/Multipart, Iceberg write/commit, Polaris REST,
   все FieldTypes, cold auto → warm never, late-arrival source-set replacement, failed commit non-readiness,
   retry/restart и cross-tenant denial.
3. Добавить frontend-shaped query API, которое возвращает полное `core + applied_modules + lineage + releases`,
   не требуя от frontend самостоятельно сшивать Core и projections.
4. Затем autonomous Factory research, Taxonomy Dream и Factory reverse requirements с собственными live gates.
5. Завершить финальную интеграционную приёмку всех обязательных сценариев без переноса неподтверждённых статусов.

## 11. Что не трогать без явного намерения владельца

- `src/taxonomy_agent/DARK_FACTORY.md` — user-owned untracked architecture source, не коммитить случайно.
- `AUTONOMOUS_RUST_DATA_PLANE_PLAN.md`, `docs/AGENT_WORKBENCH_SPEC*.md`, `docs/agent-workbench-mockup.html` —
  пользовательские наработки.
- `src/logicore_export/` и `src/mpsiem_xp_converter/` — независимые пакеты владельца; не вовлекать в Factory work.
- Любые незакоммиченные файлы в общем working tree — сначала review и проверка владельца, не reset и не overwrite.
