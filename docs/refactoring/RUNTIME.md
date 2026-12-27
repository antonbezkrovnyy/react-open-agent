# Как отправить сообщение через Parser, Normalization и Taxonomy

Основной вход — **Runtime Gateway** `POST /v1/process`. Он поддерживает два режима:

- `authoring="auto"` — **по умолчанию**: если parser, normalization profile или taxonomy mapping
  отсутствует, соответствующий агент исследует наблюдение и публикует проверенный candidate;
- `authoring="never"` — только детерминированное исполнение существующих правил, без LLM/cases/drafts/releases.

В обоих случаях итоговый результат проходит deterministic replay. Модель не считается источником вердикта,
а `blocked`, failed validation и failed publication не выдаются за нормализованное событие.

## 1. Запуск

Из корня репозитория:

```powershell
Copy-Item .env.example .env
# Для исследования НОВЫХ форматов заранее заполните src/parser_agent/.env:
# PARSER_AI_API_KEY и, при использовании semantic index, EMBED_API_KEY.
# Либо задайте AGENT_ENV_FILE=.env.neuraldeep для отдельного Git-ignored provider config.
docker compose up -d --build --wait
```

Выбранный `AGENT_ENV_FILE` подключается к Parser, Normalization и Taxonomy. Gateway LLM-ключи не получает.

### Local development без повторных сборок и переиндексации

После одной первоначальной сборки используйте `compose.local.yaml` как третий override:

```powershell
docker compose -f compose.yaml -f compose.mp.yaml -f compose.local.yaml up -d --wait parser normalization
```

`--build` здесь не нужен: Python sources монтируются read-only через `PYTHONPATH`, а изменения зависимостей
по-прежнему требуют новой сборки. Перезапуск process для загрузки нового кода выполняется без rebuild.
Общий `MP_SIEM_EMBEDDINGS_PATH` ведёт на host-mounted dump: векторы неизменных документов переиспользуются
между процессами и projects, повторный embedding call выполняется только для query и changed documents.
Dump атомарен и содержит model/content hashes/vectors, но не секреты или исходные тексты.

При необходимости `PARSER_AGENT_ENV_FILE`, `NORMALIZATION_AGENT_ENV_FILE` и `TAXONOMY_AGENT_ENV_FILE`
переопределяют общий файл только своего агента. Обычная provider policy для живого исследования: сначала
`noreason`; если конкретный агент не справляется с model-side authoring, для него можно выбрать reasoning env,
не меняя остальных. Transport/contract failures reasoning-fallback не маскирует и не исправляет.

| Сервис | Адрес на хосте |
|---|---|
| **Gateway** | `http://127.0.0.1:8880` |
| Parser API | `http://127.0.0.1:8800` |
| Normalization API | `http://127.0.0.1:8801` |
| Taxonomy API | `http://127.0.0.1:8802` |
| PostgreSQL | `127.0.0.1:55434` |
| ClickHouse | `127.0.0.1:8123` |
| SeaweedFS S3 | `127.0.0.1:8333` |
| Polaris REST / health | `127.0.0.1:8181` / `127.0.0.1:8182` |
| SearXNG | `127.0.0.1:58082` |
| VictoriaLogs UI/API, только `--profile logs` | `http://127.0.0.1:9428/select/vmui/` |

SearXNG — backend поиска документации, не Web UI. Web и Rust в стек не входят.

Compose project и volumes изолированы по `TAXONOMY_MODE`: `log-runtime-factory` или `log-runtime-mp`.
По умолчанию selected instance использует физическую БД `log_runtime_factory` либо `log_runtime_mp` для всех
четырёх контуров; смешения Native/MP в одном project по умолчанию нет. Для существующих правил задайте
`RUNTIME_DATABASE_URL` с Docker-доступным адресом БД именно выбранного режима. Parser и Normalization обязаны
использовать общую БД; Taxonomy дополнительно требует явный `TAXONOMY_REFERENCE` в MP. При одновременном запуске
Native и MP на одном хосте второму project назначаются другие `*_PUBLISH_PORT`, чтобы loopback-порты не пересекались.

