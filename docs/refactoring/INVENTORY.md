# Инвентаризация текущего состояния

Статус: **выполняется read-only инвентаризация**.

Этот документ содержит факты о текущей системе, а не целевой рефакторинг.
Предложения и решения владельца фиксируются отдельно в `DECISIONS.md`.
Основная постановка — `../../REFACTORING.md`.

## 1. Продуктовая цель системы

Подтверждённая владельцем формулировка D0 (2026-12-23):

> Автономная система обработки логов, которая принимает RAW по API, сама
> исследует новые форматы, развивает parser/normalization/taxonomy registries,
> повторно обрабатывает известные сообщения детерминированно без LLM и
> возвращает полное событие Native/Factory. MP SIEM XP и Logicore YAML —
> отдельные optional-контуры вывода, а не ядро системы.

Следствия, которые проверяются инвентаризацией:

- Parser владеет extraction/captures, Normalization — canonical fields/types/
  transforms, Taxonomy — собственным событием/таксономией;
- известные правила и форматы исполняются без LLM;
- **LLM и агенты привлекаются ТОЛЬКО для исследования ранее неизвестных
  форматов; для известных форматов LLM не вызывается ни при каком штатном
  прохождении через Parser → Normalization → Taxonomy;**
- Native является основным продуктовым режимом, MP включается явно;
- Native event, MP XP и Logicore YAML — разные output/export contracts;
- traces, feedback и evidence необходимы для автономного развития и разбора
  качества, поэтому являются частью продукта, а не только тестовым мусором.

D0 подтверждён владельцем. Конкретный glossary Native/Factory, набор режимов и
реализация этих следствий в целевой архитектуре определяются через D1–D12.

## 2. Инженерная цель рефакторинга

Восстановить понятные границы пакетов, режимов, инвариантов, тестов и владения
состоянием; удалить собственную обратную совместимость после проверенной
архивации диагностики; сделать проверки читаемой спецификацией поведения.

## 3. Метод и доказательность

Используются только статическое чтение кода/документов и заведомо безопасные
read-only команды. Не выполняются pytest, `pytest --collect-only`, live LLM,
DB/Docker/ClickHouse smoke или другие команды, способные изменить состояние.

Метки:

- `confirmed` — подтверждено непосредственно кодом/документом со ссылкой;
- `documented` — заявлено документом, но поведение в этой инвентаризации ещё
  не проверено;
- `unknown` — факт не установлен;
- `unverified` — требуется отдельный безопасный прогон;
- `not run` — проверка намеренно не запускалась;
- `not measured` — нет сопоставимых измерений.

Однотипные проверки и тесты группируются по инварианту и call path. Подробно
описываются режимы, persistence, destructive-операции, публичные контракты,
cross-agent exchange и legacy.

### 3.1. Приложения с детализацией

Полные таблицы субагентов вынесены в приложения, на которые ссылаются разделы:

- `APPENDIX_agent-mechanisms.md` — механика LLM-агентов (Parser baseline).
- `APPENDIX_tests-remaining.md` — per-file census остальных пакетов.
- `APPENDIX_errors-models.md` — каталоги ошибок, модели, внутренние проверки.
- `APPENDIX_modes.md` — режимы, defaults, output contracts, MP reference, Coordinated.
- `APPENDIX_development.md` — документы, check gates, smoke, destructive, диагностика.
- `PROGRESS.md` — журнал выполненных шагов реализации.
- `PLAN-legacy-removal.md` — план удаления legacy/совместимости и статус.

Детали хранения, Logicore и Rust остаются в разделах 4 и 7 основного файла.

## 4. Карта пакетов и consumersВсе сведения ниже получены статически; статусы active/optional/legacy не являются
решением о сохранении пакета. Спорные статусы вынесены в D3/D4/D8/D9.

| Пакет/контур | Фактическая роль и consumers | Хранение/ресурсы и границы |
|---|---|---|
| `parser_agent` | LLM-агент extraction/captures и Parser Registry; подробные capabilities — раздел 6. | PostgreSQL, traces/ingestion volumes; отдельный standalone Compose на 55433. |
| `normalization_agent` | Canonical fields/types/transforms и Normalization Registry; подробности — раздел 6. | Отдельные таблицы и Alembic version в общей PostgreSQL; traces volume. |
| `taxonomy_agent` | MP mapping/XP и Native Factory Core/modules/research; подробности — разделы 6–7. | PostgreSQL, ClickHouse, archive/Parquet/Iceberg/Polaris/SeaweedFS, traces volume. |
| `runtime_gateway` | HTTP-only composition RAW → Parser → Normalization → Taxonomy; owning agents сами пишут registries. | Только `runtime_gateway_runs` и `runtime_gateway_stage_runs`; без agent imports и своих volumes. |
| `coordinated_workflow` | Optional composition Parser → Normalization → Taxonomy → Rule Orchestration для combined authoring. Текущий срез — RuBackup onboarding/reuse, не generic clean-slate. | Run-specific output/traces; не production ingestion и не пятый агент (`src/coordinated_workflow/README.md:1-22`). |
| `agent_core` | Общие механизмы trajectory, prompting, metrics, compaction, websearch, embeddings, checks, exchange, Dream trigger. Не domain kernel. | Своей БД нет. Прямые consumers — три агента, Rule Orchestration и Coordinated Workflow; у Web заявлена dependency без найденных direct imports (`src/agent_core/README.md:3-18`, `src/rule_orchestration/scripts/check_error_codes.py:8-21`, `src/coordinated_workflow/src/coordinated_workflow/runner.py:9`). |
| `rule_orchestration` | Детерминированная библиотека RuleSpec/RuleBundle, Native lowering/replay и MP 28 variant; не runtime и не publication path. | Основной consumer — Coordinated Workflow; Gateway smoke использует её только как test tooling. Своей БД нет (`src/rule_orchestration/README.md:1-9`). |
| `mp_siem_sdk` | Adapter официальных `rcc`/`normalizer-cli` и MP reference search; не реализует XP. | Consumers — tools трёх агентов и Rule Orchestration. Temporary dirs и bounded in-memory caches, не durable storage (`src/mp_siem_sdk/AGENTS.md:3-20`). |
| `mpsiem_xp_converter` | Vendored third-party MP XP → Saturn VRL/YAML converter, только normalization. | Единственный monorepo consumer — Logicore Export. Correlation/deprecated upstream code не имеет monorepo consumer (`src/mpsiem_xp_converter/AGENTS.md:5-19`). |
| `logicore_export` | Optional read-only MP-only HTTP exporter: latest Taxonomy XP → `normalization.yml` + development `results.json`. | Без БД, LLM, server-side export state и Gateway; вызывает только Taxonomy HTTP и vendored converter (`src/logicore_export/README.md:1-7`). |
| `web` | FastAPI + React operator UI для Parser и Normalization registries. **Archived 2026-12-23 и удалён из дерева** (`archives/web-2026-12-23.tar.gz`). | Прямые imports services/storage, без Runtime Gateway; Taxonomy не подключена. Не входит в root Compose/fast CI. |
| `rust_log_data_plane` | Standalone deterministic CLI/library для historical `FamilyBundle.json`, без LLM. | Не подключён к актуальным Registry/Root Compose; нет DB/HTTP/network. Роль и план — D9 и раздел 7.2. |
| `deploy` | Shared/legacy local infrastructure, не root production stack. | PostgreSQL 55432 + SearXNG 58080; local throwaway Postgres с отключённой durability (`src/deploy/compose.yaml:3-39`). |
| Root Compose/checks/CI | Активный local runtime composition root и package gates. | PostgreSQL 55434, ClickHouse, SeaweedFS, Polaris; CI запускает fast gate и standalone Parser image, но не DB/Rust/Web/acceptance (`.github/workflows/check-fast.yml:1-35`). |

### 4.1. Logicore как downstream consumer MP XP

Фактический путь (`src/logicore_export/README.md:29-53`,
`src/logicore_export/src/logicore_export/services/conversion.py:19-85`):

```text
Taxonomy taxonomy_mp_xp_artifacts
  → GET /v1/mp-artifacts/latest-formulas
  → sorted + SHA-256 validated XpFormula list
  → один NormRulesInput → mpsiem_xp_converter
  → cardinality/identity checks
  ├─ /v1/normalization.yml
  └─ /v1/results.json
```

Latest выбирается как `max(taxonomy_release)` per `parser_id`, без list cap
(`src/taxonomy_agent/src/taxonomy_agent/storage/mp_artifacts.py:99-120`).
Success попадает в YAML, per-rule failure — только в development report; hash
mismatch отклоняет весь source snapshot. Export не доказывает Saturn replay,
Logicore import или runtime acceptance.

Root Compose поднимает exporter и при `TAXONOMY_MODE=factory`. Taxonomy тогда
возвращает 409 на MP-only endpoint, exporter наружу даёт sanitized 503, а его
`/health/ready` всё равно возвращает `{"ok":true}` и не проверяет upstream
(`src/logicore_export/src/logicore_export/entrypoints/api.py:45-65`). Это
зафиксированное эксплуатационное противоречие для D4, а не рабочий export.

## 5. Режимы, defaults и версии MP reference

### 5.1. Фактический glossary

`native`, `factory`, `mp` и `coordinated` не являются взаимозаменяемыми режимами
одного уровня.

| Термин/контур | Подтверждённый смысл |
|---|---|
| Parser `native` | Native grammar/components Registry. Без MP SDK tools/formula/task/coordinated slots (`src/parser_agent/src/parser_agent/agent/modes.py:8-20`). |
| Parser `mp` | Тот же Native Registry и deterministic parse output; добавляются official MP tools. Formula в обычном MP case необязательна (`src/parser_agent/src/parser_agent/agent/tools.py:793-853`). |
| Parser `coordinated` | Только internal `make_coordinated_agent/run_coordinated_observation`; требует `coordinated_extraction + mp_formula`. Public standalone принимает только `native|mp` (`src/parser_agent/src/parser_agent/agent/observation.py:18-48`). |
| Normalization `native` | Canonical fields/types/transforms/profiles и lineage, без MP tools. |
| Normalization `mp` | Тот же `NormalizationResult`; добавляются MP reference/validation tools, formula/task необязательны. Отдельного XP output нет (`src/normalization_agent/src/normalization_agent/agent/tools.py:578-625`). |
| Normalization `coordinated` | Требует Native candidate, closed `coordinated_payload` и `mp_formula`; payload не является registry Rule (`src/normalization_agent/src/normalization_agent/services/cases.py:212-227`). |
| Taxonomy MP + controller `native` | MP Registry и mapping-only flat event + lineage, без SDK/XP. Это не Factory (`src/taxonomy_agent/src/taxonomy_agent/entrypoints/api.py:395-430`). |
| Taxonomy MP + controller `mp` | MP tools, обязательная formula при submit, official compile/replay перед publish; event сопровождается durable XP (`src/taxonomy_agent/src/taxonomy_agent/services/cases.py:105-125`). |
| Taxonomy `factory` | Отдельные FactoryService, releases/modules/dictionaries и `FactoryExecutionResult`; допустим только `TAXONOMY_TARGET_MODE=native` (`src/taxonomy_agent/src/taxonomy_agent/config.py:9-12`, `:69-78`). |
| Taxonomy `coordinated` | MP tools + formula; для RuBackup дополнительно closed neutral event payload. Не является Factory API target. |
| Runtime `target=normalized|event` | Pipeline boundary: остановиться после Normalization или вызвать выбранный Taxonomy semantic mode. Не является semantic `native` mode (`src/runtime_gateway/src/runtime_gateway/api.py:38-46`). |
| Coordinated Workflow | Optional internal composition одного semantic investigation в Native + MP 28.0 bundle, не production runtime и не новый semantic registry. |

### 5.2. Основные defaults и их различия

| Настройка | Code default | Root Compose / `.env.example` и следствие |
|---|---|---|
| `PARSER_TARGET_MODE` | `None`; обязателен для standalone factory/API/CLI/corpus/ingestion/Dream. Только `native|mp`. | Обязателен; example=`native` (`src/parser_agent/src/parser_agent/config.py:45-47`, `:178-181`). |
| `NORMALIZATION_MODE` | `native` | `${NORMALIZATION_MODE:-native}`; только process-level `native|mp`. |
| `TAXONOMY_MODE` | `factory` | `${TAXONOMY_MODE:-factory}`; `mp|factory`. |
| `RUNTIME_TAXONOMY_MODE` | `factory` | Зеркалит `${TAXONOMY_MODE:-factory}`; независимое поле Gateway без startup handshake с Taxonomy. |
| `TAXONOMY_TARGET_MODE` | `native` | `${TAXONOMY_TARGET_MODE:-native}`; `factory` требует `native`. `mp+native` = mapping-only, `mp+mp` = XP-producing. |
| `TAXONOMY_REFERENCE` | **`mp_siem_8.0`** | **`mp_siem_28.0`**. Применяется только к MP; Factory его не использует для runtime (`src/taxonomy_agent/src/taxonomy_agent/config.py:71-74`, `.env.example:4-8`). |
| `TAXONOMY_FACTORY_PROJECTION_BACKEND` | `parquet` | `iceberg`; local Parquet fallback против root SeaweedFS+Iceberg+Polaris. |
| Parser DB | Пустой обязательный PostgreSQL DSN | Общий `RUNTIME_DATABASE_URL` / bundled PostgreSQL. |
| Normalization DB | `sqlite:///normalization_agent.db` | Общий PostgreSQL DSN. |
| Taxonomy DB | `sqlite:///taxonomy_agent.db` | Общий PostgreSQL DSN. |
| Gateway audit DB | `sqlite:///runtime_gateway.db` | `RUNTIME_STATE_DATABASE_URL` или bundled PostgreSQL. |
| `/v1/process` | `target=event`, `authoring=auto`, `persist=none`, `include_trace=false` | `persist=runtime` только Factory + `target=event` (`src/runtime_gateway/src/runtime_gateway/api.py:30-60`). |
| Factory search | `materialize=never` | `auto` достраивает exact source set; `never` не пишет. |
| Coordinated output | `tmp/coordinated_workflow` | `bundle.json`, `formula.xp`, `summary.json`, traces. |

