# Normalization Agent — полный каталог эксплуатационных настроек

Применимо к standalone Normalization Agent. Загрузка — общий typed-механизм
`agent_core.settings`; источник — `normalization_agent.config.Settings`.

## Правила чтения

- Единый приоритет всей экосистемы: **явный аргумент вызова → process env → выбранный
  env-файл → code default**. Env-файл добавляет значения, но не перекрывает process env.
- `NORMALIZATION_ENV_FILE` задаёт env-файл (default `.env`); альтернативный файл не
  подмешивает дефолтный `.env`. Пустое значение файла не переопределяет default.
- Settings immutable и кэшируются по полному env fingerprint + absolute env path +
  `st_mtime_ns`; изменения env/file получают новый объект (test isolation сохраняется).
- Провайдер AI (`PARSER_AI_*`) и блок embeddings (`EMBED_*`) читаются через parser
  Settings **из того же env-файла** — документированная публичная библиотечная поверхность
  (`parser_agent.config`), не импорт внутренностей. Полный каталог этих переменных —
  `src/parser_agent/SETTINGS.md`.
- `NORMALIZATION_SEMANTIC_MODE`: явное значение (включая `auto`) важнее parser;
  незаданное — fallback на `PARSER_SEMANTIC_MODE` (завязка check-скриптов и conftest).
  `auto`/`semantic` — semantic-режим, `lexical` — выключенный embeddings-провайдер.
- `NORMALIZATION_DATABASE_URL` обязателен для runtime/storage и принимает только
  `postgresql+psycopg` (SQLite fallback удалён).
- `NORMALIZATION_MODE=native|mp` фиксирован на процесс; MP включает только явное значение.

## Свои переменные (typed Settings)

| Env | Default | Ограничение / назначение |
|---|---|---|
| `NORMALIZATION_DATABASE_URL` | **нет** | Обязательный `postgresql+psycopg://...` |
| `NORMALIZATION_MODE` | `native` | `native\|mp` на процесс; MP — явный opt-in |
| `NORMALIZATION_SEMANTIC_MODE` | незадан → `PARSER_SEMANTIC_MODE` | `auto\|lexical\|semantic` |
| `NORMALIZATION_AGENT_MAX_MODEL_CALLS` | `40` | `> 0`, бюджет model-вызовов authoring-цикла |
| `NORMALIZATION_AGENT_MAX_TOOL_CALLS` | `80` | `> 0` |
| `NORMALIZATION_AGENT_DEADLINE_SECONDS` | `600` | `> 0`; root Compose задаёт `3600` для runtime-контура |
| `NORMALIZATION_AGENT_COMPACT_KEEP_ROUNDS` | `6` | Старые rounds сворачиваются только в model request |
| `NORMALIZATION_AGENT_COMPACT_PREVIEW` | `160` | Preview chars; полная история остаётся в trace |
| `NORMALIZATION_API_HOST` | `127.0.0.1` | Bind address; Compose использует `0.0.0.0` внутри контейнера |
| `NORMALIZATION_API_PORT` | `8801` | `1..65535` |
| `NORMALIZATION_API_BEARER_TOKEN` | `None` | Если задан — обязателен `Authorization: Bearer ...` |
| `NORMALIZATION_PARSER_URL` | `http://127.0.0.1:8800` | Owning Parser HTTP seam |
| `NORMALIZATION_TRACE_DIR` | `tmp/normalization-api` | Trace root; Docker `/var/lib/normalization-agent/traces` |
| `NORMALIZATION_TRACE_RETENTION` | `5` | Artifacts per status |

Общий блок провайдера (из parser Settings, тот же env-файл): `PARSER_AI_MODEL/BASE_URL/
API_KEY/TIMEOUT_SECONDS/TEMPERATURE/MAX_RETRIES/STREAMING`, `EMBED_API_MODEL/BASE_URL/KEY/
TIMEOUT_SECONDS/MAX_RETRIES`, `EMBED_BATCH_SIZE`, `EMBED_SEARCH_TIMEOUT_SECONDS`,
`PARSER_SEMANTIC_MODE` (fallback), `SEARXNG_BASE_URL/TIMEOUT_SECONDS/API_KEY`.

## Compose-only переменные

Управляют развёртыванием, не читаются Python `Settings`:

| Env | Default | Назначение |
|---|---|---|
| `NORMALIZATION_IMAGE` | `normalization-agent:local` | Image в root compose |
| `NORMALIZATION_API_PUBLISH_PORT` | `8801` | Loopback host port API |
| `NORMALIZATION_AGENT_ENV_FILE` / `AGENT_ENV_FILE` | `.env` | env-файл контейнера (compose env_file селектор) |
| `RUNTIME_DATABASE_URL` | — | Root compose раздаёт его как `NORMALIZATION_DATABASE_URL` |

## Caller-controlled defaults (не process env)

- `embedding_client(timeout=None, max_retries=None)` — без явных аргументов берёт
  `EMBED_TIMEOUT_SECONDS`/`EMBED_MAX_RETRIES` из parser Settings.
- Runtime run/list APIs и анализа — `limit=50`/`100`, callers могут изменить.
- Semantic search `limit=5`.

## Намеренно code-owned constants

- `NORMALIZATION_AGENT_RECURSION_LIMIT = 400` (`agent/__init__.py`) — safety-инвариант цикла; поднят с 200
  по живому прогону MP-композиций (28-29.12): сложные профили сходились (validate ok=True) на ~200-м шаге
  и гибли перед публикацией; parity с таксономией (400), время по-прежнему ограничено
  `NORMALIZATION_AGENT_DEADLINE_SECONDS`;
- закрытые статус-машины case/requirement/dream, каталоги кодов ошибок;
- `GIT_COMMIT` — provenance fallback в dream_runner, не эксплуатационная настройка.

Test-only `NORMALIZATION_WRITE_PROMPT_GOLDENS` / `NORMALIZATION_WRITE_ENGINE_GOLDENS` —
не production настройки.
