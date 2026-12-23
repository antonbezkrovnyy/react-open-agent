# План автономной фабрики Parser → Normalization → Taxonomy

Статус: независимое ревью выполнено; замечания B1–B3, M1–M5 и minor учтены. Документ описывает
целевой контур, а не уже существующие возможности. Фактическое состояние обновляется после каждого
этапа отдельно.

## Фактическое состояние на 2026-12-23

- **Этап 0 выполнен.** Native Parser/Normalization и MP Taxonomy compatibility сохранены; routine fast/DB
  зелёные, отдельный полный Cisco acceptance в этом срезе не запускался.
- **Этап 1A–1C выполнен.** Gateway-owned runs/stages, durable traces/analysis и exact evidence reads
  подтверждены на непустой persistent БД после upgrade/restart. Isolated live run
  `2f89ac6acf60436182b85c56b93f690d` прошёл empty registries → три authoring releases → forced analysis
  всех агентов → deterministic replay → restart; open feedback 0. Synthetic Docker smoke также зелёный.
  Найденные в live composite finding identity, reference propagation, dynamic-port smoke и Taxonomy
  checkpoint conflict исправлены и покрыты тестами; Taxonomy budget увеличен до recursion 400 /
  160 model calls / 400 tool calls / 3600 seconds.
- **Этап 2A выполнен.** MP target требует formula и независимый official compile/replay; migration 0005
  сохраняет exact XP bytes/validation/release lineage в owning БД атомарно с mapping release. Taxonomy и
  Gateway выдают formula/graph/report/ZIP по exact artifact ID, поддерживается recovery mapping без XP.
  PostgreSQL integration подтверждает BYTEA read-back; persistent `log_runtime` обновлён без потери releases.
  Live case `f04ce59d6bbc4239a6fcabaf7b331336` после исправления MP DateTime representation прошёл official
  replay и download: artifact `19b8ebc1627788e8a154de4b2bd1454f0a11c9307158e3dd517f04aee46c8a1f`,
  positive normalized, 3 negatives rejected, open feedback 0, `external_acceptance=not_run`.
  Persistent `log_runtime` дополнительно подтверждён на существующих parser/normalization/taxonomy release 3:
  repair research 6 сохранил artifact `45f0d6a253d5b6f1f2daddebecd2164233cd40976ee4abdae41bd213da17faad`
  после обязательного replay полного parser negative set; positive normalized, все 5 negatives rejected,
  включая invalid port/PRI. ZIP/formula независимо скачаны через Gateway и совпали по bytes/hashes.
- **Этап 2B выполнен для MP consumer.** Taxonomy/Normalization/Parser владеют typed durable requirements,
  revisions/checkpoints, bundled `capabilities[]`, protected resume и replay-only closing. Live CEF bundle
  `a6bc4706487395932c88f65d7160e6f52453c638645dbc99cfcb0f2c8c614478` закрыт на releases 7/7/5 со всеми
  `src_ip`/`timestamp`/`user_name`; `latency_ms` bundle `b4726906d6c004fde0dab01ba558b4151890df0c00333368a025113e19d08834`
  закрыт на releases 8/9/7 с `backup_latency_ms=120` и `numfield2=120`. Оба повторно прошли `authoring=never`,
  новых feedback нет. Dream `b1464702-1110-49a4-94f1-33670e4bacff` прошёл equivalence и опубликовал
  Normalization 10; Taxonomy rebase 8 и оба replay на 8/10/8 зелёные, 10 старых feedback закрыты с evidence,
  open feedback 0.
- **Conservative automatic semantic discovery реализован.** `/v1/process` принимает только полный bundle из
  Taxonomy `/v1/requirements/discover`, исполняет его в текущем run и повторяет pipeline deterministic; pending —
  HTTP 202/`running`. Discovery не выводит значения из RAW: нужны exact historical evidence для той же RAW.
  Live requirement `15eb2a0e4bf59fb5cbc25a84c4bf606208aa261d6f932548d684f219eb69efad` закрыт на 8/10/8,
  replay без authoring и новых feedback прошёл. Полный Gateway orchestration проверен mocked HTTP contract tests.
- **Этап 3 выполнен.** Девять Core-полей v1, `event_type: Array(String)` с union/dedup `module_refs`, обязательный
  model-authored `origin_v1` как обычная extension, typed modules/lineage и pure additive publication реализованы.
  `TAXONOMY_MODE`/`RUNTIME_TAXONOMY_MODE` default `factory`; MP — явный opt-in. Migration 0007, genesis,
  exact-base drafts, двунаправленный scope guard, deterministic Taxonomy/Gateway `/v1/map` и typed FactoryResult
  работают без `FactoryResult.origin`. Non-empty MP upgrade/read acceptance и MP Docker smoke зелёные;
  Taxonomy 250, Gateway 26 и 6 PostgreSQL tests прошли. Isolated default-Factory Docker acceptance опубликовал
  model-authored genesis 1 (`b13ed5ec27fd2fcc8182ce17ad50c36ae103258607ab9471b146c4adfdd79e48`),
  подтвердил `origin_v1`, typed `/v1/process`, identical replay до/после restart и нулевые cases/MP artifacts.
