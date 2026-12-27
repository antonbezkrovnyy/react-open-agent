# mp-siem-sdk

Независимый adapter официальных MP SIEM `rcc` и `normalizer-cli` для parser, normalization и
taxonomy. Пакет не реализует XP и не заменяет официальный runtime.

## Возможности

- `MpSiemSdk.validate(formula, evidence, config)` сохраняет прежний one-call контракт:
  - записывает formula во временную изолированную папку и вызывает `rcc --lang=normalization`;
  - для нескольких RAW использует official streaming batch: один normalization process на evidence-batch,
    точное сопоставление normalized/rejected JSONL по исходному `body`, сверка статистики и один batch trace
    с секциями `#N`; при неполном/несогласованном output выполняется fallback к изолированным indexed cases.
    Trace по умолчанию нужен только rejected/error outcomes (trace stdout не подменяет normalized JSON,
    для normalized events второй процесс не создаётся);
  - ограничивает formula/RAW/graph/output bytes, число cases, каждый процесс и общий deadline;
  - возвращает typed `MpValidationReport` с per-stage timings, config/environment fingerprints,
    graph/replay результатами, per-case events, exit code/stderr, exact `field_diffs` и bounded
    `diagnostics` (stdout/stderr непрерывно дренируются reader threads с bounded head+tail; trailing
    runtime statistics сохраняются без неограниченного роста памяти или capture-файлов).
- Раздельные `compile_formula()`, `replay()` и `compare()` передают `MpGraphArtifact` с graph bytes
  только через контроллер. Bounded LRU caches повторно используют compile и expectation-independent
  replay: изменение `expect`/`expected_event` не запускает SDK повторно. Ключи включают содержимое
  supporting files и runtime environment fingerprints.
- `MpReferenceSearch.search(query)` — bounded tokenized search по полной локальной
  документации: exact title/section boosts, AND, ranked OR fallback, result pagination
  и source offsets для видимо ограниченных snippets. `get_page()` возвращает Unicode-correct pages
  с `next_offset`/`previous_offset`/`truncated`; immutable manifest/document snapshots кешируются.
  Опциональный injected embedding provider добавляет hybrid ranking с Euclidean/finite vector checks,
  обновлением changed documents и model+endpoint+credential-hash cache identity; `provider_mode` честно
  сообщает `lexical`, `hybrid` или `lexical_fallback:<диагноз>`. Index batches ограничены 32 documents и
  100k символов. `MP_SIEM_EMBEDDINGS_PATH` включает атомарный persistent dump с model/content hashes/vectors:
  неизменённые documents не отправляются в embedding API повторно, changed documents переиндексируются точечно.
- `config_from_env()` — конфигурация SDK путей и resource limits контроллера, без передачи host paths модели.
- Process-wide `get_mp_siem_sdk()` и `get_reference_search()` переиспользуют caches между всеми тремя
  агентами; `reset_shared_instances()` предназначен только для изолированных тестов.

Нет собственного XP parser/interpreter, LLM loop, БД, таблиц или скрытых defaults.

## Agent tools

Controller-owned target modes:

- `native` (default) — MP tools и MP addenda отсутствуют, SDK не создаётся;
- `mp` — `search_mp_siem_reference`, `get_mp_siem_reference_page`, `validate_mp_formula`, `mp_formula` и `mp_task`.

`get_mp_siem_reference_page` выдаёт полный документ/секцию с pagination вместо повторных поисковых запросов.
`mp_formula` сохраняется в обычной MP case-form; coordinated mode и его closed payloads удалены.

Разделение ответственности:

- parser — TEXT/captures/applicability;
- normalization — expressions и типы значений;
- taxonomy — MP fields, Enum, categories и assignments.

## Конфигурация окружения

Обязательные:

```text
MP_SIEM_SDK_NORMALIZER_CLI = /path/to/normalizer-cli[.exe]
MP_SIEM_SDK_RCC           = /path/to/rcc[.exe]
MP_SIEM_SDK_TAXONOMY      = /path/to/taxonomy.json
MP_SIEM_SDK_KB            = /path/to/knowledge-base
MP_SIEM_DOCS_DIR          = /path/to/docs/mp_siem_28.0
```

Опциональные:

```text
MP_SIEM_SDK_SCHEMA        = /path/to/schema.json
MP_SIEM_SDK_APPENDIX      = /path/to/appendix.xp
MP_SIEM_SDK_LIB_PATH      = /path/to/macros
MP_SIEM_SDK_DOTNET_ROOT   = /path/to/dotnet
MP_SIEM_SDK_TIMEOUT_SECONDS = 30
MP_SIEM_SDK_OVERALL_TIMEOUT_SECONDS = 120
MP_SIEM_SDK_PROCESS_RETRIES = 2
MP_SIEM_SDK_RETRY_BACKOFF_SECONDS = 0.2
MP_SIEM_SDK_MAX_CASES = 100
MP_SIEM_SDK_MAX_FORMULA_BYTES = 1000000
MP_SIEM_SDK_MAX_RAW_BYTES = 1000000
MP_SIEM_SDK_MAX_GRAPH_BYTES = 64000000
MP_SIEM_SDK_MAX_SUPPORT_FILE_BYTES = 16000000
MP_SIEM_SDK_MAX_OUTPUT_BYTES = 16000000
MP_SIEM_SDK_TRACE_REJECTED_ONLY = true
```

Transient `mp_sdk_process_failed:*` и `mp_sdk_timeout:*` получают до `process_retries` дополнительных
попыток с exponential backoff внутри общего deadline. Формульные `mp_sdk_rcc_failed`, evidence rejection,
semantic mismatch и malformed output не повторяются. Compile/replay reports содержат `attempts` только
когда потребовался retry; у validation attempts разделены по стадиям, у remote transport — отдельно.

### Remote sidecar

Для shared MP Compose все три агента используют один sidecar. В remote mode `config_from_env()`
принимает только profile и resource limits; локальные executable/KB paths не требуются:

```text
MP_SIEM_SDK_URL = http://mp-siem-sdk:8870
MP_SIEM_SDK_PROFILE = mp_siem_28.0  # либо mp_siem_8.0 после official 8.0 artifacts
MP_SIEM_SDK_API_BEARER_TOKEN = optional
```

Sidecar предоставляет `GET /health/ready` и `POST /v1/validate|compile|replay|compare`. Один instance
имеет один active profile; server-side executable/taxonomy/KB paths не принимаются от caller. Graph bytes
передаются Base64 только в transport и восстанавливаются как `MpGraphArtifact`. Canonical XP по-прежнему
сохраняет Taxonomy в `taxonomy_mp_xp_artifacts`; sidecar БД и formula store не имеет.

`Dockerfile` — единственный образ с .NET 10 Linux, Wine и официальным SDK. Entrypoint выполняет
`rcc --version` и `normalizer-cli --version` до readiness, чтобы инициализация Wine prefix не расходовала
timeout первого replay. `compose.mp.yaml` подключает sidecar ко всем трём агентам; Native Compose его не использует. Для сборки задайте
`MP_SIEM_SDK_DIST_HOST_DIR` на каталог с `PTSIEMSDK_GUI.5.2.4.1483-28.0.tar.gz` и запустите:

```powershell
docker compose -f compose.yaml -f compose.mp.yaml up -d --build --wait
```

Подтверждённый sidecar smoke `tmp/sidecar-smoke-19cc1e2b/summary.json`: direct official replay,
отдельные agent-facing replay Parser/Normalization/Taxonomy, 3 concurrent clients и повтор после
restart — все `ok=true` с exact positive и двумя rejected cases. Это не MP import acceptance и не
полный live/corpus acceptance.

Если `schema`/`appendix` не заданы, используются `{}` и пустой файл соответственно. Это подходит
для текущего closed subset без табличных списков и automatic host assignment, но не должно молча
применяться к правилам, которым эти файлы нужны.

## Результат

`MpValidationReport` содержит:

- `ok` — graph и все expected replay outcomes успешны;
- `graph_ok` — `rcc` собрал graph;
- `replay_ok` — все normalizer-cli cases совпали с ожиданиями;
- `errors` со стабильными кодами (`mp_sdk_timeout:<stage>`, filesystem/config/process/output) и
  `diagnostics` с точными official compiler/runtime messages;