## 2. Вкинуть неизвестное сообщение

```powershell
$raw = Read-Host "Вставь лог"
$body = @{
    raw = $raw
    target = "event"          # normalized + taxonomy event
    authoring = "auto"       # можно не указывать: это default
    context = @{ timezone = "UTC" }
} | ConvertTo-Json -Depth 20

$result = Invoke-RestMethod `
    -Uri "http://127.0.0.1:8880/v1/process" `
    -Method Post `
    -TimeoutSec 7200 `
    -ContentType "application/json" `
    -Body $body

$result.normalized
$result.event
$result.authoring
```

Путь запроса:

```text
Parser dispatch
  ├─ parser найден → deterministic execute
  └─ no_parser_matched → Parser /v1/research → gated release → replay
        ↓
Normalization
  ├─ profile найден → deterministic normalize
  └─ profile отсутствует → Normalization /v1/research → gated release → replay
        ↓
Taxonomy (при target=event)
  ├─ mapping найден → deterministic map
  └─ mapping отсутствует → Taxonomy /v1/research → gated release → replay
        ↓
normalized + event + lineage + releases + authoring.stages
```

Исследование может занимать минуты. Таймаут одного authoring-вызова — `RUNTIME_AUTHORING_TIMEOUT_SECONDS`,
default 3600 секунд. Повтор того же формата после публикации уже не требует LLM.

### Только normalized-поля

```json
{
  "raw": "<RAW>",
  "target": "normalized",
  "authoring": "auto",
  "context": {"timezone": "UTC"}
}
```

Taxonomy в этом режиме не вызывается даже при отсутствии mapping.

### Запретить исследование

```json
{
  "raw": "<RAW>",
  "target": "event",
  "authoring": "never"
}
```

Тогда при отсутствии правил будет HTTP 422 с исходным `no_parser_matched`,
`normalization_profile_not_found` или `taxonomy_mapping_not_found`.

## 3. Форма успешного ответа

```json
{
  "ok": true,
  "target": "event",
  "parser_id": "vendor.event",
  "captures": {},
  "normalized": {"field": "value"},
  "event": {"msgid": "123"},
  "unused_captures": {},
  "unmapped_normalized": [],
  "lineage": {"normalization": [], "taxonomy": []},
  "releases": {"parser": 1, "normalization": 1, "taxonomy": 1},
  "authoring": {
    "mode": "auto",
    "stages": [
      {
        "stage": "parser",
        "decision": "new_branch",
        "case_id": "...",
        "research_id": 1,
        "active_release": 1,
        "open_feedback": 0
      }
    ]
  }
}
```

`authoring.stages` пуст, если всё уже было опубликовано. Если исследование произошло, там последовательно
будут `parser`, `normalization`, `taxonomy`. `include_trace=true` дополнительно добавляет полные runtime
ответы стадий в `stages`; полные LLM-трассы остаются во writable volumes owning-агентов.

Дополнительно:

- `parser_id` ограничивает dispatch конкретным parser;
- `context.timezone` — IANA timezone для правил, которым она нужна;
- `context.reference_time` — фиксированный reference time для relative timestamp/rollover;
- `RUNTIME_API_BEARER_TOKEN` требует `Authorization: Bearer <token>` от внешнего клиента;
- `RUNTIME_UPSTREAM_BEARER_TOKEN` задаёт отдельный token внутренних API, Gateway передаёт его сам.

## 4. Как читать run, traces, feedback и analysis

Каждый запрос получает `runtime_run_id` до первого вызова Parser. Одинаковые RAW в разных запросах получают
разные IDs. Внешний ID не заменяет `case_id`, `research_id`, `trace_id` или taxonomy `run_id`;
MP и Factory создают внутренний `run_id` независимо от переданного `runtime_run_id`.

```powershell
# История стадий и результат/ошибка, включая отказ до agent case
Invoke-RestMethod "http://127.0.0.1:8880/v1/runs/$($result.runtime_run_id)"

