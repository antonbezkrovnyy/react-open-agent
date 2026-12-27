# Parser Agent — полный каталог эксплуатационных настроек

Применимо к standalone Parser Agent. `agent_core` содержит только технические механизмы;
модели Parser Registry и coordinated payload здесь не дублируются.

## Правила чтения

- Типизированный источник — `parser_agent.config.Settings`, механизм загрузки — общий
  `agent_core.settings`. Единый приоритет всей экосистемы: **явный аргумент вызова →
  process env → выбранный env-файл → code default** (исторический parser-приоритет
  «файл важнее shell» снят программой унификации конфигурации).
- `PARSER_ENV_FILE` задаёт env-файл (default `.env`); при заданном альтернативном файле
  дефолтный `.env` не подмешивается. Пустое значение файла не переопределяет default.
- Settings immutable и кэшируются по полному env fingerprint + absolute env path + `st_mtime_ns`;
  изменения env/file получают новый объект, поэтому test isolation и runtime reconfiguration сохраняются.
- Parser schema readiness кэшируется per database URL в процессе; намеренные test schema/revision
  changes вызывают `reset_schema_cache()`, а PostgreSQL migration lock действует между процессами.
- CLI `--target-mode` и явный аргумент Python API важнее `PARSER_TARGET_MODE`.
- `PARSER_DATABASE_URL` обязателен для runtime/storage. `PARSER_TARGET_MODE` обязателен для
  любого agent run/factory, API, corpus, ingestion и Dream; неявного `native` больше нет.
- Coordinated Workflow не входит в standalone image и не является третьим parser mode.
- `EMBED_*` — общий провайдер embeddings трёх агентов (parser/normalization/taxonomy);
  AI-провайдер остаётся под `PARSER_AI_*` — этот блок потребляют normalization/taxonomy
  как документированный allowlist-шов.

## Процесс, LLM и embeddings

| Env | Default | Ограничение / назначение |
|---|---|---|
| `PARSER_ENV_FILE` | `.env` | Альтернативный dotenv path; читается из process env |
| `PARSER_TARGET_MODE` | **нет** | Обязательный `native` или `mp` |
| `PARSER_DATABASE_URL` | **нет** | Обязательный `postgresql+psycopg://...` |
| `PARSER_AI_MODEL` | `qwen4-unlim-xl` | Neuraldeep Qwen ∞ XL chat model, 138k context |
| `PARSER_AI_BASE_URL` | `https://api.neuraldeep.ru/v1` | LLM endpoint |
| `PARSER_AI_API_KEY` | `None` | LLM credential; не выводится в API config |
| `PARSER_AI_TIMEOUT_SECONDS` | `120` | `> 0`, timeout одного provider request |
| `PARSER_AI_TEMPERATURE` | `0` | `0..2`; `0` сохраняет deterministic-температуру |
| `PARSER_AI_MAX_RETRIES` | `5` | `>= 0`, provider retries |
| `PARSER_AI_STREAMING` | `true` | Streaming LangChain model |
| `PARSER_SEMANTIC_MODE` | `auto` | `auto` или намеренный `lexical` |
| `EMBED_API_MODEL` | `qwen3-embedding-4b` | Neuraldeep embedding model, 2560 dimensions; provider output проверяется до indexing |
| `EMBED_API_BASE_URL` | `https://api.neuraldeep.ru/v1` | Embedding endpoint; fallback — `PARSER_AI_BASE_URL` |
| `EMBED_API_KEY` | `None` | Embedding credential; fallback — `PARSER_AI_API_KEY` |
| `EMBED_TIMEOUT_SECONDS` | `30` | `> 0`, embedding request timeout |
| `EMBED_MAX_RETRIES` | `2` | `>= 0` |
| `EMBED_BATCH_SIZE` | `32` | `> 0`, документов на indexing batch |
| `EMBED_SEARCH_TIMEOUT_SECONDS` | `8` | `> 0`, query embedding timeout |

## SearXNG / документация

| Env | Default | Назначение |
|---|---|---|
| `SEARXNG_BASE_URL` | `http://127.0.0.1:58081` | Search service URL |
| `SEARXNG_TIMEOUT_SECONDS` | `15` | `> 0` |
| `SEARXNG_API_KEY` | `None` | Опциональный Bearer token |
| `MP_SIEM_DOCS_DIR` | `docs/mp_siem_28.0` в SDK | Корень official reference; Compose override — `/opt/mp-siem/docs` |

## Agent loop, compaction и checkpoints