- **Этап 4A выполнен.** Immutable archive envelope, migration 0008, `persist=none|runtime` и девять Core-полей v1
  в ClickHouse работают с independent read-back и tenant-scoped retry reconciliation. Benchmark на 50k rows
  выбрал `ORDER BY (tenant_id, record_id)`; isolated acceptance подтвердил `core_ready`, dedup/restart,
  post-insert crash recovery, identity conflict и cross-tenant denial без LLM/cases/MP artifacts.
- **Этап 4B (local Parquet) выполнен.** Migration 0009 хранит deterministic source-set generations и readiness.
  `/v1/factory/modules/search` поддерживает exact-release typed filters и `materialize=never|auto`; planner повторно
  исполняет archived input через `apply_factory` и сверяет полный expected result. Immutable Parquet имеет atomic
  write, schema/hash/row-count/logical read-back, overwrite identity guard и UTC decoding. Late arrivals создают новый
  source set. Изолированный Docker acceptance подтвердил cold `auto` → warm `never` → restart `never` с теми же
  generation/SHA256, archive/Core recovery, ready row и cross-tenant denial без cases/LLM/MP artifacts; report —
  `src/runtime_gateway/tmp/factory_runtime_docker.report.json`.
- **Этап 4C (target lakehouse) выполнен.** Migration 0010 связывает source set с `iceberg_table + snapshot_id`.
  Root Compose использует SeaweedFS 4.59, Iceberg/PyIceberg, Polaris 1.9.1 с JDBC metadata в `polaris_schema` общей
  PostgreSQL БД и ClickHouse 26.8.71.3 LTS `DataLakeCatalog`. Каждый exact source set публикуется одним atomic
  delete+append snapshot; search читает только pinned snapshot с tenant/range/allowlisted predicates. Bootstrap
  bucket/catalog/grants идемпотентен и проверяет storage config. Isolated acceptance подтвердил все FieldTypes,
  cold/warm/restart reuse, late-arrival second snapshot, failed-commit non-readiness, multipart 16 MiB + Range/List,
  Polaris JDBC после restart и cross-tenant denial без cases/LLM/MP artifacts; report обновлён в том же файле.
- **Этап 4D (complete event API) выполнен.** `/v1/factory/events/search` поддерживает tenant-scoped Core filters
  по record/time/type/severity/message, bounded pagination и `materialize=never|auto`. Каждый event собирается как
  `core + applied_modules + lineage + releases` после archived replay и exact day-range + `record_id` projection
  reads. Partial coverage не возвращает событие: `materialization_required|materialization_incomplete` содержит
  `missing_modules`. Изолированный acceptance подтвердил incomplete → auto → ready → restart на двух полных событиях.
- **Core v2 реализован, но ещё не принят.** Десятое поле `event_modules` содержит фактические applied module names;
  `event_type` сохраняет semantic dictionary values. Legacy v1 hashes/archives читаются через compatibility gates,
  ClickHouse получает additive column. Отдельные Core v2 + live + lakehouse acceptance ещё требуются.
- **Этапы 5–7 не выполнены.** Autonomous Factory research, Taxonomy Dream и Factory reverse-цепочку пока нельзя
  считать готовыми.

## 1. Цель

Развить три существующих агента в автономную, наблюдаемую и проверяемую фабрику обработки логов.
Пользователь через один API передаёт известные или неизвестные RAW, а система:

1. доказывает grammar и captures;
2. строит typed normalized observation;
3. выбирает целевую семантику: MP SIEM compatibility или собственную фабрику;
4. публикует candidates только через машинные гейты;
5. сохраняет traces, feedback, cases, drafts, releases и lineage;
6. запускает read-only анализ трасс и Dream-обслуживание каждого агента;
7. передаёт недостающие контракты между владельцами, включая Taxonomy → Normalization → Parser;
8. повторяет исходную RAW детерминированно и возвращает результат с release identities.

Parser Agent является наиболее зрелым эталоном case-form, bounded loop, evidence, release gates,
Dream и trace analysis. Это не разрешение механически копировать его домен в другие пакеты или в
`agent_core`: каждый агент сохраняет собственные модели, вердикты и правила публикации.

## 2. Исходная точка, которую нельзя выдавать за цель

Уже существуют:

- Parser: `native|mp`, deterministic dispatch/execute, case/research/feedback, persistent ingestion,
  Dream review/apply, observation traces и read-only Code Evolution после пяти новых parser ID или
  `parser-analyze --force`;
- Normalization: typed fields/transforms/lookups/components/profiles, evidence, releases, feedback,
  Exchange к Parser, persistent ingestion и Dream review/apply;
- Taxonomy: полный MP SIEM 8.0/28.0 reference, ordinary/semantic/hybrid search, typed observation,
  deterministic mappings с lineage, cases/research/feedback и gated drafts/releases;
- Runtime Gateway: единый `POST /v1/process`, `authoring=auto|never`, HTTP research endpoints трёх
  агентов, общий root PostgreSQL `log_runtime` и live-доказательство empty-registry → three releases →
  replay без LLM;