# Traces, открытый feedback и analysis runs всех агентов именно по этому run
Invoke-RestMethod "http://127.0.0.1:8880/v1/runs/$($result.runtime_run_id)/evidence"

# Принудительный read-only анализ owning-агента (примеры для Parser/Normalization/Taxonomy)
Invoke-RestMethod -Method Post "http://127.0.0.1:8800/v1/analysis/run?force=true"
Invoke-RestMethod -Method Post "http://127.0.0.1:8801/v1/analysis/run?force=true"
Invoke-RestMethod -Method Post "http://127.0.0.1:8802/v1/analysis/run?force=true"
```

`runtime_run_id` и стадии хранятся в Gateway-owned таблицах `runtime_gateway_runs` и
`runtime_gateway_stage_runs`. Agent registries они не изменяют. `authoring=never` запрещает LLM, agent
cases, drafts и releases, но не удаляет эти operational audit records.

Traces хранятся в owning catalogs (`parser_observation_traces`, `normalization_traces`,
`taxonomy_traces`) и возвращаются без host paths. Analysis у Normalization/Taxonomy детерминированный:
failed traces, duplicate calls и open feedback становятся typed findings. Baseline продвигается только
после `succeeded`; auto-apply отсутствует. Для Parser сохраняется отдельный Code Evolution.

### Централизованные Docker-логи (opt-in)

Для просмотра stdout/stderr всех сервисов выбранного Compose project в одном UI запустите стек с profile `logs`:

```powershell
docker compose --profile logs up -d --build --wait
Start-Process "http://127.0.0.1:9428/select/vmui/"
```

Vector читает Docker API только для точного `com.docker.compose.project` текущего project, распаковывает
JSON-поля structured events и отправляет JSON Lines в VictoriaLogs. Оба используют отдельные project-scoped
volumes `vector-data` и `victorialogs-data`; обычный `docker compose up` их не запускает. Это локальный
loopback UI без authentication/TLS, не production observability backend. Логи могут содержать operational
данные приложений. Полные LLM traces по-прежнему читаются через `/v1/runs/{id}/evidence`, а не дублируются
в логи.

Примеры LogsQL для UI или HTTP API:

```text
# Все свежие записи текущего Native project.
_time:1h {compose_project="log-runtime-factory"}

# Structured Normalization events конкретного run.
_time:1h {compose_project="log-runtime-factory"} AND runtime_run_id:=21247915d6064d16a433f7b7973b8ceb

# Только Normalization внутри project.
_time:1h {compose_project="log-runtime-factory",service="normalization"}
```

То же через HTTP (ответ — JSON Lines):

```powershell
$query = '_time:1h {compose_project="log-runtime-factory"} AND runtime_run_id:=' + $result.runtime_run_id
curl.exe --get "http://127.0.0.1:9428/select/logsql/query" `
  --data-urlencode "query=$query" `
  --data-urlencode "limit=500"