| Env | Default | Назначение |
|---|---|---|
| `PARSER_AGENT_MAX_MODEL_CALLS` | `40` | `> 0` |
| `PARSER_AGENT_MAX_TOOL_CALLS` | `80` | `> 0` |
| `PARSER_AGENT_DEADLINE_SECONDS` | `600` | `> 0` |
| `PARSER_AGENT_COMPACT_KEEP_ROUNDS` | `6` | Старые rounds сворачиваются только в model request |
| `PARSER_AGENT_COMPACT_PREVIEW` | `160` | Preview chars; полная история остаётся в trace |
| `PARSER_AGENT_CHECKPOINT_INTERVAL` | `10` | Tool calls между checkpoints |
| `PARSER_AGENT_CHECKPOINT_STATE_CACHE` | `32` | Максимум in-process checkpoint states |
| `PARSER_AGENT_CHECKPOINT_CLIP_CHARS` | `500` | Лимит attempt argument/result preview |

## Детерминированный engine и caches

| Env | Default | Назначение |
|---|---|---|
| `PARSER_MAX_RAW_CHARS` | `100000` | Максимум Unicode chars в RAW |
| `PARSER_REGEX_TIMEOUT_SECONDS` | `1` | `> 0`, regex и tree deadline |
| `PARSER_MAX_PARSE_STEPS` | `10000` | Tree executor steps |
| `PARSER_MAX_PARSE_CANDIDATES` | `1000` | Candidate parses |
| `PARSER_MAX_PARSE_BACKTRACKS` | `1000` | Backtracks |
| `PARSER_MAX_JSON_DEPTH` | `64` | JSON nesting default, если codec params не заданы |
| `PARSER_MAX_JSON_FIELDS` | `10000` | JSON field/item budget default |
| `PARSER_DISPATCH_CACHE_SNAPSHOTS` | `32` | Snapshot identity cache capacity |
| `PARSER_DISPATCH_CACHE_RESULTS` | `4096` | Dispatch result cache capacity |
| `PARSER_VALIDATION_CACHE_RESULTS` | `32` | Успешные pure validation reports; failures не кэшируются |

Все budget values, влияющие на результат, входят в dispatch execution fingerprint.
Явные `max_depth`/`max_fields` в codec params важнее process defaults.

## Persistent ingestion

| Env | Default | Назначение |
|---|---|---|
| `PARSER_INGESTION_INTERVAL_SECONDS` | `5` | `> 0`, worker polling |
| `PARSER_INGESTION_BATCH_LIMIT` | `100` | `> 0`, записей за batch |
| `PARSER_INGESTION_STALE_AFTER_SECONDS` | `3600` | `> 0`, running lease |
| `PARSER_INGESTION_MAX_ATTEMPTS` | `2` | `> 0`, затем `dead_letter` |
| `PARSER_INGESTION_RETRY_SECONDS` | `60` | `> 0`, delay после первой ошибки |
| `PARSER_INGESTION_MAX_PENDING` | `10000` | Backpressure **per target mode** |
| `PARSER_INGESTION_TRACE_DIR` | `tmp/ingestion` | Trace root; далее `<native|mp>/<id>.trace.jsonl` |
| `PARSER_TRACE_PATH` | `tmp/bricks.traces.jsonl` | Default observation JSONL; DB остаётся источником analyzer input |
| `PARSER_OBSERVATION_TRACE_RETENTION` | `5` | Последние succeeded и failed traces по отдельности |

Ingestion identity v2 вычисляется из `(target_mode, raw)`. Старые записи после миграции
получают `target_mode=native`; существующий legacy `canonical_hash(raw)` переиспользуется без
создания дубликата. Новые native и mp задачи для одной RAW не дедуплицируются вместе.
Downgrade `0009` отказывается при любых non-native rows: их нужно осознанно экспортировать/удалить,
а не молча превращать в native. Enqueue serialized per target и проверяет dedup до backpressure.

## HTTP API

Серверные зависимости находятся в `parser-agent[api]`; другие агенты не наследуют их через
Parser Registry library. Образ выбирает `--extra api`, локальный dev `uv sync` ставит их для tests.

| Env | Default | Назначение |
|---|---|---|
| `PARSER_API_HOST` | `127.0.0.1` | Bind address для local `uv`; Compose использует `0.0.0.0` внутри контейнера |
| `PARSER_API_PORT` | `8800` | `1..65535` |
| `PARSER_API_WORKER_ENABLED` | `true` | Явный in-process ingestion worker |
| `PARSER_API_BEARER_TOKEN` | `None` | Если задан — обязателен `Authorization: Bearer ...` |

Compose публикует API только на `127.0.0.1`. Для сетевого exposure нужны отдельные
authn/authz/TLS/reverse-proxy решения; текущий контур этого не заявляет.

Endpoints:

- `GET /health/live`, `GET /health/ready`;
- `POST /v1/observations` с `{"raw": "..."}`;
- `GET /v1/observations/{ingestion_id}`;
- `GET /v1/registry/summary`;
- `GET /v1/config` — sanitized values; credentials — booleans, все DSN/URLs — `<redacted>`.