- отфильтрованные `warnings` без успешных `Total warnings: 0` summaries;
- SHA-256 formula/graph, config/environment fingerprints, `timings_ms` и `cache_hits`;
- per-case `status`, `expected_event`, `actual_event`, `error`, `field_diffs`, `exit_code`, bounded
  `stderr`/trace diagnostics и duration;
- `external_acceptance = "not_run"` — MP import и vendor coverage не выдумываются.

`Build success` от `rcc` не является semantic acceptance. Успешный replay не является MP import
acceptance или vendor-confirmed coverage.

## Проверки

```powershell
uv sync
just test
uv run python tmp\smoke_official_sdk.py
uv run python tmp\smoke_agent_tools.py
```

Cross-package live smoke запускаются из корня через `src/taxonomy_agent`, где собраны зависимости
всех агентов:

```powershell
uv run --project src/taxonomy_agent python src/mp_siem_sdk/tmp/smoke_agent_tools_live.py
uv run --project src/taxonomy_agent python src/mp_siem_sdk/tmp/smoke_semantic_reference.py
```

Последний требует настроенный embedding provider и завершается успехом только при
`provider_mode=hybrid`; lexical fallback не считается semantic acceptance.

Агентский Cisco ASA 106100 пример без заранее supplied formula и без custom AST:
`tmp/cisco_agent_formula.xp` + `tmp/cisco_agent_formula.report.json`. Clean single-pass завершил parser
`reuse`, normalization `new_profile`, taxonomy `new_mapping`; все cases submitted, open feedback 0.
Независимый controller replay подтверждает исходный RAW и отклонение wrong message ID/truncated line.
Semantic assertions проверяют UTC `2023-02-12T10:00:30.000Z` из доказанного `+03:00` fixture, `protocol=tcp`,
required frame, reviewed categories и interface/hit-kind/hex fallback. Это не MP import acceptance;
для других timezone требуется явная production конфигурация offset. `tmp/smoke_diagnostics.py` отдельно
доказывает получение точного `rcc` diagnostics и ranked reference fallback.

После введения durable XP контура `smoke_cisco_agent_formula.py` дополнительно требует `allow_publish=True`,
независимый controller compile/replay и read-back из `taxonomy_mp_xp_artifacts`.
`tmp/replay_cisco_mp_artifact.py` повторяет сохранённый live case без новых LLM-вызовов, публикует через
обычный gate и проверяет HTTP downloads. Подтверждённый artifact:
`19b8ebc1627788e8a154de4b2bd1454f0a11c9307158e3dd517f04aee46c8a1f` (taxonomy release 1,
graph/replay true, positive + 3 rejected negatives, open feedback 0). Package SHA-256 и полный official report —
`tmp/cisco_agent_xp_recovery.report.json`; `external_acceptance=not_run`.

`tmp/smoke_shared_mp_artifact.py` поверх persistent `log_runtime` проверил bounded repair с полным
`inspection.negative_evidence`: research 6, artifact
`45f0d6a253d5b6f1f2daddebecd2164233cd40976ee4abdae41bd213da17faad`, parser/normalization/taxonomy release 3,
positive normalized и все 5 negatives rejected, включая out-of-range port/PRI. Реальный Gateway download:
`http://127.0.0.1:8880/v1/mp-artifacts/45f0d6a253d5b6f1f2daddebecd2164233cd40976ee4abdae41bd213da17faad/package.zip`.
Resume прежнего failed case выполняется `SHARED_MP_REPAIR_FROM_CASE=<research_id>`; новых blind retries нет.

`smoke_agent_tools.py` вызывает agent-facing tools из всех трёх пакетов и подтверждает graph/replay
и docs search. `smoke_agent_tools_live.py` дополнительно проверяет, что каждый живой LLM loop сам
вызывает `validate_mp_formula`, сохраняет исходную формулу в submitted case и оставляет JSONL trace;
он не заменяет deterministic SDK acceptance и требует настроенные LLM/embeddings. Подтверждённый
результат: parser 1, normalization 2 и taxonomy 1 вызов `validate_mp_formula`, все cases `submitted`,
исходная formula сохранена точно, open feedback 0, 85 taxonomy trace events и 1 duplicate tool call;
исторический report в git history — `rule_orchestration/tmp/live_agent_sdk.report.json`; пакет удалён из активного дерева.