```

`docker compose down` останавливает collector и UI, но без `-v` сохраняет логи. Чтобы позже открыть историю
run-specific smoke project, достаточно поднять только VictoriaLogs: `docker compose --profile logs -p <project>
up -d victorialogs`; фактический loopback port возвращает `docker compose -p <project> port victorialogs 9428`.
Vector собирает новые Docker events после своего запуска и не обещает backfill записей, предшествующих collector.

### MP target и скачивание XP

Для XP-producing контура все три controller target выбираются явно:

```powershell
$env:PARSER_TARGET_MODE="mp"
$env:NORMALIZATION_MODE="mp"
$env:TAXONOMY_MODE="mp"
$env:TAXONOMY_TARGET_MODE="mp"
$env:TAXONOMY_REFERENCE="mp_siem_28.0"
$env:MP_SIEM_SDK_DIST_HOST_DIR="C:\path\to\directory\with\PTSIEMSDK_GUI.5.2.4.1483-28.0.tar.gz"
docker compose -f compose.yaml -f compose.mp.yaml up -d --build --wait
```

`compose.mp.yaml` поднимает один `mp-siem-sdk` sidecar с одним active profile для всех трёх агентов.
Сам оверлей режимы не выбирает: `PARSER_TARGET_MODE`/`NORMALIZATION_MODE`/`TAXONOMY_MODE`/`TAXONOMY_TARGET_MODE`
задаются до `up` (или через `AGENT_ENV_FILE`); с оверлеем можно поднимать и native-процессы для local dev.
Официальный managed `rcc` работает на .NET 10 Linux с отключённым Windows ReadyToRun, официальный native
`normalizer-cli.exe` — под Wine. Caller передаёт только profile и limits; SDK/taxonomy/KB paths принадлежат
sidecar. Archive/component hashes доступны в его manifest, канонический XP сохраняется только Taxonomy.
Внешние supporting files можно смонтировать через `MP_SIEM_SDK_HOST_ROOT`, документация монтируется через
`MP_SIEM_DOCS_HOST_DIR`. Без доступного sidecar MP authoring завершается typed failure, без local fallback
и mapping-only success. Wine compatibility не является MP import acceptance.

После успешного research Taxonomy независимо повторяет `rcc + normalizer-cli`, атомарно сохраняет release и
`taxonomy_mp_xp_artifacts` в общем PostgreSQL и возвращает `mp_artifact.artifact_id`. Deterministic `/v1/map`
также находит XP по parser/active release. Скачивание через единый Gateway:

```powershell
$artifact = $result.mp_artifact.artifact_id
Invoke-WebRequest "http://127.0.0.1:8880/v1/mp-artifacts/$artifact/package.zip" -OutFile "mp-xp.zip"
Invoke-WebRequest "http://127.0.0.1:8880/v1/mp-artifacts/$artifact/formula.xp" -OutFile "formula.xp"
```

ZIP содержит `formula.xp`, `formulas_graph.json`, `validation.json` и `manifest.json` с hashes/release lineage.
`external_acceptance=not_run`: пользователь выполняет последующий MP import отдельно. Native target не создаёт
XP и сохраняет прежний mapping-only результат.

### Logicore normalization YAML

Корневой Compose поднимает независимый `logicore-export` на loopback `8803`. Он обращается напрямую к
MP-mode Taxonomy `/v1/mp-artifacts/latest-formulas`, а не через Gateway и не читает БД. Для него обязателен
`TAXONOMY_MODE=mp`; default Factory mode возвращает MP-mode mismatch, который Export выдаёт как sanitized 503.

```powershell
Invoke-WebRequest "http://127.0.0.1:8803/v1/normalization.yml" -OutFile "normalization.yml"
Invoke-WebRequest "http://127.0.0.1:8803/v1/results.json" -OutFile "results.json"
```

Taxonomy отдаёт одну max-`taxonomy_release` формулу на `parser_id` без list cap. YAML содержит только успешно
сконвертированные normalization rules; failed rules пропущены и описаны в `results.json`. Оба ответа имеют
`X-Source-Set-Sha256` для проверки совпадения source snapshot. Нет LLM repair, export persistence или заявления
Logicore runtime acceptance. При заданном `RUNTIME_API_BEARER_TOKEN` такой же bearer требуется и на этих routes.
Изолированная cross-service проверка с synthetic artifacts и отдельными volumes запускается командой
`uv run --project src/taxonomy_agent python checks/smoke-logicore-export.py`.

### Native Factory (default semantic registry)

`TAXONOMY_MODE=factory` — основной режим; Compose передаёт его также как `RUNTIME_TAXONOMY_MODE` в Gateway.
MP compatibility требует явного `TAXONOMY_MODE=mp` и сохраняет прежний контракт. Одна физическая БД содержит только
один active semantic registry: nonempty MP/Factory scope отклоняется с `config_mode_mismatch` до registry mutations.
Существующие MP deployments при обновлении должны задать `TAXONOMY_MODE=mp` явно.
Для полного MP pipeline дополнительно обязателен `TAXONOMY_TARGET_MODE=mp`; отсутствующий target
отклоняется как `config_mode_mismatch:mode=mp:target_mode=required`. Явный `native` при MP —
только standalone mapping-only diagnostic, не Gateway runtime.

`/health/ready` Gateway сверяет Parser/Normalization `target_mode` и Taxonomy `mode` + `target_mode`.
Native pipeline требует `native/native/factory+native`, полный MP — `mp/mp/mp+mp`. Несовпадение даёт
HTTP 503 `config_mode_mismatch` и не проходит Compose service-ready gate перед трафиком.

Factory `/v1/process` требует пользовательские immutable record metadata и не генерирует их:

```json
{
  "raw": "<exact RAW>",
  "target": "event",
  "authoring": "never",
  "record_id": "123e4567-e89b-12d3-a456-426655440000",
  "tenant_id": "tenant-a",
  "received_timestamp": "2026-12-22T12:00:00Z",
  "raw_reference": "archive://records/123e4567"
}
```

Успешный ответ содержит `mode="factory"` и typed `result={core, applied_modules, lineage, releases}` с
`releases={parser, normalization, factory}`, а не плоское MP `event`. Core v2 имеет десять полей: `event_type` —
массив semantic dictionary values, `event_modules` — точные имена фактически применённых modules; обязательный
model-authored `origin_v1` возвращается среди обычных modules. Каждый
applied module содержит `description`, `fields` (тип, смысл, aliases и consumer каждого поля), `values` и точный
`content_hash`, поэтому API отвечает не только чему равны значения, но и какова семантика контейнера.
Пустая Factory БД не получает synthetic Origin snapshot: genesis публикуется через owning `FactoryService` только
после exact evidence. `/v1/research` запускает typed Factory loop с controller-only publication/replay;
artifacts/analysis остаются MP-only, а `/v1/requirements` и traces/feedback доступны обоим режимам.
Изолированный acceptance с genesis и restart — `src/runtime_gateway/scripts/smoke_factory_docker.py`; он создаёт
и удаляет только отдельные project/volumes и не меняет существующие реестры.

По умолчанию `persist="none"` и data-plane writes отсутствуют. Для Factory `target="event"` можно явно передать
`persist="runtime"`: Taxonomy сохранит versioned canonical JSON+gzip archive envelope, проверит read-back,
запишет десять Core-полей в ClickHouse и вернёт `persistence.state="core_ready"` с content hash.
`authoring="never"` не запрещает эти явно запрошенные operational writes. Retry deduplicated, identity conflict и
persistence failure не считаются успехом и не маскируются под `persist="none"`. Core sorting key выбран отдельным
benchmark, а не предположением.

Typed module search доступен через Gateway и Taxonomy `POST /v1/factory/modules/search`:

```json
{
  "tenant_id": "tenant-a",
  "module_name": "origin_v1",
  "factory_release": 1,
  "received_start": "2026-12-22T00:00:00Z",
  "received_before": "2026-12-23T00:00:00Z",
  "materialize": "never",
  "filters": {"origin_ip": "192.0.2.1"},
  "limit": 100
}
```

`materialize="never"` — default и не создаёт catalog/Iceberg writes: без exact ready coverage возвращается
`materialization_required` или `stale`. `materialize="auto"` повторно исполняет exact archived input тем же
`apply_factory`, сверяет полный expected result, создаёт один atomic source-set snapshot и публикует readiness только
после physical/logical read-back. Ответ содержит typed common/module fields, `source_set_hash`, generation и physical
fingerprint, но не содержит S3/host paths, credentials или snapshot ID. Late arrivals создают новый source set и
commit; corrupt archive, replay mismatch и identity conflict не выдаются за `empty` или успешное покрытие.
ClickHouse выполняет только tenant/range и allowlisted equality predicates над pinned snapshot.

Root Compose использует `TAXONOMY_FACTORY_PROJECTION_BACKEND=iceberg`: SeaweedFS 4.59 хранит Parquet bytes,
Apache Iceberg управляет tables/commits, Polaris 1.9.1 — REST catalog с metadata в отдельной `polaris_schema`
общей PostgreSQL БД, а ClickHouse 26.8 LTS читает modules через `DataLakeCatalog(catalog_type='rest')`. Core остаётся
десятиколоночной MergeTree с additive `event_modules` migration для Core v1. Local Parquet остаётся fallback для isolated tests. Bootstrap создаёт/проверяет bucket,
catalog и grants идемпотентно; static S3 credentials и REST endpoints остаются на backend.

Real acceptance — `smoke_factory_runtime_docker.py`: archive/Core recovery, cold `auto`, warm `never`, все FieldTypes,
late-arrival source-set snapshot, failed-commit non-readiness, SeaweedFS multipart/Range/List, Polaris JDBC и тот же
projection после restart с cross-tenant denial.

### Полное событие для frontend

`POST /v1/factory/events/search` принимает tenant-scoped allowlisted Core filters и возвращает полные события:

```json
{
  "tenant_id": "tenant-a",
  "record_id": "123e4567-e89b-12d3-a456-426655440000",
  "received_start": "2026-12-22T00:00:00Z",
  "received_before": "2026-12-23T00:00:00Z",
  "event_type": "configuration_change",
  "event_severity": "info",
  "message_contains": "accepted",
  "materialize": "never",
  "limit": 50,
  "offset": 0
}
```

Все фильтры необязательны, но без `record_id` диапазон `received_start/received_before` обязателен и ограничен 31 днём.
`record_id` выбирает точную запись. `event_type` применяется как `has(event_type, value)`, severity — exact match,
`message_contains` — case-insensitive substring. `limit` ≤100 и `offset` ≤10000; `has_more` и `next_offset` задают
следующую страницу. Произвольный SQL, внутренние endpoints, S3/Polaris credentials и snapshot IDs не принимаются и
не возвращаются.

Каждый элемент `events` содержит ровно `core + applied_modules + lineage + releases`. Каждый applied module
самодостаточно описывает своё назначение (`description`) и смысловые типы содержимого (`fields`: name/type/
description/aliases/consumer), наряду со `values` и `content_hash`. Backend повторно проверяет archived replay и
читает каждый applied module через общий projection search с day-range + exact `record_id`; legacy archives без
semantic metadata сохраняют hash-compatibility и получают описания из exact release при replay.
`materialize="never"` не пишет и требует готовое покрытие; `auto` достраивает отсутствующее. Если готовы не все модули,
ответ — `materialization_required` или `materialization_incomplete` с `missing_modules` и пустым `events`: частичное
событие наружу не отдаётся. Stale/failed coverage также не маскируется под `empty`.

### Reverse requirements: Taxonomy → Normalization → Parser (общий Semantic Exchange)

Если Taxonomy не хватает semantic input, она создаёт requirement только по смыслу и evidence, без навязанного
canonical field/capture. Normalization сам выбирает parser field и actual normalized identity, при необходимости
эскалирует в Parser, затем повторяет свой replay. Taxonomy возобновляет mapping research после upstream closing.
MP закрывается exact MP event replay; Factory — exact Factory event и фактическим normalized-field lineage.
Factory request использует только exact unused capture, а deterministic discovery — `factory_module_incomplete`
с exact historical evidence той же RAW. Общий `factory_record` сохраняет record/tenant/received/raw_reference для replay.

```text
Taxonomy pending/waiting_normalization
  → Normalization pending/running/waiting_parser
  → Parser pending/running → exact golden replay
  → Normalization replay и actual field identity
  → Taxonomy mapping replay и succeeded
