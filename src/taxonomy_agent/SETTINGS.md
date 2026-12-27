# Taxonomy Agent — полный каталог эксплуатационных настроек

Применимо к standalone Taxonomy Agent (Native Factory и MP). Загрузка — общий typed-механизм
`agent_core.settings`; источник — `taxonomy_agent.config.Settings`.

## Правила чтения

- Единый приоритет всей экосистемы: **явный аргумент вызова → process env → выбранный
  env-файл → code default**. Env-файл добавляет значения, но не перекрывает process env.
- `TAXONOMY_ENV_FILE` задаёт env-файл (default `.env`); альтернативный файл не подмешивает
  дефолтный `.env`. Пустое значение файла не переопределяет default.
- Settings immutable и кэшируются по полному env fingerprint + absolute env path +
  `st_mtime_ns`; изменения env/file получают новый объект (test isolation сохраняется).
- Провайдер AI (`PARSER_AI_*`) и блок embeddings (`EMBED_*`) читаются через parser Settings
  **из того же env-файла** — документированная публичная библиотечная поверхность
  (`parser_agent.config`). Полный каталог этих переменных — `src/parser_agent/SETTINGS.md`.
- `TAXONOMY_SEMANTIC_MODE`: явное значение (включая `auto`) важнее parser; незаданное —
  fallback на `PARSER_SEMANTIC_MODE`. `auto`/`semantic` — semantic-режим, `lexical` —
  выключенный embeddings-провайдер (только isolated tests/explicit local mode).
- `TAXONOMY_DATABASE_URL` обязателен для runtime/storage и принимает только
  `postgresql+psycopg` (SQLite fallback удалён).
- `TAXONOMY_MODE=factory|mp` и `TAXONOMY_TARGET_MODE=native|mp` фиксированы на процесс;
  Factory при пустом target выбирает Native и очищает irrelevant MP reference; MP требует
  явные target и `TAXONOMY_REFERENCE` (`config_mode_mismatch` иначе).

## Свои переменные (typed Settings)

### Runtime, режимы и бюджеты

| Env | Default | Ограничение / назначение |
|---|---|---|
| `TAXONOMY_DATABASE_URL` | **нет** | Обязательный `postgresql+psycopg://...` |
| `TAXONOMY_MODE` | `factory` | `factory\|mp`; MP — явный opt-in |
| `TAXONOMY_TARGET_MODE` | пусто | `native\|mp`; Factory default `native`, MP обязателен |
| `TAXONOMY_REFERENCE` | пусто | `mp_siem_8.0\|mp_siem_28.0`, обязателен в MP, очищается в Factory |
| `TAXONOMY_SEMANTIC_MODE` | незадан → `PARSER_SEMANTIC_MODE` | `auto\|lexical\|semantic` |
| `TAXONOMY_AGENT_MAX_MODEL_CALLS` | `160` | `> 0`, бюджет model-вызовов authoring-цикла |
| `TAXONOMY_AGENT_MAX_TOOL_CALLS` | `400` | `> 0` |
| `TAXONOMY_AGENT_DEADLINE_SECONDS` | `3600` | `> 0` |
| `TAXONOMY_AGENT_COMPACT_KEEP_ROUNDS` | `6` | Старые rounds сворачиваются только в model request |
| `TAXONOMY_AGENT_COMPACT_PREVIEW` | `160` | Preview chars; полная история остаётся в trace |

### HTTP и upstream

| Env | Default | Назначение |
|---|---|---|
| `TAXONOMY_API_HOST` | `127.0.0.1` | Bind address; Compose использует `0.0.0.0` внутри контейнера |
| `TAXONOMY_API_PORT` | `8802` | `1..65535` |
| `TAXONOMY_API_BEARER_TOKEN` | `None` | Если задан — обязателен `Authorization: Bearer ...` |
| `TAXONOMY_NORMALIZATION_URL` | `http://127.0.0.1:8801` | Owning Normalization HTTP seam |
| `TAXONOMY_PARSER_URL` | `http://127.0.0.1:8800` | Owning Parser HTTP seam (MP formula metadata) |
| `TAXONOMY_TRACE_DIR` | `tmp/taxonomy-api` | Trace root; Docker `/var/lib/taxonomy-agent/traces` |
| `TAXONOMY_TRACE_RETENTION` | `5` | Artifacts per status |

### Factory persistence и Lakehouse