- Coordinated Workflow/Rule Orchestration: отдельный Semantic RuleSpec/RuleBundle контур и узкий
  RuBackup evidence; это не production data plane и не четвёртый агент.

Отсутствуют и должны быть построены, а не объявлены готовыми:

- Taxonomy Dream;
- reverse-цепочка требований у будущего Factory consumer и discovery за пределами exact historical evidence;
- собственный Taxonomy Factory, его Core/modules/storage/runtime и автономный research;
- доказанный общий Dream/analysis acceptance на одном стеке.

Web и Rust не входят в работу. MP import/vendor acceptance не заявляется без реального MP SIEM.
KUMA не добавляется. Production HA/TLS/multi-tenancy не являются результатом локального Compose.

## 3. Целевые режимы без смешивания понятий

### 3.1. Parser

Сохранить обязательный standalone `native|mp`:

- `native` — существующий собственный grammar/component registry;
- `mp` — authoring с official MP SDK/reference tools;
- coordinated — отдельный integration seam, не третий standalone target.

### 3.2. Normalization

Различать два назначения результата:

- **Native normalization** — собственная каноническая модель значений, типы и transforms. Она не
  наследует MP names и не проектируется под старые R028 aliases;
- **MP-compatible normalization** — тот же доказанный typed pipeline, но authoring guidance и gates
  учитывают фактического MP consumer и official MP tooling, без скрытой подмены canonical model.

Существующие `native|mp|coordinated` controller modes остаются совместимыми. Process-level
`NORMALIZATION_MODE=native|mp` выбирает consumer profile процесса; default `native` сохраняет текущее
поведение, а `/v1/research` обязан использовать фактическую настройку вместо hardcoded `native`.
Controller `target_mode` остаётся ортогональным механизмом tools. MP mode не разрешает `$raw`, не
убирает lineage и не подменяет Normalization Registry статическим списком MP-полей. Этап 1 включает
process-level propagation и отдельные native/MP API acceptance без изменения canonical domain.

### 3.3. Taxonomy

Пользовательские семантические режимы:

- **`mp`** — существующий MP SIEM compatibility контур. Полный read-only official reference,
  плоский MP event, current 8.0/28.0 selection, required/Enum/category/lineage validation. Его
  поведение и active releases не меняются при появлении Factory;
- **`factory`** — новый собственный контур по `src/taxonomy_agent/DARK_FACTORY.md` с изменением из
  раздела 4 этого плана. Собственные Core, dictionaries, modules, mappings, evidence и releases.

`native` у существующего agent tooling означает отсутствие MP SDK tools и не должен молча становиться
synonym Factory. Для процесса добавляется явный `TAXONOMY_MODE=mp|factory`; `TAXONOMY_REFERENCE`
применяется только к `mp`. Основной default — `factory`; MP compatibility включается только явным `TAXONOMY_MODE=mp`.

Первый срез выбирает **один active taxonomy registry на физическую БД**, а не scoped multi-registry:
при несовместимом non-empty active MP/Factory scope смена mode/reference отклоняется до любых
case/draft/release side effects. Factory acceptance использует отдельные Compose projects/volumes.
Upgrade на непустой MP БД обязан сохранить старые MP reads и обычный `mp` запуск.

Factory имеет собственный typed `FactoryResult`: Core, применённые modules (включая `origin_v1`,
когда он доказан), lineage и release identities. Отдельного `origin` в результате нет. Он не упаковывается
в MP `MappingResult` или плоский MP `event`.

### 3.4. Допустимые сочетания режимов

Выбор `NORMALIZATION_MODE` и `TAXONOMY_MODE` — **process-level**, а не отдельный флаг случайного
запроса. Controller `target_mode` выбирает только tools/контракт исследования.

| Semantic process | Controller `native` | Controller `mp` | Controller `coordinated` |
|---|---|---|---|
| Taxonomy `mp` | текущий локальный MP mapping | текущие official MP tools | только существующий RuBackup contour |
| Taxonomy `factory` | новый Factory agent loop без MP tools | отклонить до side effects | отклонить до side effects |

Parser и Normalization выбираются независимо, но MP tools запускаются только при совместимом
process configuration. Неподдержанное сочетание — typed `config_mode_mismatch`, а не молчаливый
fallback в другой semantic registry.

## 4. Factory Core и extensions

### 4.1. Минимальный Core

Из 13 полей исходного проекта убираются четыре Origin-поля, а состав события выносится в отдельное поле.
Core v2 содержит ровно десять плоских полей:

- `record_id`;
- `tenant_id`;
- `schema_version`;
- `received_timestamp`;
- `raw_reference`;
- `event_timestamp` (nullable);
- `event_type` (Array(String) semantic values versioned dictionary; при отсутствии доказанных типов — `[]`);
- `event_modules` (Array(String) фактически применённых module names; при отсутствии applied modules — `[]`);
- `event_severity` (nullable, closed severity dictionary);
- `message` (nullable).

Типы и обязательность сохраняются из исходного проекта: `record_id` UUID, `tenant_id` UUID/String,
`schema_version` Integer, `received_timestamp` DateTime64 UTC, `raw_reference` String обязательны
всегда. Остальные пять полей заполняются только доказанными значениями либо остаются `NULL`/`[]`.