API не возвращает исходный RAW или host trace path в observation responses.

## Dream и trace analysis

| Env | Default | Назначение |
|---|---|---|
| `PARSER_DREAM_AUTO` | `false` | Автоматический review после corpus |
| `PARSER_DREAM_APPLY_AUTO` | `false` | Автоматический apply; не включается скрыто через watch |
| `PARSER_DREAM_REVIEW_PARSERS` | `3` | Порог новых parser IDs для Dream |
| `PARSER_DREAM_INTERVAL_SECONDS` | `60` | Watch interval и watch review-age interval |
| `PARSER_DREAM_MAX_AGE_SECONDS` | `86400` | Baseline age для не-watch scheduler calls |
| `PARSER_DREAM_MAX_ATTEMPTS` | `2` | Попытки до dead_letter |
| `PARSER_DREAM_STALE_AFTER_SECONDS` | `3600` | Pending/running lease |
| `PARSER_DREAM_BACKOFF_MIN_SECONDS` | `60` | Начальный dead-letter backoff |
| `PARSER_DREAM_BACKOFF_MAX_SECONDS` | `3600` | Верхний backoff; не меньше min |
| `PARSER_DREAM_RUN_SCAN_LIMIT` | `1000` | Максимум runs при recovery/dead-letter scan |
| `PARSER_TRACE_ANALYSIS_THRESHOLD` | `5` | Новых parser IDs до read-only analysis |
| `PARSER_TRACE_ANALYSIS_RETENTION` | `5` | Succeeded и failed traces на analyzer input |
| `PARSER_TRACE_ANALYSIS_MAX_FEEDBACK` | `100` | Open feedback items на input |
| `PARSER_TRACE_ANALYSIS_MAX_ERRORS` | `20` | Сохраняемых error events на trace projection |
| `PARSER_TRACE_ANALYSIS_MAX_DUPLICATES` | `20` | Duplicate calls на projection |
| `PARSER_TRACE_ANALYSIS_CLIP_CHARS` | `4000` | Общий clip limit |
| `PARSER_TRACE_ANALYSIS_RAW_CHARS` | `2000` | RAW preview limit |
| `PARSER_TRACE_ANALYSIS_ARGUMENT_CHARS` | `2000` | Duplicate tool argument limit |
| `PARSER_TRACE_ANALYSIS_FEEDBACK_EVIDENCE_CHARS` | `1000` | Feedback evidence item limit |
| `PARSER_TRACE_ANALYSIS_FEEDBACK_EVIDENCE_LIMIT` | `5` | Evidence items на feedback |
| `PARSER_RUN_NAME` | `bricks-local` | Default corpus run/progress name |

Dream locks, baselines и dead-letter backoff разделены по `native|mp`. Code Evolution analyzer
остаётся read-only; Dream не изменяет код агента.

## Compose-only переменные

Они управляют развёртыванием, а не читаются Python `Settings`:

| Env | Default | Назначение |
|---|---|---|
| `PARSER_IMAGE` | `parser-agent:local` | Единый image для API/CLI/workers |
| `PARSER_POSTGRES_PUBLISH_PORT` | `55433` | Loopback host port PostgreSQL; shared/legacy использует `55432` |
| `PARSER_SEARXNG_PUBLISH_PORT` | `58081` | Loopback host port SearXNG; shared/legacy использует `58080` |
| `PARSER_API_PUBLISH_PORT` | `8800` | Loopback host port API |
| `PARSER_DOCKER_DATABASE_URL` | внутренний `postgres:5432/parser` | Опциональный external DB DSN для контейнеров |
| `MP_SIEM_DOCS_HOST_DIR` | `../../docs/mp_siem_28.0` | Read-only host docs mount |
| `MP_SIEM_SDK_HOST_ROOT` | `./docker/mp-sdk` | Read-only sidecar supporting-files mount |
| `MP_SIEM_SDK_DIST_HOST_DIR` | `./docker/mp-sdk` | Каталог с official SDK tar.gz только для сборки sidecar |
| `PARSER_MP_SDK_BEARER_TOKEN` | пусто | Optional bearer standalone Parser ↔ sidecar |

MP-оверлей (`compose.mp.yaml`) задаёт deployment-дефолты, отличные от кодовых:
`PARSER_AGENT_MAX_TOOL_CALLS=400` (кодовый default 80 — MP authoring длиннее) и
`MP_SIEM_SDK_PROFILE` из собственной переменной; root-оверлей берёт профиль из
`TAXONOMY_REFERENCE` (D-P5, один селектор reference на весь MP-контур).

## Официальный MP SIEM SDK

Эти значения читает независимый `mp_siem_sdk`, а не `agent_core`. При сборке parser agent они
явно передаются из process env или выбранного `PARSER_ENV_FILE` в `os.getenv`-based SDK adapter;
дефолтный `.env` не подмешивается при alternate file. MP mode не подменяет их эмуляцией;
отсутствие обязательных paths даёт typed `mp_sdk_config_invalid`.