| Env | Default | Назначение |
|---|---|---|
| `TAXONOMY_FACTORY_ARCHIVE_DIR` | `tmp/taxonomy-factory-archive` | Каталог immutable archive |
| `TAXONOMY_FACTORY_PROJECTION_BACKEND` | `parquet` | `parquet\|iceberg` (root Compose — `iceberg`) |
| `TAXONOMY_CLICKHOUSE_HOST` | `127.0.0.1` | ClickHouse Core host |
| `TAXONOMY_CLICKHOUSE_HTTP_PORT` | `8123` | `1..65535` |
| `TAXONOMY_CLICKHOUSE_USER` | `default` | |
| `TAXONOMY_CLICKHOUSE_PASSWORD` | `None` | Не выводится в API config |
| `TAXONOMY_CLICKHOUSE_DATABASE` | `factory` | Core database |
| `TAXONOMY_CLICKHOUSE_LAKE_DATABASE` | `factory_lake` | Lake database |
| `TAXONOMY_FACTORY_ICEBERG_REST_URI` | `http://127.0.0.1:8181/api/catalog` | Polaris REST catalog |
| `TAXONOMY_FACTORY_ICEBERG_CREDENTIAL` | `root:s3cr3t` | Polaris credential |
| `TAXONOMY_FACTORY_ICEBERG_OAUTH2_SERVER_URI` | `http://127.0.0.1:8181/api/catalog/v1/oauth/tokens` | Polaris OAuth |
| `TAXONOMY_FACTORY_MODULES_WAREHOUSE_URI` | `s3://factory-modules` | Iceberg warehouse |
| `TAXONOMY_FACTORY_S3_ENDPOINT` | `http://127.0.0.1:8333` | SeaweedFS S3 endpoint |
| `TAXONOMY_FACTORY_S3_ACCESS_KEY_ID` | `factory_access` | Static S3 credentials |
| `TAXONOMY_FACTORY_S3_SECRET_ACCESS_KEY` | `factory_secret` | Не выводится в API config |
| `TAXONOMY_FACTORY_S3_REGION` | `us-east-1` | |

Iceberg-набор валидируется вместе (`factory_iceberg_config_invalid` при пустых строках
при `backend=iceberg`).

Общий блок провайдера (из parser Settings, тот же env-файл): `PARSER_AI_MODEL/BASE_URL/
API_KEY/TIMEOUT_SECONDS/TEMPERATURE/MAX_RETRIES/STREAMING`, `EMBED_API_MODEL/BASE_URL/KEY/
TIMEOUT_SECONDS/MAX_RETRIES`, `EMBED_BATCH_SIZE`, `EMBED_SEARCH_TIMEOUT_SECONDS`,
`PARSER_SEMANTIC_MODE` (fallback), `SEARXNG_BASE_URL/TIMEOUT_SECONDS/API_KEY`,
`MP_SIEM_DOCS_DIR` (MP reference поиск).

## Compose-only переменные

Управляют развёртыванием, не читаются Python `Settings`:

| Env | Default | Назначение |
|---|---|---|
| `TAXONOMY_IMAGE` | `taxonomy-agent:local` | Image в root compose |
| `TAXONOMY_API_PUBLISH_PORT` | `8802` | Loopback host port API |
| `TAXONOMY_AGENT_ENV_FILE` / `AGENT_ENV_FILE` | `.env` | env-файл контейнера (compose env_file селектор) |
| `RUNTIME_DATABASE_URL` | — | Root compose раздаёт его как `TAXONOMY_DATABASE_URL` |
| `TAXONOMY_MODE` как project-switch | `factory` | Root compose имя проекта/БД: `log-runtime-${TAXONOMY_MODE}` |

## Caller-controlled defaults (не process env)

- `embedding_client(timeout=None, max_retries=None)` — без явных аргументов берёт
  `EMBED_TIMEOUT_SECONDS`/`EMBED_MAX_RETRIES` из parser Settings.
- Semantic search `limit=5`; mapping search `limit=3`; `all_parsers` opt-in.
- Runtime run/list APIs и анализа — `limit=50`/`100`, callers могут изменить.

## Намеренно code-owned constants

- `TAXONOMY_AGENT_RECURSION_LIMIT = 400` (`agent/__init__.py`) — safety-инвариант цикла;
- закрытые статус-машины case/requirement/dream, каталоги кодов ошибок;
- 10 полей Factory Core v2 и `origin_v1` как обязательная model-authored extension;
- `GIT_COMMIT` — provenance fallback в dream_runner, не эксплуатационная настройка.

Test-only `FACTORY_TEST_CLICKHOUSE_*` / `FACTORY_BENCHMARK_CLICKHOUSE_*` — не production
настройки (isolated ClickHouse/Benchmark прогоны).