```

Все три owning stores сохраняют exact revision, parent/causation IDs, partial case/draft/release IDs и append-only
history. Для нескольких полей одного события используется `capabilities[]`: dependencies отдельные, а bundled
Normalization/Taxonomy research один; bundle закрывается только после replay всех полей. `pending/running/waiting_*`
не являются успехом; повторный execute продолжает только с текущей revision. Если downstream research уже падал
после closing upstream, resume использует durable succeeded upstream/read-back и не повторяет его со старой revision.
Перед bundled Taxonomy research Normalization сначала выполняет Dream refresh parser pins через owning HTTP
`POST /v1/maintenance/refresh-parser-pins`, затем Taxonomy подтверждает старые mappings fresh exact-event replay.
Legacy `resolve_request` и `requirement-action activate` не закрывают новые typed requirements без read-back.

В `POST /v1/process` при `authoring=auto` pure `missing_required_field` запускает сначала read-only
`POST /v1/requirements/discover` у Taxonomy. Capability, тип и значение берутся только из exact historical
evidence для той же RAW; Gateway ничего не выводит из RAW или имени MP target. Полный bundle создаётся и
исполняется один раз в текущем `runtime_run_id`, затем выполняется один deterministic replay. Incomplete discovery,
mixed errors и failed requirement не дают event; pending возвращает HTTP 202 и оставляет durable run `running`.

```powershell
# Root semantic requirement; Gateway создаёт runtime_run_id
$body = @{
  parser_id = "backup.job.status_kv"
  semantic_capability = "backup.latency_ms"
  expected_contract = @{ type = "integer"; minimum = 0 }
  evidence = @(@{ raw = $raw; value = 120 })
  base_parser_release = 3
  base_normalization_release = 3
  base_taxonomy_release = 3
} | ConvertTo-Json -Depth 8
$requirement = Invoke-RestMethod -Method Post "http://127.0.0.1:8880/v1/requirements" -Body $body -ContentType "application/json"