Дополнительно различаются standalone и Compose API hosts, upstream URLs, trace
paths, Factory archive backend и SDK mounts. Их нельзя считать одним глобальным
default-набором.

### 5.3. Допустимые и спорные сочетания

| Сочетание | Фактический статус |
|---|---|
| Parser/Normalization `native`, Taxonomy `mp`, target `native`, Runtime `mp` | **Допустимо и используется synthetic MP smoke**: Native-tooling MP mapping, flat event, XP не требуется. Само по себе это не ошибочное смешение (`src/runtime_gateway/scripts/smoke_docker.py:186-208`). |
| Parser/Normalization `native|mp`, Taxonomy `mp`, target `mp`, Runtime `mp` | **Допустимо**: XP-producing authoring. Parser/Normalization modes меняют tooling; XP gate находится в Taxonomy. |
| Taxonomy `factory`, target `native`, Runtime `factory` | **Допустимо**: typed Factory result. Индивидуальные configs формально разрешают Parser/Normalization=`mp`, но интегрированный acceptance такой комбинации не найден. |
| Taxonomy `factory`, target `mp` | **Недопустимо**: `config_mode_mismatch` при settings validation. |
| Runtime/Taxonomy semantic modes различаются | Settings не блокируют; совместимой сквозной конфигурацией не является. Startup handshake отсутствует, ошибка проявится на `/v1/map`. |
| Runtime `factory`, `target=normalized` | Допустимо, но Factory metadata требуется даже без Taxonomy call, до первого agent call (`src/runtime_gateway/src/runtime_gateway/api.py:418-441`). |
| `persist=runtime` + Factory + `target=event` | Допустимо при любом authoring; operational archive/Core writes не отключаются `authoring=never`. |
| `persist=runtime` + normalized или MP | Недопустимо: `persist_runtime_requires_event|persist_runtime_requires_factory`. |

### 5.4. Output contracts по режимам

| Путь | Успешный результат и важные ограничения |
|---|---|
| Parser `/v1/parse` | Один и тот же parse contract независимо от standalone `native|mp`: captures/residual/trace/parser release и typed errors. MP не создаёт другой output. |
| Parser `/v1/research` | Parser response/research/trace/case/parser/base/active releases/open feedback. Formula остаётся case data, не Registry release/XP. |
| Normalization `/v1/normalize` | Полный `NormalizationResult` с normalized/lineage/unused/errors/releases; LLM не вызывается. |
| Normalization `/v1/research` | Case/research/trace/draft/publish/NormalizationResult/releases/open feedback. MP не добавляет XP output. |
| Taxonomy MP `native`, `/v1/map` | `MappingResult{event,lineage,errors,unmapped_normalized}` + reference/release; XP отсутствует. |
| Taxonomy MP `mp`, `/v1/map` | Тот же flat event + `mp_artifact` metadata. Без XP для parser+active release — `taxonomy_mp_artifact_not_found` (`src/taxonomy_agent/src/taxonomy_agent/entrypoints/api.py:403-430`). |
| Factory `/v1/map` | `result:{core,applied_modules,lineage,releases}`, `mode=factory`; Core v2 имеет 10 полей, `event_type[]`, `event_modules[]`. Плоского MP event нет. |
| Factory persistence | `FactoryPersistenceResult`; success только `core_ready`, без маскировки failure под `persist=none`. |
| Factory modules/events search | Полные typed records/events; physical paths не отдаются. Частичное событие запрещено, используются materialization errors. |
| Runtime normalized | Общие normalized/captures/lineage/releases/authoring/runtime_run_id; Taxonomy не вызывается. |
| Runtime MP event | Flat event + taxonomy/unmapped/releases; XP target добавляет `mp_artifact`. |
| Runtime Factory event | Typed `result` + `releases.factory` + optional `persistence`; плоского event нет. |
| Coordinated Workflow | `bundle.json`, `formula.xp`, `summary.json`, traces. `ok=true` требует Native validation+replay и только MP static validation; MP replay/external не доказываются. |

### 5.5. MP reference 8.0 / 28.0

| Свойство | MP SIEM 8.0 | MP SIEM 28.0 |
|---|---|---|
| Fields / Enum values / categories | 212 / 232 / 222 | 301 / 311 / 311 |
| Search documents | 666 | 923 |
| Canonical content hash | `8f182a08c7ef4d8e7acdbaba87be6fbbf177a8f35db9daaa278cf27292b8efef` | `46690162f81b263d3a8e3b09b63e2aa202af0a52498616eff3e9173ec4e05972` |
| Fallback capacity | `datafield1..10`, `numfield1..5` | `datafield1..20`, `numfield1..5` |
| Default selection | Library, CLI и code `ApiSettings` | Root Compose `.env.example` и Coordinated Workflow |
| Provenance | Исследовательский SQLite R028 | Official raw API JSON+HTML |

Проверки: `src/taxonomy_agent/tests/test_taxonomy.py:10-33`,
`src/taxonomy_agent/tests/test_runtime_28.py:19-55`.

- `SUPPORTED_TAXONOMIES=(8.0,28.0)`; другой ID отклоняется
  (`src/taxonomy_agent/src/taxonomy_agent/services/reference.py:9-33`).
- До первой MP публикации active version 0 — bundled seed выбранного reference с
  `mappings=[]`; Factory empty state синтетического snapshot не имеет.
- Active snapshot другого reference отклоняется `taxonomy_reference_scope_mismatch`;
  nonempty MP и Factory scopes взаимно запрещены в одной БД.
- Prompt/tools получают фактический reference: counts 666→923 и
  `datafield1..10`→`1..20`. `target_mode=mp` сам по себе не переключает 8.0 на 28.0.
- Official docs mounts указывают на 28.0 и образуют независимый syntax/reference
  channel, не выбор `TaxonomySnapshot`.
- `latest-formulas` выбирает max `taxonomy_release` только per `parser_id`, без
  `taxonomy` в grouping key. Корректность legacy/manually mixed artifact sets —
  `unverified`, хотя штатный active-reference guard ограничивает смешение
  (`src/taxonomy_agent/src/taxonomy_agent/storage/mp_artifacts.py:84-120`).

### 5.6. Coordinated: фактическая задача и границы

Пользовательская идея: один semantic investigation формирует связанный
`SemanticRuleSpec` с extraction/transformations/event/evidence, из которого
строятся Native candidate и MP 28.0 formula без повторного независимого
исследования семантики (`src/rule_orchestration/src/rule_orchestration/services/
assembler.py:60-97`).

Internal mode нужен текущему runner для получения трёх submitted payloads:
Parser `coordinated_extraction`, Normalization `coordinated_payload`, Taxonomy
`coordinated_event`. Поэтому controller target фильтрует tools/prompts и
добавляет required submit gates.

Подтверждённые ограничения:

- поддержан только RuBackup 603 onboarding/reuse с уже active parser и
  normalization profile; generic `rule_id` не означает generic support;
- требуется полный `EvidenceCorpus`, positive `case_id` и точное RAW;
- Normalization/Taxonomy вызываются с `allow_save=False,allow_publish=False`;
- cross-registry transaction/rollback отсутствует, partial case IDs сохраняются;
- parser release guard — постпроверка после parser stage, не предварительная
  блокировка публикации;
- workflow сам не вызывает official SDK, а hard success gate — Native replay +
  static MP AST/taxonomy validation + formula round-trip;
- supplied `request.mp_formula` передаётся controllers, но final official-supply
  path не получает её; workflow рендерит новую формулу из RuleSpec;
- generic clean-slate, production ingestion, Factory integration и MP import
  acceptance не входят в текущий runner
  (`src/coordinated_workflow/README.md:15-22`,
  `src/coordinated_workflow/src/coordinated_workflow/runner.py:39-50`,
  `:379-393`).

Именно эта разница между потенциально полезной идеей общего investigation и
узким/сложным текущим исполнением является предметом D3.

## 6. Capability matrix агентов

### 6.1. Parser

| Capability | Текущее состояние |
|---|---|
| Standalone Python/CLI | `make_agent(native|mp)` без implicit target; `run_raw` сначала делает deterministic dispatch, covered исполняется без case/LLM, остальное идёт в bounded observation. `parser-agent` требует CLI/env target (`src/parser_agent/src/parser_agent/agent/cli.py:make_agent`, `run_raw`). |
| Coordinated seam | Отдельный `make_coordinated_agent/run_coordinated_observation`; generic public path отклоняет coordinated до case side effects. |
| HTTP runtime | `/v1/parse` без LLM/case/outbox; `/v1/research` с bounded LLM-authoring/replay; requirements, observations, traces, feedback, analysis, registry summary/config. Режим фиксируется при старте (`src/parser_agent/src/parser_agent/entrypoints/api.py:204-303`). |
| Corpus/ingestion | `parser-corpus` — двухпроходный progress/replay + maintenance verdict; `parser-ingest` — target-scoped outbox, attempts/retry/dead-letter, advisory lock и per-record traces. |
| Dream | Review read-only; apply — recovery/requirements/compaction/localization/verification/cleanup, mail закрывается последним. Durable scheduler с baselines/locks/retries/artifacts (`src/parser_agent/src/parser_agent/entrypoints/dream.py:574-682`). |
| Analysis/Code Evolution | Tool-less read-only анализ последних 5 succeeded + 5 failed traces и open feedback; typed evidence findings, без Registry/code mutation и baseline advance при ошибках. |
| Tools | Native — 13 operations; MP/coordinated добавляют reference page/search и formula validation. MP formula не заменяет Native Registry и имеет `external_acceptance=not_run`. |
| Verdicts/cases | `new_branch|reuse|extend|unknown` выводит код. Текстовый response без текущего submitted case не принимается; submit проверяет slots/report/schema/dispatch/coordinated scope. |
| Publication | `services.publication.publish_draft`: stale checks, history/near-miss/full validation, row locks, content dedup/version+1 и semantic index в одной транзакции. |
| Traces/feedback/exchange | Append-only JSONL + gzip/SHA durable running/terminal rows; developer mailbox отдельно от typed Exchange; open dedup/evidence merge. |
| Requirements | Immutable typed contract, CAS revision/history/checkpoints, closing только после release > base и replay/read-back; legacy Exchange resolve не закрывает requirement. |
| Persistence | 16 таблиц: Registry/cases/research, feedback/exchange/requirements, embeddings/localization, Dream, ingestion, traces, analysis. |
| Registry facade/workbench | Draft/release/parse/research/feedback/exchange/Dream/traces/analysis для Web/Normalization; workbench и parser-pack YAML с dependency closure/stable hash. |
| Target identity | Registry releases не содержат target mode. MP formula — case artifact; native/mp outbox queues, Dream baselines и locks разделены. Analysis baseline глобален — см. раздел 13. |

Разработка:

- Четыре import-linter contracts: Domain independent, Engine без outer layers,
  Storage без application layers, Services без adapters выше. `agent_core`
  содержит только механизмы, не Parser semantics.
- Error contract различает ToolMessage.status, payload.ok/error и Python
  exception; expected domain refusal — typed `ok:false`, unexpected exception —
  `tool_execution_failed + exception_type`.
- Prompt собирается из общего контракта + target fragments + examples + JSON
  schema; RAW экранируется, golden pins существуют для native/mp/coordinated/
  analysis/observation.
- Compaction Registry требует equivalence по positive+negative RAW, а
  `validate_snapshot` честно оставляет `independent_golden` и
  `unknown_generalization` в `not_checked`.
- Migrations `0001`–`0011` имеют advisory/process locks, up/down/up checks и
  targeted preservation; `just all` не включает acceptance, а `just test` не
  вызывает Pyright.

### 6.2. Normalization

| Capability | Текущее состояние |
|---|---|
| Deterministic runtime | `POST /v1/normalize`: повторно исполняет parser и строго сверяет supplied captures/trace; LLM/case/outbox не создаются. Возвращает `NormalizationResult` и release pins (`src/normalization_agent/src/normalization_agent/entrypoints/api.py:102-205`). |
| Process/controller modes | HTTP `NORMALIZATION_MODE=native|mp`, default native. `coordinated` существует только в controller `suggest/run_suggest`, не в `ApiSettings`. MP меняет tooling, не output type. |
| Authoring | `/v1/research`: generic task, case, live agent loop, save/publish и fresh replay. Parser-release drift отклоняется до model call; stale profiles требуют успешный Dream (`src/normalization_agent/src/normalization_agent/entrypoints/api.py:207-376`). |
| Verdicts/cases | `reuse|extend|new_profile|blocked` выводит код. Case tools привязаны к current parser/RAW. Submit согласует candidate/draft/validation/hash и может controller-owned сохранить candidate через `session.save(True)`; publication выполняет post-loop controller. |
| Maintenance | `/v1/maintenance/refresh-parser-pins`: explicit Dream apply для stale parser pins, без silent numeric rebase. |
| Requirements | Два контура: legacy extraction Normalization→Parser и bundled transformation Taxonomy→Normalization с actual normalized identity, waiting_parser/resume и replay всех capabilities (`src/normalization_agent/src/normalization_agent/services/transformations.py:118-367`). |
| Traces/feedback | JSONL + durable running row, filtered public read model, open dedup/merge, blocking feedback и idempotent recovery. |
| Analysis | Tool-less deterministic analysis последних 5 succeeded + 5 failed traces и open feedback; typed findings, baseline только после succeeded, без auto-apply. |
| Dream review/apply | Read-only review; apply — discovery/compaction/parser pins/transforms/localization/replay equivalence/full validation/publication/feedback cleanup. |
| Durable scheduler | Independent review/apply baselines, material fingerprints, task keys/backoff/dead-letter, advisory leader, CAS leases/heartbeat/fences, gzip artifacts и retention (`src/normalization_agent/src/normalization_agent/entrypoints/dream_runner.py:107-589`). |
| Ingestion | Exact RAW+release+context identity, JIT leases, covered без LLM только при exact expected semantics; research требует saved draft validation/replay/publication/read-back (`src/normalization_agent/src/normalization_agent/entrypoints/ingest.py:103-364`). |
| Persistence | Releases/drafts/evidence/research/cases/feedback/requirements/Dream/ingestion/traces/analysis/embeddings; собственная Alembic version и content-derived registry identity. |
| CLI/entrypoints | `normalization-agent`, `normalization-dream`, `normalization-ingest`, `normalization-api`: registry/research/batch/Dream/ingestion/feedback/artifacts. |