| Env | Default |
|---|---|
| `MP_SIEM_SDK_URL` | `None`; явный remote sidecar URL, без fallback на local execution |
| `MP_SIEM_SDK_PROFILE` | **обязателен в remote mode**: `mp_siem_8.0` или `mp_siem_28.0` |
| `MP_SIEM_SDK_API_BEARER_TOKEN` | `None`; optional bearer для sidecar, не входит в request/fingerprints |
| `MP_SIEM_SDK_NORMALIZER_CLI` | **обязателен для official runtime** |
| `MP_SIEM_SDK_RCC` | **обязателен для official compile** |
| `MP_SIEM_SDK_TAXONOMY` | **обязателен** |
| `MP_SIEM_SDK_KB` | **обязателен** |
| `MP_SIEM_SDK_SCHEMA` | `None` |
| `MP_SIEM_SDK_APPENDIX` | `None` |
| `MP_SIEM_SDK_LIB_PATH` | `None` |
| `MP_SIEM_SDK_DOTNET_ROOT` | `None` |
| `MP_SIEM_SDK_TIMEOUT_SECONDS` | `30` |
| `MP_SIEM_SDK_OVERALL_TIMEOUT_SECONDS` | `120` |
| `MP_SIEM_SDK_PROCESS_RETRIES` | `2` |
| `MP_SIEM_SDK_RETRY_BACKOFF_SECONDS` | `0.2` |
| `MP_SIEM_SDK_MAX_CASES` | `100` |
| `MP_SIEM_SDK_MAX_FORMULA_BYTES` | `1000000` |
| `MP_SIEM_SDK_MAX_RAW_BYTES` | `1000000` |
| `MP_SIEM_SDK_MAX_GRAPH_BYTES` | `64000000` |
| `MP_SIEM_SDK_MAX_SUPPORT_FILE_BYTES` | `16000000` |
| `MP_SIEM_SDK_MAX_OUTPUT_BYTES` | `16000000` |
| `MP_SIEM_SDK_TRACE_REJECTED_ONLY` | `true` |
| `MP_SIEM_SDK_MANIFEST` | `None`; sidecar-only path к manifest сборки |
| `MP_SIEM_SDK_API_HOST` / `MP_SIEM_SDK_API_PORT` | sidecar-only bind адрес/порт |
| `MP_SIEM_EMBEDDINGS_PATH` | путь к локальным embeddings MP reference; compose.local задаёт для Qwen |

## Caller-controlled defaults (не process env)

Эти hardcoded defaults уже являются аргументами публичных функций/тулов и переопределяются
вызовом; они не дублируются в env без потребителя.

| Вызов | Defaults |
|---|---|
| `web_search` / `searxng_search` | `limit=5`; core допускает `1..10` |
| `semantic.search` | `limit=5` |
| `search_components` | `mode=hybrid`, `limit=12`; semantic oversampling `max(20, limit)` |
| `probe_components` | `limit=30`, `deadline_seconds=3.0` |
| `next_components` | `limit=8`, `deadline_seconds=3.0` |
| Parser inspection semantic boost | `limit=6` |
| `search_mp_siem_reference` | `limit=8`, `snippet_chars=500` |
| `get_mp_siem_reference_page` | `offset=0`, `limit_chars=6000` |
| Runtime run/list APIs | Обычно `limit=50`; findings/ingestion `100`; callers могут изменить |
| Dream capture-mutation review | `limit=100`, не более `10` probes на parser |
| Localization/report text clip | `4000` символов |

## Намеренно code-owned constants

Это не скрытые эксплуатационные настройки, а safety/contract invariants. Они перечислены здесь,
но не выносятся в env, чтобы конфигурация не могла незаметно ослабить публичный контракт:

- websearch privacy: query максимум `300` chars, запрет новых строк, known RAW и IPv4/IPv6;
  `safesearch=0` и `language=all` — fixed search semantics, не разрешение отправлять RAW;
- pattern compile cache `4096`, reference expansion depth `20`;
- tree suffix-cache capacity `4096`, source-size limit `4096`;
- Dream artifacts: последние `5` succeeded и `5` failed/dead_letter/interrupted; pinned не удаляются;
- закрытые status/error vocabularies, CEF field set, Tree DSL, Pydantic domain defaults;
- retry mutation guards, append-only evidence rules, release version-zero rules;
- SVG layout dimensions и presentation constants `parser-visualize`.

Test-only переменные `PARSER_WRITE_PROMPT_GOLDENS=1` и `PYTEST_XDIST_WORKER` не являются
production настройками. `GIT_COMMIT` используется только как provenance fallback, если git недоступен.