Core стабилен и не расширяется агентом под отдельный vendor/RAW. Unknown — `NULL`, не строка
`unknown`; `received_timestamp` не подменяет доказанное `event_timestamp`.

### 4.2. `origin_v1` как обязательная model-authored extension

`origin_v1` обязан появиться в Factory Registry как первая предметная extension для сведений об источниках
событий. Это не code-owned схема: модель сама определяет его поля, типы, aliases, applicability, mappings и
positive/negative evidence по реальным normalized observations. Поля вроде IP/FQDN/hostname/product — кандидаты,
а не жёсткий список; неизвестные значения не выдумываются и DNS/reverse DNS не выполняется.

`origin_v1` не находится в Core и не смешивается с участниками сетевого взаимодействия. Отдельного
`FactoryResult.origin`, Origin API или origin-specific executor нет: применённый модуль возвращается среди
остальных modules и исполняется тем же generic engine. Source search использует его typed projection и связь
по общим record/tenant/time keys; пустой результат не означает мониторинг доставки. Политика нескольких
адресов источника определяется декларативным контрактом модуля до физического DDL.

Версионируемый словарь `event_type` содержит `module_refs` для связи с дополнительными доменами многие-ко-многим.
Core хранит массив уникальных типов; executor объединяет refs всех элементов и удаляет дубликаты. `origin_v1`
включается в refs только там, где модель доказала смысл источника. Ссылка выбирает кандидатов, но не отменяет
applicability/evidence checks и не заставляет заполнять модуль при отсутствии значений.

### 4.3. Словари и модули

- Severity — закрытый небольшой словарь `debug/info/warning/error/critical`;
- `event_type` — открытый версионируемый словарь: модель добавляет значения, aliases/descriptions и
  расширяет `module_refs` через draft/validation/publication с reuse-first, без dangling refs и regression proof;
- Module Registry — typed fields, aliases, applicability, mappings, positive/negative evidence,
  content identity и releases;
- новое поле появляется только с фактическим просмотром/фильтром/агрегацией или другим consumer;
- модель развивает декларативное содержимое, но никогда не меняет Core, runtime, DDL или код.

## 5. Общий operational contour

### 5.1. Run identity и наблюдаемость

Внешний идентификатор называется **`runtime_run_id`**, чтобы не смешивать его с существующим
Taxonomy research `run_id`, agent-local `research_id`, `case_id`, `trace_id` и attempt/owner IDs.
Gateway создаёт UUID до первого upstream call.

**Владелец run store — сам Gateway**, через отдельные `runtime_gateway_runs` и
`runtime_gateway_stage_runs` в собственной миграционной схеме. `RUNTIME_STATE_DATABASE_URL` по
умолчанию указывает на общий физический PostgreSQL, но Gateway не пишет в таблицы агентов, не
импортирует их storage/domain и не меняет их releases. Это не run record в чужом реестре.

- Run создаётся до первого upstream call и существует даже при полностью deterministic path,
  preflight error или отказе до создания agent case;
- stage attempts/status/error записываются до вызова и завершаются после него; completed HTTP run
  можно прочитать после restart;
- во все runtime/research/read APIs и ошибки идёт `X-Runtime-Run-Id` и соответствующее trace context;
  ответ и ошибки пользователя также содержат `runtime_run_id`;
- одинаковые RAW в разных вызовах получают разные `runtime_run_id`; чтение выполняется строго по ID,
  никогда по latest RAW/case/trace;
- agent-local `research_id`, `case_id`, `trace_id` и attempt IDs возвращаются как отдельные ссылки,
  не как замена внешнего run identity.

Единый read-only контур показывает request/run/stage status, case/research/trace IDs, drafts/releases/
content hashes, feedback status/category/evidence/occurrences, analysis runs/findings, Dream runs и
reverse requirements с revisions/closing releases.

**Durable trace inputs.** Parser продолжает использовать observation trace catalog. Normalization и
Taxonomy получают собственные trace catalogs со стабильным `trace_id`, `runtime_run_id`, local
case/research/attempt correlation, status, snapshot/release identities, SHA-256, gzip content,
created_at и retention. Файл сам по себе не является достаточным источником анализа. Deterministic
стадия без LLM не выдумывает trace: run/stage record остаётся источником статуса, trace catalog
содержит только реально записанные траектории.

Read APIs агентов предоставляют allowlisted typed DTO; Gateway компонует их по explicit IDs. Публичные
поля не включают host paths, DSN, tokens или произвольные tool payloads. Trace/feedback evidence может
содержать RAW, поэтому действует текущий loopback + optional Bearer trust boundary без заявления
production auth. Для Core, module projections, archive, catalog и run/requirement lookup добавляются обязательные
negative tests tenant isolation: нельзя выбрать чужой record или файл по ID.

### 5.2. Trace/feedback analysis у каждого агента

- Parser Code Evolution сохраняется отдельным read-only контуром;
- Normalization и Taxonomy получают собственные bounded tool-less анализаторы сохранённых traces и
  open feedback, typed findings, evidence validation и baseline только после `succeeded`;