Разработка:

- Пять import-linter contracts; разрешены четыре explicit Parser seams.
  `agent_core` владеет механизмами LLM/metrics/prompting/compaction/trajectory/
  embeddings/websearch/exchange/DreamTrigger, не доменной семантикой.
- `save_work` и `publish_draft` повторяют parser+normalization validation, base/
  stale checks и атомарный release+metadata+semantic index; index failure
  откатывает release. Cross-registry parser metadata row lock отсутствует —
  задокументированный TOCTOU-долг.
- Собранный `system_prompt` имеет `normalization-v15`, SHA-256 и opt-in golden
  rewrite. Per-vendor/per-RAW prompt подгонка запрещена.
- Compatibility `NormalizationService.dream` и durable runner используют разные
  due semantics: open work + last apply timestamp против material fingerprints и
  independent baselines. Их эквивалентность не доказана.
- Default HTTP `/v1/research` напрямую вызывает `start_case + suggest`, минуя
  `NormalizationService.research` с `research_storage.start/finish`. Ожидаемая
  durable research row для default path — `unknown/unverified`
  (`src/normalization_agent/src/normalization_agent/entrypoints/api.py:241-290`,
  `src/normalization_agent/src/normalization_agent/services/runtime.py:240-298`).

### 6.3. Taxonomy

| Capability | MP / Native / Coordinated | Factory |
|---|---|---|
| Runtime | `TaxonomyService`: selected reference → active mapping → flat MP event + lineage (`src/taxonomy_agent/src/taxonomy_agent/services/runtime.py:31-55`). | Отдельный `FactoryService`: typed FactoryInput → Core v2 + fully applied modules + lineage + exact releases (`src/taxonomy_agent/src/taxonomy_agent/services/factory.py:37-58`). |
| Empty state | Read-only version-0 bundled reference seed. | `None`, synthetic genesis отсутствует. |
| Search | Полный exact/semantic/hybrid по selected reference, per-model persistent embeddings и honest fallback. | Bounded local reuse-search по candidate, без глобального semantic index (`src/taxonomy_agent/src/taxonomy_agent/services/factory_workbench.py:83-97`). |
| Authoring | Bounded LLM loop для неизвестных форматов; Native mappings, optional official MP formula и neutral coordinated payload. | Typed Factory loop для event types, origin/modules, Core mapping и exact evidence. |
| Persistence | Releases/drafts/XP в owning SQL DB; `/v1/map` read-only. | `/v1/map` read-only; отдельный `/v1/factory/persist` делает archive + SQL state + ClickHouse Core. |
| XP | Official `rcc + normalizer-cli`, durable formula/graph/validation/package. | Нет XP; MP-only artifact routes возвращают 409 до side effects. |
| Dream / Outbox | Намеренно отсутствуют; есть read-only deterministic analysis. | Тоже отсутствуют; retry принадлежит конкретным persistence/materialization operations. |
| API | Общие health/research/requirements/traces/feedback/config + MP map/artifacts/analysis. | Общие routes + Factory map/persist/modules/events; MP-only analysis/artifacts отклоняются. |
| CLI | `init|status|map|search|draft-save|draft-publish|research`, reference/target/save/publish/trace. | Отдельного Factory CLI нет: CLI всегда создаёт `TaxonomyService`; lake bootstrap — отдельный module entrypoint. |
| Verdicts | `reuse|extend|new_mapping|blocked`, выводит код. | Те же закрытые verdicts, выводит код. |
| Runtime identity | `run_suggest` создаёт собственный UUID; external runtime ID идёт отдельно в trace/XP/requirements. | Factory research использует переданный `runtime_run_id` как `run_id` (`src/taxonomy_agent/src/taxonomy_agent/services/factory_research.py:132-148`). |
| Traces/feedback | Durable running row после событий, retention, open/resolved feedback. | Общие traces/feedback, включая Factory API. |
| Analysis | Read-only typed findings, baseline только после succeeded. | `/v1/analysis*` отклоняется 409; отдельного Factory analysis нет. |
| Requirements | MP discovery только pure `missing_required_field`; общий client к Normalization с CAS/revision/replay. | Discovery только pure `factory_module_incomplete`; общий client и actual normalized field обязателен. |

#### Разработка и публикация

- Слои заявлены как `agent/entrypoints → services → {engine, storage} → domain`;
  import-linter имеет четыре контракта и два explicit NormalizationService seams.
  Но он не запрещает прямые domain/engine/storage imports из agent/entrypoints,
  поэтому форсирует меньше, чем полное текстовое правило слоёв
  (`src/taxonomy_agent/pyproject.toml:78-108`).
- MP и Factory модели/tools не сохраняют и не публикуют. Submit требует последнюю
  successful validation с exact state hash; verdict и decision сверяются кодом.
- MP publish требует version-0 draft, полную mapping/evidence validation, base locks,
  monotonic release и атомарный semantic reindex. MP formula/XP сохраняются той же
  транзакцией (`src/taxonomy_agent/src/taxonomy_agent/services/publication.py:23-237`).
- Factory genesis требует model-authored `origin_v1`, complete exact evidence и
  dictionary proofs; subsequent drafts требуют exact base, additive evolution и
  reuse reviews (`src/taxonomy_agent/src/taxonomy_agent/engine/factory.py:637-816`).
- Production `suggest`: recursion 400, model 160, tools 400, deadline 3600 секунд;
  `run_suggest` имеет другой recursion default 100.
- Migrations `0001`–`0010` покрывают MP, traces/analysis, XP, requirements, Factory,
  archive/Core и Iceberg identity. SQLite migration test ожидает 16 owned tables +
  Alembic version (`src/taxonomy_agent/tests/test_storage.py:14-45`).

#### Core v2 и исполнение

Core содержит ровно десять полей: `record_id`, `tenant_id`, `schema_version`,
`received_timestamp`, `raw_reference`, `event_timestamp`, `event_type[]`,
`event_modules[]`, `event_severity`, `message`. `event_type` — sorted dictionary
values, `event_modules` выводится из фактически применённых modules. `origin_v1`
обязателен как обычный declarative module. Модуль применяется all-or-nothing;
partial module не возвращается (`src/taxonomy_agent/src/taxonomy_agent/domain/
models/factory.py:19-60`, `src/taxonomy_agent/src/taxonomy_agent/engine/factory.py:373-592`).

### 6.4. Механизмы самих LLM-агентов

Отдельно от capabilities пакетов сравниваются внутренние механизмы Parser,
Normalization, ordinary Taxonomy и Factory Taxonomy. Parser используется как
эталонный baseline **по оценке владельца**, а не как заранее доказанная правильная
реализация.

Сравниваются:

- model construction и env controls;
- system/observation prompts, versions, hashes и goldens;
- tool registry, target filters, schemas/results и mutation markers;
- loop state, parallel tool calls, budgets, retry и abort;
- case binding, case form и workspace;
- validation/preview/submit/final response/terminal handling;
- recursion/completion recovery;
- checkpoints, compaction и полная history;
- traces, durable rows и runtime identity;
- feedback и runner recovery;
- research/save/publish/replay;
- Dream, analysis и requirements, влияющие на agent loop.

Для каждого механизма фиксируются Parser baseline, отличия остальных, статус
`implemented / partial / missing / divergent / unclear`, file:function и граница
behavioral/fake/live evidence. Отдельно выделяются сильные стороны Parser,
обоснованные доменные отличия и случайные несовместимости.

### 6.4.1. Механика LLM-агентов (Parser как baseline)

| Механизм | Parser | Normalization | Taxonomy | Factory |
|---|---|---|---|---|
| Model construction | Typed Settings + `from_env`, передаёт temperature/retries/streaming | Thin обвязка, теряет 3 env controls, `Settings()` | `os.getenv`, другие defaults (`deepseek-chat`/api.deepseek.com) | Наследует Taxonomy |
| Prompts/hash/goldens | `registry-v15`, JSON schema, двойной hash, goldens | `normalization-v15`, goldens | `taxonomy-v24`, 8↔28 переписывание, goldens | Inline `FACTORY_SYSTEM_PROMPT`, нет версии/golden |
| Tools/target/mutates | 13 + 3 MP; `MUTATING_TOOLS`; MP-фильтр | `build_tools`, `TOOL_ERROR_CODES`, условные case/MP | `build_tools`, bounded search, `explain_error` | `build_factory_tools`, session-bound submit, нет save/publish |
| Loop/budgets | Stream-based, break на submit, бюджеты 40/80/600s | invoke + 3 completion attempts, recursion 200 | invoke + 3 attempts, recursion 400 (prod) | invoke + 3 attempts, recursion 400 захардкожен |
| Case/form/workspace | ContextVar-scope case до side effects | case-less разрешён, session candidate | case-less разрешён, verdict без case | всегда session-bound, отдельный FactoryCaseService |
| Validation/submit/final | Текстовый final без submit отклоняется | verdict выводит код, state_hash gate | verdict mismatch/incomplete, mp formula | code-derived terminal submit |
| Recovery/error | recovery-петля, нет GraphRecursion recovery | InMemorySaver + partial recovery | winning submit восстановление | partial recovery + completion_diagnostics |
| Checkpoint/compaction | MEMORY-блок ≤8 строк, fold только model request | зеркало, fold_calls | запрещает MEMORY/final/blocked | candidate-based, без workspace |
| Traces/identity | `X-Runtime-Run-Id`, retention 5+5 | `durable_trajectory` running row | то же, analysis несёт runtime_run_id | общая taxonomy traces |
| Feedback/recovery | `resolve_recovered`, blocking runner feedback | capability_problem + runner | runner_feedback_ids | report_factory_feedback |
| Save/publish | Модель получает save/publish tools | controller-only post-loop | controller-only | controller-only genesis/draft |
| Dream/analysis/requirements | read-only Dream + Code Evolution вне loop | DreamTrigger перед research, refresh-parser-pins | Dream/outbox намеренно отсутствуют | semantic input останавливает публикацию |

Важный факт доказательности: все pytest-циклы используют FakeAgent/fake model;
живое поведение подтверждается только `tmp/smoke_*.py`, которые в этой сессии
не запускались.

### 6.4.2. Выводы сравнения

**Сильные стороны Parser (структурные, не качество):**

- потоковый цикл с немедленным завершением на валидном submit;
- единственный измеренный живой замер compaction;
- двойной prompt hash и system_prompt_sha256;
- ContextVar-scope case до side effects;
- широкий characterization/golden/acceptance покров;
- diagnosis непокрытой RAW в prompt;
- отдельные read-only Dream и Code Evolution.

**Одинаковый смысл, разошедшаяся реализация:** stream vs invoke+completion-retry;
model env controls и defaults; model-tools save/publish vs controller-only; запись
metrics; error-code extraction; checkpoint prompt (требовать vs запрещать MEMORY).

**Обоснованные доменные отличия:** Normalization запрещает `$raw`; Taxonomy
вход — normalized+lineage, MP flat event и reference selection; Factory — Core v2,
origin_v1, materialization, tenant/record identity.

**Вероятные случайные несовместимости:** Taxonomy дефолты model/provider;
N/T/F теряют temperature/retries/streaming; Factory prompt вне общего контракта;
несогласованный recursion limit; разное кэширование env.

**Не доказано ни для одного агента:** живое LLM-поведение, экономия compaction,
семантическое качество mapping без live-smoke. Утверждение «Parser лучше» по
качеству не подтверждено — подтверждены только структура и полнота покрытия.

## 7. Система хранения данных и Rust-контур

### 7.1. Сложная система хранения

Инвентаризируется как самостоятельная часть архитектуры, а не побочная деталь
пакетов. Для каждого хранилища фиксируются owner, содержимое, read/write path,
identity, consumers, replay/read-back, retention и destructive-операции.