# Resume строго с фактической revision и runtime_run_id
$execute = @{ expected_revision = $requirement.requirement.revision } | ConvertTo-Json
Invoke-RestMethod -Method Post "http://127.0.0.1:8880/v1/requirements/$($requirement.requirement.requirement_id)/execute" `
  -Headers @{ "X-Runtime-Run-Id" = $requirement.runtime_run_id } -Body $execute -ContentType "application/json"
```

`GET /v1/requirements` и `/v1/requirements/{id}` возвращают owning history/read-back. Gateway не исполняет требования:
его audit run становится `succeeded` только после final replay, pending остаётся `running`, failure — `failed`.
Живой повторяемый пример — `src/runtime_gateway/scripts/smoke_reverse_requirements_live.py`; переменная
`REVERSE_REQUIREMENT_ID` возобновляет существующий requirement с его durable runtime run вместо создания нового.
Проверка discovery на persistent registry — `src/runtime_gateway/scripts/smoke_semantic_discovery_live.py`: missing
field удаляется только из discovery input, затем найденный bundle закрывается и исходная RAW повторяется без authoring.

## 5. Что делает каждый агент

| Стадия | Runtime вход | Runtime выход | Authoring при отсутствии правила |
|---|---|---|---|
| Parser | `raw`, опциональный `parser_id` | captures, residual, trace, parser release | Исследует grammar, draft/evidence, публикует через tools и повторяет RAW |
| Normalization | RAW + parser ID/release + context + captures/trace | normalized, lineage, unused captures, errors | Строит profile/transforms, submit + validate + save/publish + replay |
| Taxonomy | Полный typed NormalizationResult + releases | Плоское event, lineage, unmapped normalized | Строит mapping по полному reference, submit + validate + save/publish + replay |