- findings содержат minimal change, required tests и confidence; auto-apply/auto-merge запрещены;
- общий механизм переезжает в `agent_core` только после доказанного одинакового поведения у нескольких
  агентов. Доменные finding/verdict модели и каталоги остаются в owning package;
- после каждого live-прогона feedback разбирается, открытые жалобы не скрываются.

### 5.3. Dream каждого агента

- Parser и Normalization используют существующие durable review/apply schedulers;
- Taxonomy Dream появляется после собственного Factory Registry и обслуживает **только Factory**:
  duplicate/drift, aliases/descriptions, evidence-backed module/dictionary/mapping compaction,
  regression replay, semantic index и cleanup. Dream для MP mappings не заявляется; при
  `TAXONOMY_MODE=mp` Factory Dream worker явно `disabled/unsupported`, а не падает по расписанию;
- review всегда read-only; apply использует только typed operations и существующий release path;
- статусы `pending/running/succeeded/failed/dead_letter/interrupted`, leases, retry/backoff, pinned
  artifacts и retention документируются одинаково операционно, но без общего доменного supertype;
- baseline продвигается только после `succeeded`; failed gate не закрывает feedback/requirements;
  при смене Parser release Normalization сначала выполняет Dream apply с refresh_parser_pins,
  regression/equivalence и publish, и только затем начинает research нового формата; при смене
  Normalization release Taxonomy сначала выполняет exact-event replay stale mappings и только после
  доказанной идентичности публикует rebase или останавливается с `taxonomy_maintenance_failed`;
- root Compose получает opt-in maintenance workers; manual force и чтение runs доступны без watch;
- Dream не изменяет код/tools, не выполняет произвольный DDL и не требует ручного согласования в
  штатном доказанном пути.

## 6. Typed Exchange и reverse requirements

### 6.1. Направления и доменная свобода

Сохранить существующий Normalization → Parser Exchange и добавить Taxonomy → Normalization через
публичный Normalization HTTP/service seam. Taxonomy не импортирует normalization storage.

**Taxonomy запрашивает semantic capability и ограничения, а не навязывает canonical field name,
capture или grammar.** Normalization сама выбирает field identity/type/transform и возвращает
фактическую identity; только она формирует `ExtractionRequirement` для Parser.

Цепочка:

```text
Taxonomy: недостаёт semantic input
  → TransformationRequirement для Normalization
      → если capture уже есть: Normalization profile candidate/release
      → если capture отсутствует: ExtractionRequirement для Parser через существующий seam
          → Parser candidate/release
      → Normalization candidate/release и фактическая field identity
  → Taxonomy mapping/module candidate/release
  → replay исходной RAW
```

### 6.2. Владельцы state machine и исполнение

Использовать `agent_core.exchange` только для identity/signature/envelope, не перенося туда поля
требований. Каждый requirement содержит ID, exact revision, `parent_requirement_id`, causation links,
`runtime_run_id`, authenticated sender/recipient, parser/run scope, evidence, required contract,
blocking, status/history и closing release references. Sender/recipient выводится из доверенной
service identity на API boundary, а не из самостоятельно объявленной строки.

Владельцы:

- **Taxonomy RequirementClient** — создаёт запрос, сохраняет его ID и возобновляет исходный case после
  закрытия upstream, но не исполняет его за Normalization;
- **Normalization RequirementController** — принимает typed API, проверяет revision/scope, выбирает
  существующий profile или запускает Normalization research, создаёт Parser requirement при нехватке
  capture, повторяет Normalization replay и возвращает фактическую field identity;
- **Parser RequirementController** — исполняет ExtractionRequirement через обычный bounded parser loop,
  публикует через существующие gates и делает replay перед ответом;
- **Gateway** — только создаёт внешний `runtime_run_id`, передаёт его и отражает состояние пользователю,
  не закрывает requirements и не исполняет их script-ом.

Первый режим — **синхронный owning controller с durable checkpoints**, уже в Этапе 2 и без ожидания
maintenance workers из Этапа 6. Он может ответить `pending/blocked/failed` при budget/dependency
проблеме, но не выдаёт это за успех. Повторный `/requirements/{id}/execute` продолжает с сохранённой
стадии после restart. Поздний worker вызывает тот же controller, а не вторую реализацию.

### 6.3. Закрытие и восстановление

Получатель сам решает, достаточно ли существующего release, и не обязан публиковать новый. Каждый
закрывающий переход принимает exact requirement ID + revision + release/content identities + replay
report + read-back evidence. Generic `resolve_request`/`save_response` не может закрыть новый typed
requirement: существующий generic путь остаётся только legacy и не является обходом closing gate.

Исходная RAW повторяется после частичных публикаций и после полной цепочки. Partial case/draft/release/
requirement IDs сохраняются, распределённая транзакция не заявляется. Crash между upstream release и
closing восстанавливается по durable checkpoint; stale revision/scope отклоняется до side effects.
Письмо закрывается только после доказанного replay/read-back, а не после обещания агента.

## 7. Factory storage и deterministic runtime