| Хранилище | Текущий owner и содержимое | Запись/read-back, consumers и ограничения |
|---|---|---|
| Root PostgreSQL `log_runtime` | Общий DSN для Parser, Normalization, Taxonomy и Gateway; Polaris использует отдельный `polaris_schema`. Named volume `runtime-postgres`, loopback 55434 (`compose.yaml:7-22`, `:49-50`, `:340-343`). | Parser/Normalization/Taxonomy владеют разными таблицами и Alembic versions; Gateway — только своими run/stage tables. Это физически общая БД, но не единая транзакция между registries. |
| Parser tables | Releases/drafts/cases, feedback/exchange, embeddings, Dream, ingestion, observation traces, analysis, requirements. | Пишут owning Parser services/publication/research; перечень — `src/parser_agent/src/parser_agent/storage/models.py:16-248`. |
| Normalization tables | Свои releases/drafts/evidence/cases/research/traces/analysis/feedback/Dream/outbox/requirements. | Отдельные таблицы и `normalization_alembic_version`; Parser releases читаются через public seam (`src/normalization_agent/src/normalization_agent/storage/models.py:10-275`). |
| Taxonomy tables | MP и Factory releases/drafts, cases/research/traces/analysis/feedback, requirements, MP XP, Factory record/materialization states. | Одна физическая БД имеет один active MP или Factory registry scope (`src/taxonomy_agent/src/taxonomy_agent/storage/models.py:9-237`). |
| Gateway tables | `runtime_gateway_runs` и `runtime_gateway_stage_runs`: run UUID, RAW SHA, target/status/result/error и stage links. | Полный RAW в run table не сохраняется; registry mutations отсутствуют (`src/runtime_gateway/src/runtime_gateway/storage/models.py:13-54`). |
| MP XP artifacts | Taxonomy: exact formula/graph bytes, hashes, validation JSON и lineage. | Immutable insert-on-conflict-do-nothing с полным read-back; consumers — downloads и Logicore latest-formulas. `external_acceptance=not_run` (`src/taxonomy_agent/src/taxonomy_agent/storage/mp_artifacts.py:31-76`). |
| Factory immutable archive | Taxonomy `FactoryArchiveStore`: canonical JSON+gzip FactoryInput/NormalizationResult/expected FactoryResult. **Находится на `factory-archive` volume, не в SeaweedFS.** | Content-addressed `<hash>.json.gz`, temp+fsync+hard link без overwrite, byte/domain read-back (`src/taxonomy_agent/src/taxonomy_agent/services/factory_archive.py:44-112`). |
| ClickHouse `factory.core` | MergeTree с десятью Core fields, `ORDER BY (tenant_id,record_id)`. | До insert — duplicate/conflict read, после insert — read-back; используется complete-event search. Core не переносится в Iceberg (`src/taxonomy_agent/src/taxonomy_agent/services/factory_core.py:12-98`). |
| Materialization catalog | PostgreSQL `taxonomy_factory_materializations`: source-set/release/module/schema/range, physical hash/bytes/rows, state и pinned Iceberg table/snapshot. | Ready публикуется только после physical validation; public DTO не раскрывает physical path (`src/taxonomy_agent/src/taxonomy_agent/storage/factory_materializations.py:13-130`). |
| Local Parquet fallback | `<archive_root>/projections/...` на `factory-archive` volume. | Temporary file → schema/hash/row-count/logical read-back → `os.replace`; default standalone, но root Compose использует Iceberg (`src/taxonomy_agent/src/taxonomy_agent/services/factory_projection_store.py:44-216`). |
| SeaweedFS + Iceberg + Polaris | SeaweedFS хранит S3 bytes materialized modules; Iceberg — snapshots; Polaris — REST catalog/grants и metadata в `polaris_schema`. | Taxonomy выполняет replay archived sources, delete+append в одном snapshot и logical read-back; reads используют pinned snapshot, не current head (`src/taxonomy_agent/src/taxonomy_agent/services/factory_iceberg_store.py:209-294`). |
| ClickHouse DataLakeCatalog | Read-only module queries через Polaris REST. | Tenant/range predicates, allowlisted filters и pinned `iceberg_snapshot_id` (`src/taxonomy_agent/src/taxonomy_agent/services/factory_iceberg_search.py:55-114`). |
| SQLite/test fallbacks | Defaults Normalization/Taxonomy — local SQLite; Gateway tests поддерживают shared in-memory SQLite. | Это не root runtime storage. Parser production config требует PostgreSQL (`src/normalization_agent/src/normalization_agent/storage/db.py:20-54`, `src/runtime_gateway/src/runtime_gateway/storage/db.py:18-28`). |
| Trace/data volumes | `parser-data`, `normalization-data`, `taxonomy-data`, `clickhouse-data`, `factory-archive`, `seaweed-data`. | Root Compose перечисляет volumes в `compose.yaml:360-367`. Logicore и Gateway своих volumes не имеют. |

Factory persist выполняет последовательность archive write/read-back → PostgreSQL
record state → ClickHouse insert/read-back → `core_ready`. Archive, PostgreSQL и
ClickHouse **не образуют распределённую транзакцию**; промежуточные `failed`,
`archived`, `core_failed`, `core_ready` сохраняются для retry/reconciliation
(`src/taxonomy_agent/src/taxonomy_agent/services/factory_persistence.py:25-216`).

Source-set materialization перед записью повторно исполняет archived input через
`apply_factory`, сверяет expected result и вычисляет source-set identity. Полное
событие без полного module coverage не возвращается: используются
`materialization_required|materialization_incomplete`, не partial event
(`src/taxonomy_agent/src/taxonomy_agent/services/factory_materialization.py:87-156`,
`src/taxonomy_agent/src/taxonomy_agent/services/factory_event.py:45-153`).

### 7.2. Rust-агент/контур детерминированного исполнения

Отдельно инвентаризируются `src/rust_log_data_plane` и пользовательский план
`AUTONOMOUS_RUST_DATA_PLANE_PLAN.md`. План не изменяется и не считается
доказательством реализации.

#### Текущая реализация — confirmed

- Standalone CLI/library `log-data-plane` исполняет заранее подготовленные
  `FamilyBundle.json` без LLM. Это исторический R030 baseline, не подключённый к
  актуальным Registry production pipeline (`AUTONOMOUS_RUST_DATA_PLANE_PLAN.md:26-56`).
- Вход — FamilyBundle schema v1 с dispatch/parser/normalization/mapping revisions,
  taxonomy и compatibility hash; загрузчик проверяет schema/hash/consistency
  (`src/rust_log_data_plane/src/bundle.rs:10-69`).
- Реализованы Grok layers/stages, codecs `grok`, `cef`, `csv`, `kv`, captures
  constraints, ограниченный набор normalization operations и MP-like mapping/
  taxonomy checks. Unknown codec/operation отклоняется.
- Dispatch использует Aho-Corasick anchors/fallback и fail-closed
  `no_family|ambiguous_family` (`src/rust_log_data_plane/src/engine.rs:122-261`).
- Выход — `ProcessResult` с `ok/status/family/revisions/captures/normalized/event/
  errors/candidates` (`src/rust_log_data_plane/src/engine.rs:13-31`).
- CLI поддерживает `run`, `validate`, `verify`, `route`; zero evidence validate
  отклоняется (`src/rust_log_data_plane/src/main.rs:23-159`).
- Нет DB, HTTP server, LLM или network client. Читаются bundle/golden/input,
  пишется только явный `--output` или stdout.
- Исторический audit документирует 16 passed, но в этой инвентаризации `cargo test`
  — `not run`; Rust отсутствует в текущем fast/CI (`docs/AUDIT_2026-12-19.md:486-493`).

#### Граница текущей интеграции

Современный exporter от актуальных Parser/Normalization/Taxonomy releases в
FamilyBundle не найден; исторический `bundle.py` удалён
(`AUTONOMOUS_RUST_DATA_PLANE_PLAN.md:48-53`). Поэтому package fixtures доказывают
только historical bundle replay/parity, а не parity с текущими Registry releases.
Root Compose и Runtime Gateway crate не используют.

#### Что существует только в плане

Планируются Stage 0–5: современный exporter и parity baseline, immutable
CapabilityCase/evidence, coding worker, isolated builder, Normalization/Parser/
Taxonomy vertical slices, binary+bundle activation/rollback и полная автономная
приёмка (`AUTONOMOUS_RUST_DATA_PLANE_PLAN.md:319-363`). Это не реализованные
текущие возможности.

Текущий crate соответствует D0: unknown RAW/operation возвращает ошибку и не
вызывает LLM. Но план допускает CapabilityCase не только при отсутствующем
codec/operation, а также по benchmark после корректной декларативной реализации
(`AUTONOMOUS_RUST_DATA_PLANE_PLAN.md:109-187`). Performance-driven coding agent
для уже известной семьи потенциально противоречит принятому инварианту
«LLM/агенты только для неизвестных форматов». Это отдельный вопрос D9, а не
подтверждённый дефект текущего crate.

## 8. Документация, ошибки, модели и подходы к разработке

### 8.1. AGENTS/README и текущее состояние документации

Предусмотренная модель в целом правильная: корневой `AGENTS.md` — карта сквозных
правил, package `AGENTS.md` — maintainer-правила пакета, layer `AGENTS.md` —
конкретные правила слоя, `README.md` — пользовательская/разработческая карта.

| Документ/группа | Роль и фактическое состояние |
|---|---|
| Корневой `AGENTS.md` | Главный maintainer-навигатор. Концептуально актуален, но требует синхронизации с `REFACTORING.md`, новой retention policy и consumer maps. |
| Корневой `README.md` | Пользовательский обзор и quick start. Содержит устаревшие Exchange claims; исторические smoke-результаты без даты не являются текущими. |
| `RUNTIME.md` | Наиболее полный runtime-runbook. Содержит неточность «Gateway не пишет БД» и примеры/описания, расходящиеся с default Factory. |
| `REFACTORING.md` | Действующая директива read-only этапа и clean break, пока untracked. Не описание реализованной архитектуры. |
| `TEST.md`, `NOTES.md` | Пользовательские черновики/решения, не фактические test markers или runbook. |
| Factory/MP/Rust plans | Целевые/исторические планы и журналы, не доказательство текущей реализации или текущего gate. |
| `docs/AUDIT_2026-12-19.md` | Исходный аудит + resolution log 2026-12-21. Полезен исторически, но не является текущим fast gate. |
| Parser docs | README/REFERENCE/DREAM/CODE_EVOLUTION/ERROR_HANDLING имеют явные роли; agent AUDIT/OPEN_QUESTIONS помечены архивами; LESSONS — исторический журнал. |
| Normalization docs | README/AGENTS/layer docs/DREAM/ERROR_HANDLING — основные документы; IMPLEMENTATION_PROMPT и PORTING_TASKS правильно помечены superseded. |
| Taxonomy `AGENTS.md` | Содержит актуальные Factory, MP, requirements, traces и publication rules. |
| Taxonomy `AUDIT.md` | Исторические результаты, не актуальный capability reference. |
| Taxonomy `README.md` | Устарел: открывается как MP 8.0-only контур, migrations описаны только до 0005, default Factory/Core v2/modules/requirements фактически не представлены (`src/taxonomy_agent/README.md:1-7`, `:47-61`). |
| `agent_core`, runtime, coordinated, rule, SDK, Logicore, converter | Их AGENTS/README в целом разделяют maintainer-границы и пользовательские контракты; `UPSTREAM_README.md` не является локальным runbook. |
| Web | Нет package `AGENTS.md` или `README.md`, хотя корневой AGENTS ссылается на README/pyproject пакета. |
| Rust | Нет package `AGENTS.md`/`README.md`; есть Cargo files/tests и отдельный пользовательский план. |
| Deploy | Только Compose/SearXNG config, отдельного maintainer-навигатора нет. |

Статические признаки устаревания не означают, что вся документация неверна:
последние `AGENTS.md` и код во многих местах точнее старых README/AUDIT/plans.
Решение о требуемой структуре документации — D10.

### 8.2. Обработка ошибок

`src/parser_agent/ERROR_HANDLING.md` содержит правила, которые корневой
`AGENTS.md:24-43` фактически объявляет общими:

- различие `ToolMessage.status`, `payload.ok`, `payload.error` и exception;
- `invalid_tool_arguments` и `tool_execution_failed + exception_type`;
- catalog + recovery + dynamic + coverage;
- DB upsert/locks/transactions и запрет решать concurrency prompt-ом;
- разбор `tool_call_id`, side effects, compaction и feedback.

Но документ формально принадлежит Parser. Normalization дублирует значительную
часть тех же правил в `src/normalization_agent/ERROR_HANDLING.md`, а у Taxonomy
отдельного ERROR_HANDLING нет, хотя используется тот же catalog/tool/trace
подход. Это навигационный дефект: общий runbook не находится в корне или
`agent_core`; parser-specific `no_parser_matched`/lifecycle нельзя смешивать с
общим контрактом.

Дополнительные проблемы доказательности:

- Normalization `test_error_catalog_matches_golden` требует равенства catalog и
  `tests/fixtures/error_codes.json`, а общий `find_codes_in_tests` включает JSON
  fixtures в доказательство покрытия. Поэтому catalog mirror может формально
  «покрыть» коды без behavioral test реального emitter
  (`src/normalization_agent/tests/test_error_code_catalog.py:1-28`,
  `src/agent_core/src/agent_core/checks.py:46-53`).
- Parser `BOUNDARY_CODES`/declaration pins и Taxonomy bare literals также не
  равны вызову производственного emitter. Требуется отдельная классификация
  declaration, characterization и behavioral coverage.
- Полная parity-карта ERROR_CATALOG, middleware, recovery, retry/abort, feedback,
  side effects и state transitions уточняется отдельным направлением D10.

#### 8.2.1. Что действительно общее и что разошлось

Реально в `agent_core` вынесены LLM factory/default retries, metrics, prompting,
trajectory, request-only compaction, embeddings, websearch guards и repository
check mechanisms. При этом каталоги, `RegistryTool`, middleware, loops/budgets,
checkpoints, feedback/traces, state machines и ToolResult остаются отдельными.

