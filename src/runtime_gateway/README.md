# Runtime Gateway

Единый синхронный вход для опубликованных releases:

```text
POST /v1/process
  → Parser POST /v1/parse
  → Normalization POST /v1/normalize
  → Taxonomy POST /v1/map (при target=event)
```

Gateway не импортирует код агентов и сам не изменяет БД. Известные сообщения обрабатываются без LLM.
В режиме `authoring="auto"` отсутствующие parser/profile/mapping исследуются через owning HTTP
`/v1/research` с обычными validation/publication gates; `authoring="never"` отключает исследование.
Полное руководство, примеры запросов/ответов, ошибки и эксплуатация — `docs/refactoring/RUNTIME.md`.

## Наблюдаемость

Каждый `/v1/process` создаёт `runtime_run_id` до первого upstream call. Одинаковые RAW в разных вызовах
получают разные IDs. Даже deterministic path и отказ до создания agent case остаются в Gateway-owned store.

- `GET /v1/runs` — список запусков;
- `GET /v1/runs/{runtime_run_id}` — результат/ошибка и stage attempts;
- `GET /v1/runs/{runtime_run_id}/evidence` — traces, open feedback и analysis runs всех агентов по exact ID;
- `POST {agent}/v1/analysis/run?force=true` — forced read-only analysis в owning-агенте;
- `GET {agent}/v1/traces?runtime_run_id=...` — owning traces без host paths.

Опциональный `docker compose --profile logs up -d --build --wait` добавляет Vector + VictoriaLogs UI на
`http://127.0.0.1:9428/select/vmui/`. Vector собирает Docker stdout/stderr только текущего Compose project;
structured `runtime_run_id` можно фильтровать через LogsQL. Данные и disk buffer живут в project-scoped volumes.
Это локальный loopback UI без production authentication/TLS. Примеры запросов — `docs/refactoring/RUNTIME.md`.

`runtime_run_id` не заменяет agent-local `case_id`, `research_id` или taxonomy `run_id`; все ссылки
возвращаются раздельно.

В `TAXONOMY_TARGET_MODE=mp` успешный authoring дополнительно возвращает durable `mp_artifact`. Точные
`formula.xp`, `formulas_graph.json`, `validation.json` и ZIP скачиваются через
`GET /v1/mp-artifacts/{artifact_id}/...`; bytes принадлежат Taxonomy DB, Gateway их только проксирует.
MP import acceptance не заявляется. Подробный контракт — `docs/refactoring/RUNTIME.md`.

## Настройки

`RUNTIME_TAXONOMY_MODE=factory|mp` (default `factory`) выбирает полный pipeline.
`/health/ready` сверяет его с modes Parser/Normalization/Taxonomy; полный MP требует
`target_mode=mp` у всех и не принимает standalone mapping-only Taxonomy. Несовпадение —
HTTP 503 `config_mode_mismatch`, поэтому Compose readiness не пропускает mismatched stack.

| Env | Default | Назначение |
|---|---|---|
| `RUNTIME_API_HOST` | `127.0.0.1` | Listen host; в Docker Compose явно `0.0.0.0` |
| `RUNTIME_API_PORT` | `8880` | Listen port |
| `RUNTIME_API_BEARER_TOKEN` | пусто | Опциональный внешний Bearer token |
| `RUNTIME_UPSTREAM_BEARER_TOKEN` | пусто | Общий token для трёх внутренних API |
| `RUNTIME_PARSER_URL` | `http://127.0.0.1:8800` | Parser API base URL |
| `RUNTIME_NORMALIZATION_URL` | `http://127.0.0.1:8801` | Normalization API base URL |
| `RUNTIME_TAXONOMY_URL` | `http://127.0.0.1:8802` | Taxonomy API base URL |
| `RUNTIME_STATE_DATABASE_URL` | обязателен | Gateway-owned run store; Compose использует selected-mode PostgreSQL |
| `RUNTIME_UPSTREAM_TIMEOUT_SECONDS` | `30` | Таймаут обычного upstream HTTP call |
| `RUNTIME_AUTHORING_TIMEOUT_SECONDS` | `3600` | Таймаут одного `/v1/research` вызова |

Compose дополнительно использует `RUNTIME_*_PUBLISH_PORT`, `RUNTIME_POSTGRES_PUBLISH_PORT` и опциональный
`RUNTIME_DATABASE_URL`; они описаны в корневом `.env.example`.

## Проверки

```powershell
uv run ruff check .
uv run pyright
uv run pytest -q -m "not db"  # config/container tests, no DB connection
uv run pytest -q -m db        # unique disposable PostgreSQL DB per runtime test
```

Из корня — изолированные Docker end-to-end:

```powershell
# Vector → VictoriaLogs: ingestion, project isolation и UI без LLM/agent builds.
uv run --project src/runtime_gateway python src/runtime_gateway/scripts/smoke_logs_docker.py

# Synthetic fixture: deterministic pipeline без LLM.
uv run --project src/taxonomy_agent python src/runtime_gateway/scripts/smoke_factory_docker.py

# Живой LLM: пустые реестры → исследование тремя агентами → replay без LLM.
uv run --project src/runtime_gateway python src/runtime_gateway/scripts/smoke_authoring_docker.py
```