Порядок обязателен: сначала domain + replay, затем физическое хранение по фактическим consumer.

1. **PostgreSQL** — dictionaries/modules/mappings, releases/drafts, cases/research/feedback, Exchange,
   outbox, Dream, materialization catalog;
2. **ClickHouse** — плоская типизированная Core таблица, generic module projections (включая `origin_v1`)
   и общий поиск; sorting keys/projections выбираются после benchmark реальных запросов;
3. **RAW + normalized archive** — immutable RAW, normalized values, lineage и все release/schema IDs;
4. **Единый pure mapping executor** — создаётся уже в Этапе 3 и исполняет только закрытые
   декларативные mappings. Storage и materializer в Этапе 4 вызывают именно его; второго executor,
   Python от модели или LLM runtime нет;
5. **Parquet** — archive и редкие предметные проекции, immutable разумно крупные файлы, read-back и
   одинаковое содержимое при повторной материализации одного release/range;
6. **Catalog** — module/tenant/range/schema/mapping release/files/min-max/count/readiness. ClickHouse
   получает конкретные файлы через `file()`/`s3()`, а не сканирует весь bucket;
7. **Hot/lazy/promoted** — только после фактических query metrics. Пороги и retention не выдумываются
   заранее; первый срез обязан доказать lazy materialization и повторное использование.

LLM не участвует в поиске или повторном применении active mappings. Сведения модуля об источнике
(IP/FQDN и др.) не считаются аутентифицированной идентичностью. Tenant — обязательная граница хранения и запросов.

### 7.1. Семантика `authoring=never` и data-plane writes

`authoring=never` версионируется как **запрет LLM, agent cases, drafts и registry releases**, а не как
запрет любых operational writes. Durable runtime audit runs не относятся к agent registries. Чистые
map/replay endpoints остаются полностью read-only.

Для `/v1/process` добавляется явный `persist=none|runtime` с default `none` для обратной совместимости.
Core, применённые module projections и archive записываются только при `persist=runtime`. Lazy search создаёт Parquet/catalog
только при отдельном `materialize=auto`; default `never` ничего не материализует. Изменение RUNTIME.md,
AGENTS и тестов side effects выполняется синхронно с реализацией, без молчаливой переименовки текущего
«strictly read-only» контракта.

### 7.2. Target module lake: SeaweedFS + Iceberg + Polaris

Целевой integration layer для предметных модулей фиксируется без MinIO и без обязательного time travel:
Parquet bytes хранятся в **SeaweedFS** через S3 API, таблицы и commits — в **Apache Iceberg**, catalog metadata —
в **Apache Polaris** через Iceberg REST. ClickHouse читает module projections через `DataLakeCatalog(catalog_type='rest')`.
Core остаётся нативной десятиколоночной MergeTree-таблицей с additive `event_modules` и не переносится в Iceberg.

PostgreSQL не дублирует Polaris: он хранит только Factory-owned semantic readiness — `source_set_hash`, exact release/
schema identities, `iceberg_table + snapshot_id`, `writing|ready|failed` и sanitized failure. Наш materializer публикует
через Iceberg writer/commit, поэтому собственный per-file S3-key registry не требуется. Late arrivals создают новый
source set и commit, а не молча подменяют готовое покрытие. Snapshots — commit metadata, а не обязательный user-facing
сценарий. Frontend подключается только к нашему HTTP API и никогда — напрямую к Polaris/SeaweedFS/ClickHouse;
tenant predicates и allowlisted filters остаются на backend.

Контур подключён после local Parquet acceptance и принят на реальном isolated stack: SeaweedFS
upload/Range/List/Multipart, Iceberg write/commit, Polaris REST, ClickHouse read-back всех FieldTypes,
cold/warm module queries, late-arrival source-set replacement, failed-commit non-readiness и cross-tenant denial.
Snapshots остаются внутренними commit identities и не отдаются frontend через module-search DTO.

### 7.3. Storage failures и recovery

Обязательны failure-injection тесты ClickHouse/archive/Parquet/catalog:

- частичный файл никогда не становится `ready` и не выдаётся за searchable результат;
- failed materialization не считается покрытием и имеет честный статус;
- retry идемпотентен по release/range/content identity и не создаёт дубли;
- read-back и hash/row-count/type проверки обязательны перед `ready`;
- crash между upstream release и requirement closing восстанавливает partial IDs без повторной
  публикации или потери требования;
- `failed` и `dead_letter` — разные сценарии; dead letter только после исчерчения attempts.

Hot/promoted и их пороги откладываются после реальных query metrics и не требуются для завершения
Этапа 7. Ограничение ≤10 минут относится только к routine fast/DB, не к Docker/live/full acceptance.

## 8. Этапы исполнения

Каждый этап имеет отдельный commit только после полного затронутого gate и обновления фактического
статуса документов. Не смешивать unrelated `DARK_FACTORY.md` и другие пользовательские изменения в
commit без явного намерения.

### Этап 0. Зафиксированный baseline

- Записать текущие режимы, runtime/authoring границы и уже доказанный live pipeline.
- Сохранить совместимость Parser/Normalization/MP Taxonomy и routine fast/DB ≤ 10 минут.
- Не объявлять новые возможности до их собственной приёмки.