| Область | Подтверждённые различия |
|---|---|
| Args/middleware | Parser возвращает code + `exception_type` без prose; Normalization/Taxonomy возвращают полный `Type: message`. Auto capability feedback есть только у Normalization/Taxonomy. |
| ToolResult | Во всех трёх — open `extra="allow"` envelope, не закрытая result schema. |
| Retry/terminal | Parser завершает сразу после current-case submit и не имеет GraphRecursion recovery; Normalization/Taxonomy используют до 3 completion attempts и InMemorySaver, Taxonomy умеет восстановить winning submit. |
| Budget boundary | Parser дополнительно запрещает новый stream при `model_calls >= max`; Normalization/Taxonomy используют только `>`, поэтому при exact max могут сделать ещё один model call. |
| LLM config | Parser передаёт env retry/temperature/streaming; Normalization/Taxonomy вызывают factory с defaults без аналогичных env controls. |
| Feedback signatures | Parser: agent+target+category+summary; Normalization: target+category+summary; Taxonomy: run_id+category+summary. Resolve guards и reopen semantics различаются. |
| Trace filtering | Parser фильтрует события по trace_id и incremental, и при финале; Normalization/Taxonomy incremental callback сохраняет общий raw целиком и может включать чужие trace_id. |
| Mutations | Parser `feedback` пишет БД без `mutates=True`. Factory `set_factory_case`, `submit_factory_case`, `request_factory_semantic_input`, `report_factory_feedback` также не отмечены mutates, хотя меняют state. Ordinary Taxonomy отмечает аналоги. |
| Response fallback | В `ERROR_HANDLING.md` остался `invalid_response` fallback, но фактический Parser loop любой финал без submit превращает в `case_submit_required`. |
| Stale ingestion | Parser `recover_stale()` всегда ставит `failed`, а `next_pending()` не фильтрует attempts: глобального max-attempts/dead-letter bound нет. Normalization в аналогичной ситуации делает dead_letter. |
| Freshness | Taxonomy publication повторно вызывает `normalization_release()`, но production callback читает cached `NormalizationService.snapshot.version`, а не свежий release. Recheck не доказывает freshness при внешней публикации. |

`research_failed` используется как Parser runner feedback category, но отсутствует
в Parser ERROR_CATALOG. Нужно отдельно решить, относится ли feedback category к
публичному error contract или является специальным исключением.

### 8.3. Модели данных и внутренние проверки

#### 8.3.1. Приблизительный census class definitions

Числа получены статически, без pytest и механического перечисления полей.
Service/fake agents и обычные helpers не считаются DTO; ORM counts точные.

| Роль | Parser | Normalization | Taxonomy | agent_core |
|---|---:|---:|---:|---:|
| Domain registry/core | ~15 | ~13 | ~13 | 0 |
| LLM/tool I/O | ~7 | ~2 | ~2 | 0 |
| Runtime/result/case/HTTP/settings/run-state | ~13 | ~13 | ~17 | 0 |
| Persistence ORM | **16** | **16** | **16** | 0 |
| Diagnostics/errors/analysis | ~8 | ~3 | ~2 | ~2 |
| Requirements | ~4 | ~11 | ~2 | ~3 |
| Dream | ~6 | ~2 | 0 | ~1 |
| MP/Factory/coordinated | ~7 | ~7 | **~53** | 0 |
| Test-only новые DTO/schema | ~2 | 0 | 0 | ~4 |

Вывод не сводится к «моделей много»: основное давление создают Taxonomy
MP/Factory/Coordinated family, requirements/cases duplicates и открытые envelope
типы. При этом ORM-таблиц поровну — по 16 на агента.

#### 8.3.2. Каталоги ошибок и общие модели

Статический подсчёт `_spec(...)`:

| Контур | Всего | `llm=True` | `dynamic=True` |
|---|---:|---:|---:|
| Parser | 259 | 164 | 74 |
| Normalization | 280 | 221 | 44 |
| Taxonomy | 208 | 208 | 85 |

Пересечения по точному имени: Parser↔Normalization 68, Parser↔Taxonomy 48,
Normalization↔Taxonomy 58, **все три — 47**. Это три независимых public
contract с частичным mirror, а не единый каталог. Recovery resolution тоже
различается: Parser/Taxonomy — exact + longest `prefix:`, Normalization
дополнительно поддерживает trailing space и вложенные `rule:error:details`.

`agent_core` своего ERROR_CATALOG не имеет; `ErrorSpec` у Parser/Normalization
дублируется, Taxonomy импортирует Parser `ErrorSpec`. Общих typed exception
hierarchy, recovery-envelope, loop/budget/checkpoint/feedback/storage нет.

#### 8.3.3. Дубли и неясные модели

- `ObservationCase`, `CaseForm`, `CaseResult` повторяются с разными pins/verdicts.
- `NormalizationResponse` и `TaxonomyResponse` почти совпадают;
  `FactoryResponse` не требует limitations для blocked, а `FactoryCaseForm` не
  проверяет `status=submitted ↔ submitted_result`.
- Normalization/Taxonomy `AnalysisEvidence`/`AnalysisFinding` почти дословно
  повторяются; Parser имеет отдельную более богатую TypedFinding модель.
- `ExtractionContract`, `ExpectedFieldContract`, `TransformationContract` похожи,
  но не эквивалентны по grammar/source checks и типам. Legacy single-capability
  aliases повторяются в requirements/API.
- `NormalizationResult`, `MappingResult`, `FactoryExecutionResult` и другие
  envelopes не имеют общего `ok == not errors` validator. Наличие `result` не
  эквивалентно успеху; Factory engine может вернуть partial Core/modules при
  `ok=false`, тогда как FactoryEventService partial event не отдаёт.
- `TaxonomyCaseRecord` используется ordinary и Factory readers с двумя разными
  payload schemas и без row discriminator; разделение зависит от process mode.
- `ToolResult` во всех агентах — `extra="allow"` с декларированным только
  `schema_version`: это open compatibility envelope, а не полный typed contract
  с обязательными `ok/error/recovery`.
- Общие `RegistryModel`, `canonical_hash`, `NAME`, `PARSER_ID` используются всеми
  агентами, но находятся в Parser domain, а не в `agent_core`.

#### 8.3.4. Внутренние проверки `agent_core`

| Механизм | Подтверждённые проверки и ограничения |
|---|---|
| Error codes | Missing LLM recovery блокирует, missing literal только warning. `scan_source` не видит `failure_result`, tuple returns, `add("code")`, assignments, computed errors и feedback categories. |
| Catalog→tests | Строковый scan, не вызов emitter. Normalization JSON fixture сам содержит весь catalog, поэтому warning-free coverage тавтологично. |
| Domain docs | `collect_models/check_model` проверяет docstring/description, но package module lists неполны. |
| Embedding | Numeric/finite/nonzero/dimension/cardinality checks; provider errors типизируются. |
| Websearch | RAW-like/IP/multiline/limit guards до HTTP; не абсолютная anonymization. |
| Exchange | Signature, self-address, naive time, blank subject/request/resolution. Но `exchange_resolution_required` отсутствует во всех трёх каталогах. |
| DreamTrigger | Positive/aware config и age/volume states; direct consumer только Normalization. |
| Compaction | Fold только model request; persistent history полная. Direct `fold_tool_call_arguments` negative keep/preview не закрыт отдельным test. |
| Trajectory/LLM/metrics/prompt | Append events/on_write, duplicates, timeout validation, usage status, hash/fence. |

`agent_core.exchange` и `dream_trigger` формально общие, но фактически имеют
по одному direct consumer: Parser и Normalization соответственно. Это не
соответствует правилу «обкатано несколькими агентами» и требует D10.

#### 8.3.5. Compatibility-only модели и поля

- Parser Dream consumer projections с `extra="ignore"`;
- open `ToolResult` во всех агентах;
- legacy single-capability aliases в Transformation/Semantic requirements/API;
- Factory Core v1, nullable event_modules/core_schema_version/unused_reasons/
  reuse_reviews/module description+fields;
- `TaxonomyService.map` как compatibility library path;
- `NormalizationCase.FieldMetadata` как ограниченная taxonomy projection.

### 8.4. Подходы к разработке

| Область | Документированный подход | Что важно отличать на практике |
|---|---|---|
| Слои | `agent/entrypoints → services → {engine, storage} → domain`; domain — форма/identity, engine — смысл, storage — persistence, services — оркестрация/вердикты, agent — LLM-решение. | Формальные forbidden contracts не всегда покрывают все запрещённые imports agent/entrypoints; Gateway HTTP-only граница не имеет полного source import contract. |
| Пакетные границы | Reverse imports запрещены; Runtime Gateway общается только HTTP; Coordinated — внешний composition root. | Parser/Normalization/Taxonomy также имеют explicit direct seams, поэтому «взаимодействие» не всегда HTTP и не одинаково оформлено. |
| Ошибки/вердикты | Вердикты и transitions выводит код; публичные коды требуют catalog/recovery/tests и синхронизации consumers. | Declaration/literal coverage не равен behavioral emitter coverage; catalog и scanners неполны. |
| Prompts/tools | Один системный контракт, запрет per-RAW/vendor подгонки; model-facing schemas и target filters. | Prompt goldens доказывают текст, не качество ответа модели; live smoke обязателен после loop/prompt/core. |
| `agent_core` | Только обкатанные несколькими агентами механизмы, без доменной семантики; расширения обсуждаются до кода. | Фактические consumers шире трёх агентов: Rule Orchestration и Coordinated также имеют imports. |
| Publication | Controller-owned validate/save/publish и обязательный replay/read-back; модель не принимает вердикт. | У Parser save/publish tools присутствуют в agent surface; у Normalization submit вызывает controller-owned session.save; это не одна универсальная форма. |
| Runtime | Известные форматы исполняются без LLM; authoring только для доказанных gaps и заканчивается replay. | `authoring=never` не означает отсутствие operational writes; GET/analysis/persistence могут создавать audit/migrations/artifacts. |
| Live/feedback | После loop/prompt/core — live smoke всех затронутых consumers и разбор feedback. | Smoke не входят в pytest markers/CI; часть скриптов проверяет только новый feedback, а не общий `open_feedback=0`. |
| Коммиты | Нижний регистр/prefix, тело с фактическими проверками, полный пакетный gate, осознанный `git add -f` для tmp. | `just test`, root fast и pre-push не эквивалентны; некоторые recipes не включают Pyright/acceptance, pre-push может запустить всё. |
| Статусы | «Готово» читается из актуальных docs/traces; doc и поведение исправляются вместе. | Старые README/AUDIT/plans и fixed `ok:true` reports не являются текущим доказательством; часть не имеет commit/image/run provenance. |

Clean break по `REFACTORING.md` отменяет собственную совместимость, но не отменяет
эти инженерные инварианты автоматически. Сохранение/изменение практик — D10–D12.

## 9. Производственные проверки и владельцы инвариантов

Проверки сгруппированы по инварианту/call path. Ссылка на test file означает
наличие релевантного behavioral или characterization test, а не подтверждение
текущего прохождения.

### 9.1. Taxonomy

| Семейство проверок | Owner и покрытие |
|---|---|
| Reference identity/scope и typed observation | `domain.models.taxonomy`, `services.reference`, `engine.observation`; selected reference, content hash, metadata/lineage, запрет RAW source. Tests: `test_taxonomy.py`, `test_runtime_28.py`, `test_observation.py`. |
| MP mapping/event semantics | `engine.mapping`: target/automatic/conditions/types/UTC/value maps/coverage/evidence, required fields, Enum/category/source/id, deny invariant. Tests: `test_mapping.py`, `test_event_validation.py`. |
| Closed MP AST и static validation | `engine.mp_siem`: закрытый RuBackup subset, parser/renderer/identity/unsupported constructs. Не MP runtime. Tests: `test_mp_siem_*`. |
| Search и semantic fallback | `services.search`, `services.semantic`: complete corpus, exact/semantic/hybrid, vector shape/finite/dimensions, honest lexical fallback. Tests: `test_search.py`, `test_semantic_storage.py`. |
| Drafts/publication/maintenance | Version-0, stale base/release, row locks, monotonic release, atomic reindex, exact fresh observation replay. Tests: `test_storage.py`, `test_postgres.py`, `test_runtime.py`. |
| Cases/agent loop/target modes | Case scope/freshness, code-derived verdict, outstanding slots, one-winner submit, bounded completion, repeated-mutation stop, latest validation/hash. Tests: `test_agent_phase.py`, `test_agent_prompts.py`. |
| XP и official SDK boundary | Formula compile/replay, exact bytes/hash, immutable artifact/read-back/download, SDK process/reference errors. Tests: `test_mp_artifacts.py`, `test_mp_sdk_tools.py`; live SDK — `not run`. |
| Requirements/research/traces/analysis | Immutable requirement payload/history/CAS/read-back, exact same-RAW discovery, research lifecycle, trace retention, typed findings/baseline. Tests: `test_requirements.py`, `test_traces.py`, `test_analysis.py`. |
| Factory Core/registry/execution | Core v2 shape/hash/origin, dictionary/module relations, all-or-nothing modules, normalized coverage, exact evidence, genesis/evolution/reuse. Tests: `test_factory.py`, `test_factory_control_plane.py`. |
| Factory archive/persistence/projections | Immutable archive, record states, ClickHouse identity, Parquet/Iceberg physical+logical read-back, source-set replay, tenant/no partial event. Tests: `test_factory_persistence.py`, `test_factory_projection.py`, `test_factory_materialization.py`, `test_factory_event.py`. |

### 9.2. Normalization