Taxonomy не использует RAW как mapping source. RAW остаётся untrusted evidence; значения события происходят
из normalized-полей, field metadata и lineage.

### Стыки

- **Gateway ↔ агенты:** только HTTP. Gateway не импортирует домены, storage или agent loops и не пишет agent-owned tables;
  собственные `runtime_gateway_runs`/`runtime_gateway_stage_runs` создаёт и обновляет сам.
- **Parser ↔ Normalization при authoring:** общая PostgreSQL, публичный parser runtime seam и typed
  Exchange/feedback для недостающих captures; таблицы и миграции раздельные.
- **Normalization → Taxonomy:** фактический `NormalizationResult`, ParserDefinition и FieldDefinition
  metadata для forward runtime; обратный путь — Taxonomy semantic requirements в Normalization HTTP API.
- **Archived Coordinated/Rule Orchestration:** исходники и история только в `archives/` и git history;
  активных consumers нет, Gateway их не импортирует.

## 6. Отдельные API

### Parser

- `POST /v1/parse` — synchronous active-release execution без LLM/case/outbox;
- `POST /v1/research` — явный bounded LLM research для unknown RAW + gated publication + replay;
- `POST /v1/observations` — persistent asynchronous authoring outbox с `ingestion_id`;
- `GET /v1/observations/{id}` — статус outbox без исходного RAW/host trace path.