### Этап 1. Observability и analysis parity

- Gateway-owned `runtime_run_id` + independent run/stage store и `X-Runtime-Run-Id` propagation во все
  runtime/research/read/error paths.
- Normalization/Taxonomy durable trace catalogs; allowlisted read-only run/status/trace/feedback APIs.
- Normalization process-level `NORMALIZATION_MODE=native|mp` propagation и отдельные API tests.
- Normalization/Taxonomy tool-less trace analysis с typed evidence и собственными тестами.
- Единый acceptance: deterministic-only run, pre-case failure, два одинаковых RAW в разных runs,
  tool failure, open feedback, forced analysis, точное чтение по ID после restart и tenant/security
  negative tests для read APIs.

Порядок внутри этапа: **1A** Gateway run store + propagation + trace catalogs; **1B** tool-less
analysis и read-only aggregation; **1C** live persistence/security acceptance. Ни одна следующая
часть не объявляется выполненной по результатам предыдущей.

### Этап 2. Durable MP XP artifacts и Reverse Exchange

**2A. Durable MP XP artifacts.**

- В controller `target_mode=mp` submitted `formula.xp` обязателен; Taxonomy controller независимо
  повторяет official `rcc` compile и `normalizer-cli` positive/negative replay на точном candidate.
- Точные `formula.xp`, `formulas_graph.json`, validation report, hashes, taxonomy/reference и
  parser/normalization/taxonomy release, case/research/runtime lineage сохраняются в общей PostgreSQL
  в owning `taxonomy_mp_xp_artifacts`; изменённый mapping и artifact публикуются атомарно.
- Read API и download `formula.xp`, `formulas_graph.json`, `validation.json` и ZIP package доступны по
  exact artifact ID через Gateway; read-back и byte/hash equality обязательны. MP import выполняет
  пользователь отдельно: `external_acceptance=not_run`, vendor acceptance не выдумывается.
- Без formula, успешных official gates или durable artifact MP authoring завершается failed; плоский
  event и успешный mapping release без XP не считаются завершённым MP-результатом. Старый native-tooling
  MP mapping режим сохраняется явно и не выдаётся за XP-producing MP target.

**2B. Reverse Exchange.**

- Taxonomy RequirementClient, Normalization/Parser RequirementControllers и durable checkpoints.
- Taxonomy → Normalization semantic capability request и Normalization → Parser extraction escalation.
- Parent/causation/exact revision, authenticated sender, dedup, resume и protected typed closing.
- Scope/revision/dedup/partial-failure/restart tests; generic resolve не закрывает новые requirements.
- Live acceptance с фактически недостающим normalized input и полной closing-цепочкой; после появления
  Factory повторить цепочку у фактического Factory consumer, а не только у MP.

### Этап 3. Factory domain без изменения MP

- Девять Core-полей, обязательный model-authored `origin_v1` как обычная extension, `event_type: Array(String)`
  с `module_refs`, dictionaries, Module Registry, mappings/evidence/releases; отдельного `FactoryResult.origin` нет.
- Единый pure mapping executor и deterministic Core/module replay на первом реальном corpus;
  именно этот executor повторно используется в Этапе 4.
- FactoryResult contract и config/scope rejection до side effects; non-empty MP upgrade acceptance.
- MP tests и references остаются зелёными; переключение только явное process-level `TAXONOMY_MODE`.

### Этап 4. Factory deterministic storage/runtime

- ClickHouse Core + generic module projections, RAW/normalized archive, generic module executor.
- Parquet materializer/catalog/read-back и повторное использование projection.
- Явные `persist=none|runtime` и `materialize=never|auto` без скрытых data-plane writes.
- Partial-file/failed-materialization/retry/read-back/tenant-isolation failure tests.
- Query benchmarks до выбора sorting keys/indexes; никакого speculative hot/promoted.

### Этап 5. Автономный Factory research/ingestion

- Agent tools для dictionaries/modules/mappings, covered/researched processing, retry/dead letter.
- Публикация контроллером после positive/negative/regression evidence и read-back.
- Live: known без LLM, unknown Core mapping, новый модуль, следующий compatible без LLM,
  negative applicability, cold и repeated предметный поиск, rejected candidate без публикации.

### Этап 6. Taxonomy Dream и общий maintenance contour

- Duplicate/drift/compaction/aliases только после regression equivalence.
- Opt-in workers Parser/Normalization/Taxonomy в root Compose.
- Read-only Dream/artifact API, retry/recovery/pinned/retention и failure-mail ordering tests.

### Этап 7. Финальная интеграционная приёмка

- Один clean Docker stack, один API, один PostgreSQL control plane и явные Factory/MP boundaries.
- Все нижеперечисленные сценарии выполняются на сохраняемом стеке, а не исчезающем smoke.

## 9. Обязательная сквозная приёмка

### 9.1. Operational contour

1. Полностью deterministic run и ошибка до первого agent case сохраняют `runtime_run_id` и читаются
   после завершения запроса/restart;