| Семейство проверок | Owner и покрытие |
|---|---|
| Domain registry/content identity | `domain.models.registry`: JSON-only fields, closed sources, capture pointers, `$raw` ban, component/profile uniqueness, stable content IDs. Tests: `test_normalization.py`, `test_registry_contracts.py`. |
| Deterministic normalize | `engine.normalize`: parser proof, strict supplied evidence, release/schema pins, component expansion, field/source/condition/priority/conflict/required/lineage checks. Tests: `test_normalization.py`. |
| Release validation | `engine.validate`: duplicate collections, brick/component IDs, registered transforms, parser/schema, mappings, positive/negative evidence и lineage. Tests: `test_normalization.py`, `test_normalization_dream.py`. |
| Types/transforms | Strict coercion, registered implementations, JSON schemas, timestamp offset/reference rules, no host clock/local timezone. Tests: `test_normalization.py`, `test_engine_golden.py`. |
| Extraction lifecycle | `engine.gates`, `services.extraction`, storage: pre-gates, implementation, regression, activation, revalidation/reopen, CAS/history. Tests: `test_extraction_requirements.py`. |
| Transformation bundle | `services.transformations`: revision/resume, parser escalation, one bundled research, all-capability replay/read-back. Tests: `test_transformations.py`. |
| Cases/tools/agent loop | Bound case, outstanding, candidate/draft/validation/hash, code-derived verdict, repeated failure/budget/partial recovery, terminal submit. Tests: `test_normalization_cases.py`, `test_normalization_agent.py`, `test_agent_limits.py`. |
| Workbench/publication | Candidate preview, version-0 drafts, stale checks, row locks, fresh parser read, atomic release/index/draft. Tests: `test_normalization_service.py`, `test_normalization_storage.py`. |
| Feedback/semantic index | Open dedup/recovery, document/model identity, finite nonzero vectors, dimensions, honest fallback; publication index failure блокирует release. Tests: `test_normalization_semantic.py`, `test_normalization_concurrency.py`. |
| Dream/scheduler/ingestion | Replay equivalence, review/apply baselines, leases/fences/artifacts, exact outbox replay/publication/read-back. Tests: `test_normalization_dream_*`, `test_dream_runner.py`, `test_ingestion*.py`. |
| Traces/analysis/API | Durable running trace, filtered read model, evidence findings/baseline, auth/readiness/release/maintenance/requirement errors. Tests: `test_traces.py`, `test_durable_traces.py`, `test_analysis.py`, `test_api.py`. |

### 9.3. Parser

| Семейство проверок | Owner и покрытие |
|---|---|
| Domain models/identity | Closed models, source/layer DAG, snapshot/component identity, research cross-block, case/coordinated shape, requirement/finding evidence. Tests: `test_layers`, `test_registry`, `test_case_form`, `test_requirements*`, `test_trace_analysis.py`. |
| Build/execute/dispatch | `engine.build`, layers/fields/tree/pipeline: dependencies, output contract, covered/ambiguous/unknown, CEF/CSV/KV/JSON, resource budgets, caches. Tests: `test_registry`, `test_pipeline_codecs`, `test_tree_matcher`, `test_security_limits`, `test_dispatch_cache`. |
| Release/compaction | Full release validation, positive/negative evidence, near-miss, compaction fixed point/equivalence и `not_checked` limitations. Tests: `test_quality_gates`, `test_characterization`, `test_dream.py`. |
| Storage/migrations | Schema constraints, release/draft/case locks, feedback/exchange, requirement CAS/history/read-back, ingestion leases, traces/analysis/Dream retention. Tests: `test_migrations`, `test_agent_authoring`, `test_requirements`, `test_dream_runner.py`. |
| Services/publication/semantic | Runtime parse, stale/validation/index rollback, research/index atomicity, semantic provider/fallback, workbench/pack/websearch. Tests: `test_registry`, `test_release_lifecycle`, `test_semantic`, `test_workbench.py`. |
| Agent/tools/loop | Target selection, tool schema/mutability, case scope/submission, response runner, middleware, budgets/retry/checkpoint/compaction. Tests: `test_agent_*`, `test_case_form`, `test_prompt_golden`. |
| API/entrypoints | Auth/privacy/budgets/read models, research replay, requirements, outbox, corpus verdict, Dream apply/scheduler, analysis trigger, visualization. Tests: `test_api`, `test_ingestion`, `test_release`, `test_dream*`, `test_trace_analysis`. |

Проверки «код объявлен» отделены от behavioral emitter tests: `BOUNDARY_CODES`,
`test_storage_exception_codes_are_declared` и catalog→literal pins подтверждают
наличие строки, но не вызов соответствующей ветки.

### 9.4. Надёжность самих checkers

Статически подтверждено, что текущие проверки не образуют полный census:

- Taxonomy domain-docs проверяет только `taxonomy, mapping, coordinated, mp_siem,
  search, errors`; Factory, requirements, analysis, case, response и mp_artifact
  не включены (`src/taxonomy_agent/scripts/check_domain_docs.py:8-13`).
- Normalization domain-docs не включает `domain.models.transformations` и
  `domain.models.analysis` (`src/normalization_agent/scripts/check_domain_docs.py:14-29`).
- Taxonomy checker сообщает `untriaged=0`, но пропускает assignment/append forms:
  статический кандидат `factory_case_verdict_mismatch` отсутствует в каталоге.
- Normalization AST scanner не видит generic `add("...")` и часть parser-generated
  errors; в P03/P04 найдены emitted sibling issues без catalog entries
  (`src/normalization_agent/src/normalization_agent/engine/validate.py:20-175`).
- `agent_core.checks.main_error_codes` лишь предупреждает о missing literals и
  возвращает 0; по тому же алгоритму у Taxonomy отсутствуют exact bare literals
  для 74 catalog codes, десять из них делегированы SDK suite
  (`src/agent_core/src/agent_core/checks.py:64-92`).
- `normalization_dream_attempts_exhausted` имеет catalog+bare-pin, но фактический
  production emitter не найден; retry gate сохраняет исходную error/dead-letter.
- `normalization trace sha256/bytes` записываются, но read-back их не сверяет;
  в отличие от Dream artifacts, corruption test не найден — `unverified`.

Это статические находки о силе проверок, а не результаты failing tests.

## 10. Тесты и подходы к тестированию

### 10.1. Статический census

Это подсчёт исходников, не pytest collection; параметризация увеличивает число
cases. Маркеры Native/MP/Factory отсутствуют.

| Пакет | Статический объём | Основные категории |
|---|---|---|
| Parser | **42 test files, 325 test functions**, включая **39 acceptance functions**. Формальные markers: `db`, `acceptance`. Все процессы получают `PARSER_TARGET_MODE=native`, MP/coordinated задаётся точечно. | Behavioral, characterization/golden, PostgreSQL, subprocess replay, static Docker/config, fake LLM/SDK/embeddings/websearch. |
| Normalization | **37 test files**; общее число functions не вычислялось в этом направлении. Формальный marker `db`; SQLite I/O часто входит в `not db`. | Behavioral, engine/prompt goldens, PostgreSQL, SQLite, fake agents/providers, API/controller/concurrency. |
| Taxonomy | **36 test files, 257 test functions**: **250 non-DB**, **7 DB** (6 PostgreSQL + 1 ClickHouse). | Behavioral, reference/prompt/AST/Core goldens, PostgreSQL, SQLite/local Iceberg/Parquet, fake SDK/agents/providers. |
| Остальные пакеты | Детальный per-file census не относится к этой итерации; root fast запускает их обычным `pytest -q`. | agent_core unit, Rule/Coordinated/Gateway deterministic unit/integration, SDK/converter/Logicore fakes и local docs. |

### 10.2. Что реально доказывают тесты

| Тип | Что доказывает | Чего не доказывает |
|---|---|---|
| Behavioral domain/engine | Typed errors, closed models, deterministic mapping, types, conditions, release/replay/read-back. | Unknown generalization, качество исследования новой семьи. |
| Characterization/golden | Drift runtime, prompt text, AST/formula, reference counts/hash, exact Core/output shape. | Правильность текущего поведения или соответствие целевому контракту. |
| PostgreSQL/concurrency | Real constraints, upsert/CAS/advisory locks, migrations, publication rollback. | Production HA, multi-process replicas, безопасность произвольного DSN. |
| SQLite/local integration | Storage behavior, migrations, Factory archive/Parquet/Iceberg local behavior. | Root PostgreSQL+Compose+Polaris+SeaweedFS+ClickHouse end-to-end. |
| API/controller | HTTP shapes/auth/errors, case/verdict/submit gates, injected replay/orchestration. | Реальный default LLM+DB path там, где runners/services замоканы. |
| Fake LLM/SDK/provider | Controller semantics, tool envelopes, budgets, recovery, reference search. | Model-authored semantic quality, official `rcc/normalizer-cli`, live embeddings, стоимость/время. |
| Subprocess replay | Deterministic fresh-process replay без model calls для конкретного corpus. | Empty-DB research и unknown coverage. |
| Static Docker/config | Compose topology, loopback, profiles, env completeness, non-root settings. | Build/run/health и соответствие image текущему дереву. |
| Historical reports/traces | Наличие задокументированного результата и его scope. | Текущую работоспособность без commit/image/run provenance и нового запуска. |

Особенности:

- Parser full Cisco fresh-process replay только в `test_release.py`; остальные 38
  acceptance functions покрывают case/registry/semantic/agent behavior. Routine
  исключает весь набор, а не только долгий replay.
- Normalization `test_transformations.py` целиком имеет `db` marker, но не
  использует `postgres_registry`/tmp SQLite: состояние зависит от ambient
  `NORMALIZATION_DATABASE_URL`/default DB.
- Taxonomy `test_factory_iceberg.py` использует local in-memory catalog, а
  `test_mp_sdk_tools.py`/artifacts преимущественно fake SDK/local docs.
- Taxonomy Factory prompt не имеет отдельного golden; большинство Factory
  research tests используют fake agents.
- `pytest.importorskip("normalization_agent")` в Parser Dream может скрыть два
  recovery/extraction scenario при отсутствии пакета.

### 10.3. Текущие code-check gates

Все результаты ниже — `not run` в этой инвентаризации.

| Gate | Фактический охват | Исторический статус и ограничения |
|---|---|---|
| Ruff | Root fast вызывает `uv run ruff check src` для 10 пакетов; package just часто `ruff check .`. | 2026-12-21 documented green. Root fast не lintит tests; набор правил ограничен, converter только E9. |
| Pyright | Root fast: Parser, Normalization, Taxonomy, Orchestration, Coordinated, Gateway, SDK, Logicore. | 2026-12-21 documented green. `basic`, только production src, tests excluded; agent_core/converter/Web/Rust отсутствуют. Parser/Normalization `just test` его не вызывают. |
| import-linter | Parser 4, Normalization 5, Taxonomy 4, Orchestration 3, Coordinated 1, Logicore 3. | 2026-12-21 documented green. Gateway/agent_core/SDK/converter/Web не имеют такого gate; часть текстовых слоёв не форсируется полностью. |
| Domain docs | Parser, Normalization, Taxonomy, Orchestration. | Исторически green, но текущие module lists неполны: requirements/Factory/analysis/transformation и др. отсутствуют. |
| Error codes | Те же четыре пакета: catalog→tests, AST emitters→catalog, recovery/duplicates. | Не доказывает полный behavioral census: warning-only missing literals, self-referential Normalization fixture, unrecognized assignment/helper forms. |
| Root fast pytest | Parser `not db and not acceptance -n2`, Normalization `not db -n2`, Taxonomy `not db`, остальные `pytest -q`. | Текущие counts unknown. Parser conftest при импорте может создать test DB даже для non-DB run. |
| Parser just | `just test` с DB без acceptance; `test-fast`, `db`, отдельный `acceptance`, `characterization`. | `just all` не включает acceptance; `just test` не вызывает Pyright. |
| Normalization just | `just test` с DB; `test-fast`, `db`, `characterization`; `types` отдельно. | Live/acceptance scripts не входят в routine; `types` отдельно. |
| Taxonomy just | `just test` non-DB static+pytest; `db` отдельно. | DB guard слабее своего docstring. |
| Rule/SDK/converter/Logicore | Package-local deterministic checks без DB. | Standalone smoke не входит в `just test`; Logicore не имеет generic domain/error-code recipes. |
| Root DB | Alembic трёх агентов в одном `parser_test`; Parser xdist 2, затем Normalization/Taxonomy последовательно. | Destructive, без dump/archive. Steps продолжаются после failed command. |
| Root acceptance | Только Parser `-m acceptance -n2`, native+lexical. | Не включает Normalization replay, Taxonomy/Factory/Logicore acceptance. |
| Pre-commit/pre-push | Конфиги только Parser/Normalization/Web: Ruff check/format и `pytest -q` на pre-push. | Автоматическая активация unknown; format меняет файлы; pre-push может запустить полный DB+acceptance вопреки routine gate. |
| GitHub Actions | Root fast на Windows + standalone Parser Compose config/build на Ubuntu. | Нет DB, acceptance, runtime/Factory/Logicore smoke, official SDK, artifacts upload, Web/Rust. |

### 10.4. Golden и overwrite practices

- Parser: runtime characterization и prompt goldens; перезапись через
  `PARSER_WRITE_PROMPT_GOLDENS=1` и `characterization_support.py`.
- Normalization: engine/prompt goldens; перезапись через
  `NORMALIZATION_WRITE_ENGINE_GOLDENS=1` и
  `NORMALIZATION_WRITE_PROMPT_GOLDENS=1`.