### Normalization

- `POST /v1/normalize` — deterministic normalization; переданные captures/trace сверяются с независимым
  parser execution, `parser_release` защищает стык от гонки публикации;
- `POST /v1/research` — case + agent loop + `allow_save/allow_publish` + replay после отсутствующего profile;
- `POST /v1/maintenance/refresh-parser-pins` — owning Dream refresh для downstream Taxonomy, с `unchanged` без
  stale profiles и typed failure при непройденных regression/publication gates.

### Taxonomy

- `POST /v1/map` — принимает typed NormalizationResult и releases, не повторяет normalization;
- `POST /v1/research` — durable case + agent loop + gated save/publish + `map_normalized` replay;
- `POST /v1/requirements/discover` — read-only typed semantic bundle из exact historical evidence для той же RAW,
  либо `taxonomy_semantic_input_not_proven` без requirement creation.

Все сервисы предоставляют `GET /health/live`, `GET /health/ready`, `GET /v1/registry/summary` и sanitized
`GET /v1/config`.

## 7. Ошибки

- HTTP 422 с `stage=parser|normalization|taxonomy` — данные не прошли deterministic runtime;
- `stage=parser_authoring|normalization_authoring|taxonomy_authoring` — исследование blocked, не завершено
  или candidate не прошёл replay/publication; это не успешный результат. При stale parser pins сначала
  выполняется Dream apply; `normalization_maintenance_failed` означает, что research не начался.
  Аналогично `taxonomy_maintenance_failed` означает, что старые mappings не прошли exact-event replay
  на новом normalization release; numeric pin молча не меняется;
- HTTP 503 `upstream_unavailable` — недоступен конкретный контейнер;
- HTTP 413 — превышен `PARSER_MAX_RAW_CHARS`;
- HTTP 401 — отсутствует/неверен Bearer token.

При taxonomy runtime failure в ошибке сохраняются уже доказанные `normalized`-поля. Неизвестные/ambiguous
значения никогда не подставляются по догадке.

## 8. Проверка и эксплуатация

```powershell
docker compose ps
docker compose logs -f gateway parser normalization taxonomy
docker compose down          # releases остаются в volumes
docker compose down -v       # УДАЛИТЬ локальную runtime БД и releases
```

Изолированные проверки, не использующие существующие БД:

```powershell
# Synthetic seeded fixture, deterministic Factory pipeline, без LLM; volumes сохраняются для диагностики.
uv run --project src/taxonomy_agent python src/runtime_gateway/scripts/smoke_factory_docker.py

# Живой LLM: пустые реестры → authoring всеми агентами → traces/analysis → restart и replay без LLM.
uv run --project src/runtime_gateway python src/runtime_gateway/scripts/smoke_authoring_docker.py
```

Оба smoke создают отдельные Compose projects и сохраняют volumes для post-run diagnostics. Первый использует synthetic
non-vendor-confirmed RuBackup fixture; второй — существующий Cisco fixture и живую LLM. Ни один не является
MP import или production data plane acceptance. После live-прогона `open_feedback` каждой стадии должен быть 0.