2. две одинаковые RAW получают разные `runtime_run_id`; stages/traces/feedback выбираются строго по ID;
3. forced analysis каждого агента читает durable traces/feedback, не меняет Registry и ссылается только
   на существующие evidence IDs; собственные audit runs/findings — единственная разрешённая запись;
4. restart сохраняет releases, requirements, runs, findings и traces.

### 9.2. MP compatibility и Normalization modes

1. В отдельном MP project/volume: empty registry → unknown RAW → releases → точный MP event →
   `authoring=never` replay без LLM;
2. непустая MP БД после upgrade сохраняет старые reads/releases; попытка `factory` запуска отклоняется
   до side effects; MP reference не меняется молча;
3. Normalization native и MP-compatible process configurations проходят собственные API/live checks,
   без `$raw`, с полной lineage и явным выбором process mode;
4. существующий MP compatibility suite и official SDK replay остаются зелёными, но MP import/vendor
   acceptance не выдумывается;
5. при добавлении нового формата поверх непустого registry старые profiles/mappings не ослабляются:
   сначала Dream обновляет parser pins через regression/publication, затем Taxonomy подтверждает старые
   mappings fresh exact-event replay, и только после этого выполняются research и replay;
6. MP target authoring сохраняет XP в общей БД атомарно с mapping release, после restart возвращает
   exact artifact ID и скачивает ZIP с byte-identical `formula.xp`, `formulas_graph.json`,
   `validation.json` и manifest; failed compile/replay не создаёт downloadable success artifact.

### 9.3. Factory

1. В отдельном Factory project/volume: unknown RAW → Core + model-authored modules с lineage/releases →
   deterministic replay/search; повтор без LLM;
2. Core не содержит extension values; `event_type` хранит semantic types, `event_modules` — фактические module names;
   обязательный model-authored `origin_v1` обеспечивает source search через обычную typed module projection;
3. новый предметный домен получает модуль, следующий compatible event использует его без LLM,
   negative evidence модуль не активирует;
4. cold Parquet строится по запросу, read-back проверен, warm повтор использует готовую проекцию;
5. rejected candidate и partial materialization не публикуются/не становятся ready.

### 9.4. Exchange, Dream, failures и безопасность

1. Taxonomy обнаруживает недостающий input → Normalization → Parser → releases → исходная RAW replay;
   цепочка доказывается также у фактического Factory consumer;
2. requirements закрываются только exact revision + release IDs + replay/read-back; crash/restart
   продолжает durable controller без потери partial IDs;
3. review Dream каждого агента read-only; apply проходит gates или честно не публикует; в MP mode
   Factory Dream `disabled/unsupported`;
4. контролируемый `failed` оставляет feedback и baseline; отдельный attempts-exhausted сценарий даёт
   `dead_letter`; затем feedback разбирается и закрывается с evidence, а не удаляется;
5. read APIs не раскрывают host paths/DSN/tokens/arbitrary tool payloads и проверяются на отсутствие
   cross-tenant run/requirement/file/Core/module/archive/catalog доступа;
6. после доказанного разбора финальный open feedback равен нулю, все findings имеют существующие IDs;
7. routine fast+DB ≤ 10 минут; full parser acceptance и Docker/live acceptance запускаются отдельно
   и не считаются выполненными без фактического запуска.

## 10. Метрики, которые заменяют «количество созданных правил»

- covered records без LLM и время повторной обработки;
- research duration и publication success/failure по стадиям;
- число reuse/extend/new definitions и rejected candidates;
- trace/model/tool usage, compaction и budget stops;
- open/resolved feedback и retry/dead letter;
- Dream findings, duplicates/drift и regression результат;
- Core/module query latency;
- cold materialization и warm repeated query latency;
- объём Core/archive/projections и фактический lazy reuse.

Метрики не должны стимулировать создание новых модулей вместо reuse или публикацию недоказанных rules.

## 11. Правила реализации

- Соблюдать package AGENTS и import-linter; reverse imports запрещены.
- Новые public error codes — ERROR_CATALOG + bare literal в тесте реального emitter.
- Вердикты/status/verdict transitions выводит код, не модель.
- Никаких vendor/RAW-specific system prompt подгонок.
- Новые таблицы/поля/модули — только с фактическим consumer этапа.
- Изменения agent loops/prompts/core требуют live smoke всех затронутых потребителей и feedback review.
- Не параллелить прогоны, которые сбрасывают `parser_test`; Docker acceptance использует отдельные
  проекты/volumes либо явно сохраняемый локальный стек и никогда не сбрасывает пользовательскую БД.
- `DARK_FACTORY.md` остаётся user-owned архитектурным источником и не коммитится случайно. Итоговые решения
  владельца фиксируются здесь: десять Core-полей v2, `event_type: Array(String)` semantic types с `module_refs`,
  `event_modules: Array(String)` с фактически применёнными modules, обязательный
  model-authored `origin_v1` как обычная extension и никакого `FactoryResult.origin` или code-owned Origin-схемы.
  Политика нескольких адресов источника и физический DDL выбираются только по декларативному контракту модуля.
  Taxonomy Dream ограничивается Factory Registry и не объявляется для MP mappings.