- Rule Orchestration: byte-stable bundle и MP formula golden.
- Все overwrite operations — `not run` и требуют отдельного разрешения.
- Явных markers characterization нет: роль определяется по структуре test file.

### 10.5. Live/Docker/SDK evidence

- Parser live smoke — отдельные ручные destructive scripts, без pytest live marker.
- Normalization live/empty-DB acceptance — отдельные scripts с destructive reset;
  часть использует lexical и не проверяет финальный feedback.
- Taxonomy `tmp/smoke_agent.py` использует live model, но fixture upstream, не
  живой upstream research; `acceptance_cisco_mapping.py --live` затрагивает один
  representative parser и перезаписывает artifacts.
- Runtime Docker `smoke_docker.py` и `smoke_authoring_docker.py` используют `up`
  **без `--build`**, поэтому mutable `*:local` images могут быть stale.
- Factory/Logicore smoke перезаписывают fixed reports и делают `down -v`;
  Factory research partial report удаляется после успеха, а старый final
  `ok:true` может остаться при новом failure.
- Official SDK report и unit `test_sdk.py` не равны: unit использует FakeRunner,
  historical official report требует отдельного прогона.
- Coordinated live имеет historical Native replay 6/6, но MP replay pending и
  external unavailable; destructive DB/report operations.
- Текущие duration/cost/pass rates — `not measured`.

### 10.6. Census остальных пакетов

Статические подсчёты `def test_*`/`it(`/`#[test]`, не collection; `passed` — только
исторические записи docs/reports.

| Пакет | Test файлы | Функции | Основные категории и исторический статус |
|---|---|---|---|
| agent_core | 10 | 52 | Unit на fakes; исторический docs **55 passed** (дрейф дерева). |
| rule_orchestration | 10 | 101 | Unit/integration, golden bundle/formula, fake SDK/process; docs **111 passed**. |
| coordinated_workflow | 1 | 3 | Integration на fake agent-stages + реальные backend; live report исторический. |
| runtime_gateway | 2 | 35 | Unit MockTransport/TestClient, static Docker config; Docker reports исторические. |
| mp_siem_sdk | 6 | 45 | Unit fake runner/embeddings; docs **45 passed**; official report исторический. |
| mpsiem_xp_converter | 28 | 111 | Unit + characterization/golden (замороженный native oracle); **not run**. |
| logicore_export | 3 | 13 | Unit StubSource/MockTransport + реальный converter; **not run**, smoke исторический. |
| web | 4 backend + 6 frontend | 29 backend + 40 frontend | Unit API routes (fakes), vitest DOM/api; исторически backend 29 / frontend 40. |
| rust_log_data_plane | 1 integration + inline | 16 | Cargo golden parity; docs **16 passed** (Docker, исторический), cargo **not run**. |

Ключевые находки:

- Runtime Gateway unit-тесты без явного run_store пишут/migrate общий
  `runtime_gateway.db` в cwd; ambient `RUNTIME_STATE_DATABASE_URL` влияет на тесты.
  Маркера `db` и coverage в `check-db.ps1` нет.
- Converter имеет пустой `test_norm_parser_smoke.py`, 2 env-gated skip-теста и 7
  vacuous `separator`-проходов в optimizer; `test_fixture_conversion.py`
  перезаписывает фиксированные `tmp/_test_results/*.yml`.
- Rust `verify_golden` сравнивает только ok/status/captures/normalized/event, не
  errors/lineage/revisions; property-тест «произвольный UTF-8 без паники» и
  отрицательные golden-кейсы отсутствуют.
- Web frontend покрывает не все страницы; `npm run build` не входит в текущий
  fast gate.
- Coordinated unit не проверяет CLI, resume после реального сбоя и live smoke;
  smoke хардкодит `55432/parser_test` и делает `drop_all`.
- SDK unit использует FakeRunner; реальные `rcc/normalizer-cli` — только
  отдельный `tmp/smoke_official_sdk.py` с hardcoded путём.
- `test_mp_acceptance.py::test_real_environment_can_be_constructed…` фактически
  не вызывает normalizer-cli; `check-acceptance.ps1` гоняет только Parser.

Противоречия docs/gates:

- `docs/AUDIT` заявляет включение Web/Rust в общий fast, тогда как
  `checks/check-fast.ps1:5-6` их исключает;
- CI — только root fast + standalone Parser Compose, без DB/acceptance/SDK/smoke;
- исторические numbers нельзя использовать как текущее прохождение;
- smoke `down -v`/фиксированные reports и `--build` отсутствуют в части скриптов.

## 11. Диагностика, ресурсы и cleanup

### 11.1. Подтверждённые текущие механизмы

- Parser/Normalization/Taxonomy trace pruning хранит ограниченное число succeeded и
  failed traces и удаляет остальные: `src/parser_agent/src/parser_agent/storage/
  observation_traces.py:94-103`, `src/normalization_agent/src/normalization_agent/
  storage/traces.py:95-103`, `src/taxonomy_agent/src/taxonomy_agent/storage/
  traces.py:98-106`.
- Dream artifact stores имеют отдельную retention logic.
- Iceberg materialization делает delete+append в новом snapshot; полноценная
  политика snapshot expiration/physical GC не задокументирована.
- `docker compose down` сохраняет volumes, `down -v` удаляет локальную runtime БД
  и releases (`RUNTIME.md:458-465`).
- Изолированные Factory и Logicore smoke завершаются `down -v --remove-orphans`
  для dedicated project (`src/runtime_gateway/scripts/
  smoke_factory_runtime_docker.py:620-634`, `checks/smoke-logicore-export.py:159-168`).
- Parser/Normalization test fixtures ограничивают drop/TRUNCATE именем
  `parser_test(_gwN)?`; xdist workers получают clones
  (`src/parser_agent/tests/conftest.py:7-20`, `:65-123`).
- Taxonomy PostgreSQL fixture проверяет только `url.startswith("postgresql")`,
  хотя docstring заявляет disposable `parser_test`; фиксированные Taxonomy tables
  удаляются до и после теста (`src/taxonomy_agent/tests/test_postgres.py:1`,
  `:39-80`). Это более слабый guard, чем у Parser/Normalization.

### 11.2. Документированное evidence, не текущий прогон

Сохранённый `src/runtime_gateway/tmp/factory_runtime_docker.report.json`
заявляет archive read-back, dedup/restart/crash recovery, cross-tenant denial,
cold/warm/restart materialization и multipart 16 MiB. Это `documented evidence`;
текущее окружение, DB contents, migration heads, containers и pass rate —
`unknown/unverified`, прогон — `not run`.

Общая политика archive lifecycle, snapshot retention, failed/succeeded retention
и restore пока отсутствует и вынесена в D6/D7.

### 11.3. Дополнительные operational-риски

- У всех трёх агентов `prune_traces` оставляет только последние N `succeeded` и
  N `failed`, затем удаляет все остальные rows, включая `running`. Завершение
  одного run может удалить параллельный running trace другого — статический
  риск, соответствующий concurrent test не найден.
- Старое правило `AGENTS.md:114-119` требует усекать smoke trace перед запуском;
  новая `REFACTORING.md:501-527` требует run-specific сохранения succeeded/failed
  материалов. Это прямой конфликт старого runbook и D7.
- Smoke используют fixed Compose projects/reports; exploratory second-family
  script разделяет project с Factory research. Повторные/параллельные запуски
  могут столкнуться или удалить ресурсы друг друга.
- Fixed reports часто не содержат timestamp/commit/image digest; `up` без
  `--build` может использовать stale mutable images. `docker image rm`/prune в
  исследованных скриптах не найдено, но image IDs/digests в reports не
  сохраняются.
- Persistent live smoke `smoke_reverse_requirements_live.py` и
  `smoke_semantic_discovery_live.py` проверяют только отсутствие нового feedback,
  допуская старый open feedback, хотя RUNTIME требует `open_feedback=0`.
- `authoring=never` запрещает LLM/cases/drafts/releases, но сохраняет Gateway
  audit; `persist=runtime` и `materialize=auto` пишут data plane. Analysis пишет
  собственные runs/findings, а `RunStore.get_run` через `session_scope` может
  выполнить `ensure_schema` и миграцию даже на GET. «Read-only» не всегда
  означает отсутствие writes.
- Фактический census живых Docker/БД ресурсов не выполнялся: projects,
  containers, volumes, images, DSN, размеры и владельцы diagnostics — `unknown`.
  Проверенной архивации с logical dump, restore, manifest и read-back пока нет.

## 12. Legacy, compatibility и избыточные сущности

Это инвентарь текущих механизмов, не решение об их сохранении. Все собственные
compatibility-ветки подлежат удалению по принятому clean break после ADR и
проверенной архивации; полезное поведение должно остаться только в одном
актуальном контракте.

### 12.1. Parser

- `normalization_to_parser` — compatibility bridge поверх `ExchangeRequest`;
  typed ExtractionRequirement является новым отдельным контуром.
- Ingestion ID v1/v2: v2 включает `(target_mode, raw)`, legacy native hash
  поддерживается чтением/миграцией; target-scoped queues и locks при этом новые.
- Legacy Exchange resolve намеренно не закрывает новый typed requirement.
- `Domain/ToolResult` открыт с `extra="allow"` и не является закрытой per-tool
  result schema — это открытая контрактная поверхность, не обязательно legacy,
  но требует D10.
- Старые smoke используют разные порты и исторические feedback flows; их
  совместимость с текущим Exchange-first mail — `unverified`.

### 12.2. Normalization

- Legacy extraction requirement Normalization→Parser и новый bundled
  TransformationRequirement Taxonomy→Normalization — две разные state machines,
  а не два названия одного механизма.
- `normalization_to_parser` — compatibility bridge поверх ExchangeRequest.
- `storage.legacy.convert_snapshot_payload` поддерживает старые
  ValueSet/MappingRule/NormalizationEvidence payload; прямой test этого
  conversion не найден (`src/normalization_agent/src/normalization_agent/storage/legacy.py:87-116`).
- Compatibility facades `update_run`/`claim_due` сосуществуют с production
  CAS/JIT variants; Dream legacy integer ID хранится рядом с UUID.
- Migrations содержат guarded backfill Dream rows/IDs/statuses/lease owner и
  legacy upgrade tests; legacy null `finished_at` участвует в retention.
- Legacy case JSON получает non-coordinated defaults; legacy single-field
  transformation view сосуществует с `capabilities[]` bundle.
- Legacy activation не закрывает новый typed transformation store.
- Compatibility `NormalizationService.dream` trigger отличается от durable
  scheduler по due semantics и не должен автоматически считаться эквивалентным.

### 12.3. Taxonomy

- Library/CLI default reference — MP 8.0, тогда как root Compose выбирает 28.0.
  Само наличие двух references — предмет D2, а не автоматически legacy.
- `FactoryCore.schema_version` допускает 1/2; `event_modules=None` только legacy;
  `FactorySnapshot.core_schema_version=None` сохраняет legacy hash как v1.
- `factory_core_matches` для expected v1 игнорирует additive `event_modules` и
  приводит actual v2 к сравнению v1.
- `factory_result_matches` игнорирует отсутствующие legacy module
  `description/fields`, но не values/hash.
- `unused_normalized_reasons=None` означает legacy definition и отключает новый
  structural coverage gate; `module_reuse_reviews=None` сохраняет legacy draft.
- Tests создают manufactured legacy archive/replay, но полного реального
  historical v1 registry migration corpus нет.
- Coordinated payload/legacy case defaults сохраняют чтение старых JSONB, что
  прямо тестируется как compatibility behavior.

### 12.4. Остальные пакеты и процессы

- `deploy` явно обозначен shared/legacy local infra.
- `mpsiem_lang_deprecated` — upstream legacy code без monorepo consumer.
- Старые plans требуют MP upgrade/legacy defaults; по решению владельца эти
  требования отозваны, но код пока описывает текущее состояние.
- `TEST.md` — черновик новой классификации, не compatibility-механизм.

## 13. Противоречия и пробелы

### 13.1. Документация и consumers

1. `agent_core/AGENTS.md` называет неполный consumer list: помимо трёх агентов и
   Web, прямые imports есть у Rule Orchestration и Coordinated Workflow
   (`src/rule_orchestration/scripts/check_error_codes.py:8-21`,
   `src/coordinated_workflow/src/coordinated_workflow/runner.py:9`).
2. Root `README.md:89-92` устарел относительно Taxonomy Exchange: заявлено
   отсутствие exchange-контура, хотя `RUNTIME.md:337-389` описывает reverse
   Taxonomy → Normalization → Parser requirements. При этом Taxonomy использует
   собственный durable semantic requirement contract, а не тот же direct
   `agent_core.exchange` import — два утверждения нельзя смешивать.
3. `FACTORY_LAKEHOUSE_DECISIONS.md:228-230` называет Factory research/reverse
   requirements нереализованными, хотя текущий код содержит их
   (`src/taxonomy_agent/src/taxonomy_agent/services/factory_research.py:17-177`,
   `src/taxonomy_agent/src/taxonomy_agent/services/factory_requirements.py:19-157`).
4. `docs/AUDIT_2026-12-19.md:490-493` описывает fast gate с frontend/Rust, тогда
   как текущий `checks/check-fast.ps1:5-6` намеренно их исключает. Это
   исторический, а не текущий контракт.
5. `src/mp_siem_sdk/README.md:125-132` ссылается на отсутствующий
   `tmp/cisco_agent_formula.report.json`; фактически есть другие XP/report files.
6. Root `.env.example` выбирает MP 28.0 и Iceberg, а standalone Taxonomy
   `ApiSettings` defaults — MP 8.0 и Parquet
   (`src/taxonomy_agent/src/taxonomy_agent/config.py:35-38`, `:69-74`).
7. Rust-план не совпадает с текущей интеграцией: современный exporter отсутствует,
   а performance-driven CapabilityCase требует решения о границе D0.
8. Logicore `/health/ready` не отражает невозможность MP-only export в Factory
   mode (см. раздел 4.1).
9. Примеры `RUNTIME.md:43-64` и `:87-145` не содержат обязательные Factory
   metadata и ожидают плоский event, тогда как default Factory требует metadata
   и возвращает `mode=factory + result`.
10. Runtime README/RUNTIME утверждают, что Gateway «не пишет БД», но фактически
    Gateway всегда пишет собственные run/stage audit tables, включая
    `authoring=never`; запрещены только writes в agent registries
    (`src/runtime_gateway/src/runtime_gateway/storage/runs.py:30-76`).
11. `src/runtime_gateway/README.md:31-49` не содержит
    `RUNTIME_TAXONOMY_MODE`, хотя именно оно выбирает Factory/MP в Gateway.
12. Core v2 назван «стабильным» в Taxonomy AGENTS, тогда как
    `AUTONOMOUS_FACTORY_PLAN.md:73-77` и
    `FACTORY_LAKEHOUSE_DECISIONS.md:24-37` оставляют acceptance незавершённой.
    Это разные статусы доказательства, а не один confirmed статус.
13. Coordinated README говорит о supplied formula для official validation, но
    hard `ok` workflow не требует official compile/replay; supplied formula не
    передаётся в final official-supply path (см. раздел 5.6).

### 13.2. Доказательства, которые пока отсутствуют

- Core v2 + live + lakehouse acceptance прямо назван незавершённым в
  `AUTONOMOUS_FACTORY_PLAN.md:73-75` — `unverified`.
- Финальная общая Factory integration acceptance остаётся следующим шагом в
  `FACTORY_LAKEHOUSE_DECISIONS.md:228-236` — `unverified`.
- Полный Cisco acceptance в текущем plan прямо обозначен как не запущенный —
  `not run`; исторические 11 parser IDs/1752 rows не повторялись.
- MP import и vendor acceptance не доказаны: XP содержит
  `external_acceptance=not_run`, coordinated использует `external=unavailable`.
- Coordinated official formula validation — `unverified`: наличие SDK tools и
  исторических reports не доказывает её для каждого runner execution.
- Parser/Normalization=`mp` вместе с Factory формально допустимо, но отдельного
  интегрированного acceptance не найдено.
- Standalone `target_mode=coordinated` с CLI reference 8.0 не считается
  подтверждённым supported path: поддержанный workflow жёстко использует 28.0.

### 13.3. Статические кандидаты на дефекты и пробелы контрактов

Все пункты требуют отдельного behavioral подтверждения и не представлены как
результаты failing tests.

#### Parser

1. `ambiguous_probe` и `empty_match` возвращаются из `engine/matchers/tree.py`,
   имеют behavioral tests, но отсутствуют в ERROR_CATALOG. Read-only AST scan
   нашёл 277 recognized emissions без uncatalogued, но scanner не распознаёт
   `failure_result(...)`, поэтому зелёный результат неполон.
2. `ingestion_lease_expired` присваивается в `storage/ingestion.py:134-146`, но
   отсутствует в catalog и не попадает в распознанные emitter shapes.
3. Dream-internal `required_field_not_in_output_contract`,
   `output_contract_type_mismatch`, `output_contract_nullable_mismatch`,
   `raw_capture_not_preserved`, `golden_rejected`, `golden_mismatch`,
   `feedback_resolve_failed` не представлены в catalog; неясно, внутренние это
   statuses или публичные коды.
4. Core `exchange_request_id_required` и `exchange_resolution_required` не
   перенесены в Parser catalog; осознанность adoption boundary не установлена.
5. `default_extraction_replay` проверяет captures/nullable/numeric bounds, но не
   `expected_contract.type` и grammar/source decomposition; default runners
   заменены fakes в tests.
6. `/v1/research` возвращает `after.version` после replay, но не требует его
   роста относительно `before.version`. Нужно решить, допустим ли intentional
   successful reuse без нового release.
7. Analysis baseline/lock глобальны и не target-scoped; trace имеет runtime_run_id,
   но не target_mode. Изоляция native/mp analysis history не доказана.
8. `_run_once(runtime_run_id=...)` сохраняет ID, но загружает traces без фильтра
   по нему. Изоляция evidence конкретного run не доказана.
9. Outbox record не содержит runtime_run_id, а `POST /v1/observations` не
   принимает HttpRequest; сквозная Gateway correlation persistent ingestion не
   показана.
10. Dream `update_run` не выставляет `finished_at` для `dead_letter`, хотя
    retention сортирует по этому полю; соответствующего test нет.
11. `PARSER_AGENT_COMPACT_KEEP_ROUNDS=0` описан в core/agent docs, но Parser
    Settings требует `gt=0`; поведение zero через env не проверяется.
12. Domain-docs не включает `domain.models.requirements`; resource-budget
    characterization для candidates/backtracks/deadline преимущественно
    declaration-only. `T/fixtures/dag` и `fixtures/axelnac/raw.log` не имеют
    найденных ссылок из текущих tests.
13. Background IngestionWorker, scheduled Dream apply, automatic analysis
    triggers и successful real native/mp agent construction не получили прямых
    behavioral tests в просмотренном наборе.
14. `recover_stale()` всегда ставит `failed`, а `next_pending()` не фильтрует
    attempts: stale recovery может продолжаться сверх max attempts вместо
    dead_letter. Тест покрывает только первый stale transition.
15. `uncovered_probe_remainder:{layer}` и
    `ambiguous_remainder_consumers:{layer}` имеют dynamic suffix, но в catalog
    объявлены `dynamic=False`; `explain_error` по суффиксу не находит spec.
    Тест пинит строку, но не вызывает recovery-resolution.

#### Normalization

1. `validate_normalization` реально создаёт 11 кодов, отсутствующих в
   ERROR_CATALOG и fixture: `duplicate_normalization_fields`,
   `duplicate_lookups`, `duplicate_transforms`,
   `duplicate_normalization_components`, `field_alias_conflict`,
   `transform_positive_evidence`, `transform_negative_evidence`,
   `component_binding_error`, `required_field_has_no_mapping`,
   `normalization_positive_evidence`, `normalization_negative_evidence`.
   `required_field_has_no_mapping` дополнительно пересекается по смыслу с runtime
   `missing_required_normalized_field`. AST checker не видит helper `add("...")`.
2. Domain-docs не включает transformations/analysis; catalog-only codes
   `preview_required`, `lineage_required`, `registry_validation_failed`,
   `normalization_dream_attempts_exhausted` не имеют найденных текущих emitters
   в тех же ролях.
3. `test_transformations.py` использует ambient DB state, несмотря на marker;
   SQLite tests в `not db` являются real I/O, а не чистыми unit tests.
4. FastAPI description «no LLM calls are made by this API» шире фактического
   поведения `/v1/research` и maintenance/transformation research.
5. Default HTTP research persistence не доказан (см. раздел 6.2).
6. Два Dream trigger paths не эквивалентны по due semantics.
7. Feedback `CAPABILITY_CATEGORIES` не является enforcement: custom categories
   принимаются, `mapper` разрешён, хотя recovery описывает parser/normalization.
8. Прямой test `convert_snapshot_payload` для старых registry payloads не найден;
   detailed 0008–0010 PostgreSQL data migration behavior — `unverified`.
9. Cross-registry TOCTOU lock отсутствует; compaction equal-run savings —
   `not measured`.

#### Taxonomy

1. Factory checkpoint несовместим с ordinary checkpoint сразу по нескольким
   контрактам: human message содержит `case_id=<id>` вместо `case_id: <id>`;
   `FactoryCaseService.case_status` не возвращает `workspace`; verdict preview
   передаёт hardcoded `ok=True`; `next_action` советует `set_case/submit` вместо
   `set_factory_case/submit_factory_case`; prompt описывает ordinary mapping
   workflow. Возможны пропуск status_provider и `KeyError("workspace")` на 10-м
   tool call. Соответствующих tests не найдено.
2. `factory_case_verdict_mismatch` присваивается в `agent/factory_loop.py:319-329`,
   но отсутствует в ERROR_CATALOG и tests; AST scanner это assignment не ловит.
3. `FactoryModuleSearchService.search` может вернуть `errors=["stale"]` вместо
   catalog `materialization_stale` (`services/factory_projection_search.py:150-157`).
4. `refresh_normalization_release` вкладывает `parser_not_found` внутрь общего
   `taxonomy_maintenance_failed`; его public/catalog статус не определён.
5. Domain-docs неполон, а 74 catalog codes не имеют exact bare literals по
   текущему алгоритму; missing literals — warning, не fail.
6. Taxonomy PostgreSQL fixture проверяет только PostgreSQL scheme и удаляет
   taxonomy tables на произвольном DSN. Root `check-db.ps1` продолжает следующие
   пакеты после failed commands, усиливая риск.
7. `test_factory_clickhouse.py` корректно создаёт UUID database и удаляет её в
   finally, но root DB не настраивает endpoint; без env test пропускается.

#### Cross-agent и `agent_core`

1. `SemanticRequirement.factory_record` входит в requirement identity, но не в
   `IMMUTABLE_FIELDS`; `update_requirement` не пересчитывает identity и не
   проверяет это поле. Payload можно изменить так, что ID перестанет
   соответствовать содержимому.
2. Normalization и Taxonomy incremental trace callbacks не фильтруют события по
   `trace_id` и сохраняют общий raw JSONL целиком; Parser фильтрует. На общем
   файле running row может содержать чужие trace IDs.
3. `mutates` не совпадает с фактическими side effects у Parser feedback и
   Factory case/semantic/feedback tools, поэтому kill-guard классифицирует их
   иначе, чем storage mutations.
4. `exchange_resolution_required` эмитится в `agent_core.exchange`, но
   отсутствует во всех трёх каталогах; test закрывает blank request_id, не blank
   resolution.
5. `research_failed` как Parser runner feedback category отсутствует в Parser
   ERROR_CATALOG; классификация feedback categories требует решения.
6. Taxonomy publication freshness recheck читает cached Normalization snapshot,
   а не гарантированно свежий release.
7. FactoryResponse/FactoryCaseForm не имеют части shape validators двух других
   response/case families; `FactoryExecutionResult.result` при `ok=false` не
   означает успех и не должен интерпретироваться по одному наличию.

### 13.4. Процессные и эксплуатационные противоречия

1. `.env.example` предлагает отдельный `RUNTIME_STATE_DATABASE_URL`, но root
   Compose передаёт только `RUNTIME_DATABASE_URL`; заявленный отдельный audit DSN
   через Compose не выбирается.
2. Coordinated AGENTS запрещает latest-selection, но development
   `finalize_rubackup_agent_payloads.py` выбирает последние кейсы по
   `updated_at DESC`; явного исключения нет.
3. `RUNTIME_STATE`/read-only semantics различаются от интуитивных: analysis,
   persistence и даже GET способны писать audit или мигрировать schema.
4. Runtime progress/duration ≤10 минут декларируется, но не enforced;
   фактические durations — `not measured`. Большие corpus допускают часы.
5. Fixed `ok:true` reports без commit/image/run provenance могут быть stale;
   особенно при `up` без `--build` и повторном failure после прежнего success.

Остальные противоречия добавляются по завершении направления ошибок и моделей.

## 14. Покрытие и ограничения этой инвентаризации

### 14.1. Покрыто статически

- цель и ограничения D0–D13;
- все пакеты и composition roots, роли, consumers и документы;
- режимы, defaults, MP reference 8.0/28.0 и допустимые/спорные сочетания;
- capability matrix трёх агентов и сравнительная механика LLM-агентов;
- сложное хранение (PostgreSQL, archive, ClickHouse, Parquet, Iceberg, Polaris,
  SeaweedFS, SQLite/test fallbacks) и Rust data plane;
- документация, ERROR_HANDLING, модели данных и внутренние проверки;
- per-file test census Parser/Normalization/Taxonomy и остальных пакетов;
- разработка/тестирование/check gates, golden и destructive operations.

### 14.2. Не запускалось и не заявлено как факт

- pytest/collection, cargo, Docker, БД, ClickHouse, SeaweedFS, LLM, официальный
  SDK — всё `not run`;
- живые ресурсы Docker/БД (projects, containers, volumes, images, DSN, размеры,
  владельцы) — `unknown`;
- durations, стоимости, pass rates — `not measured`;
- числа `passed` в docs/reports — исторические, не текущее прохождение.

### 14.3. Ограничения статического метода

- подсчёты моделей/test-функций приблизительные (class/`def test_`/`#[test]`),
  не включают параметризацию и runtime import effects;
- статусы `implemented/partial/divergent` означают наличие/полноту реализации,
  а не качество;
- статические кандидаты на дефекты (раздел 13.3) требуют behavioral
  подтверждения и не представлены как failing tests;
- «Parser проработаннее» подтверждено только структурой/полнотой покрытия, а не
  качеством результата.

### 14.4. Что требуется для завершения этапа

1. Выбор владельца по D1–D13 на основе разделов 4–13.
2. Проект ADR с вариантами и рекомендацией.
3. Перед любым прогоном — разрешённая и проверенная архивация диагностики.
4. Отдельный безопасный validation-прогон для перехода `unverified/unknown/not
   measured` в фактические результаты.
5. Конкретный план вертикальных срезов после выбора решений и независимое
   ревью плана.

До этих шагов инвентаризация считается завершённым **статическим** срезом, а не
доказательством работоспособности текущего дерева.
