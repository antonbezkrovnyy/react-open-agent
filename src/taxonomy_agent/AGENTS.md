# AGENTS.md — taxonomy_agent

Третий контур: `normalized + lineage → MP SIEM event + mapping lineage`.
Этот файл — правила работы в пакете; README.md описывает публичный контракт.

## Граница вертикального среза

- Реализованы домен, детерминированный engine, полный search service, read-only
  bundled reference MP SIEM 8.0, SQLAlchemy/Alembic storage, публичный runtime и
  bounded LLM loop с case/research/feedback. Durable Dream и typed ingestion outbox имеют реальных
  CLI/worker consumers и описаны в `DREAM.md`; новые таблицы без consumer по-прежнему запрещены.
- WP1 MP syntax contour живёт отдельно от `MappingRule` в `domain.models.mp_siem` и
  `engine.mp_siem`: закрытый AST, renderer/parser и static validation RuBackup 603.
  `syntax_version="28.0"` не смешивается с taxonomy target/hash; MP runtime, import и
  codec emulation здесь не реализованы. Новые constructs добавляются только с consumer,
  официальным evidence, round-trip/static тестами и каталогизированными ошибками.
- Единственный вход mapping — `TaxonomyObservation`, собранный `build_observation`
  из `NormalizationResult`, ParserDefinition.description, release metadata и полного
  набора FieldDefinition + lineage. Отсутствующие metadata дают typed errors; типы и
  описания не выдумываются. RAW существует только как `raw_evidence`, не как source.
- Слои: `agent/entrypoints → services → {engine, storage} → domain`. Домен отвечает
  за форму и content identity, engine — за mapping и семантическую валидацию,
  storage — только за persistence, services — за I/O и оркестрацию.
- `save_draft` принимает только version 0; `publish_draft` — единственный release path.
  Draft-id включает base_release + normalization_release + snapshot. Публикация
  валидирует все mappings/evidence, монотонна и атомарна с semantic reindex.
- Runtime `map_raw` использует существующий `RuntimeNormalization`, настоящие
  ParserDefinition/FieldDefinition и возвращает только `MappingResult`;
  канонический typed вход — `map_normalized`.
- Вердикты `reuse/extend/new_mapping/blocked` выводит код из base/candidate и
  валидации; `CaseForm` слота verdict не имеет. Модель возвращает decision, который
  loop сверяет с кодовой деривацией и winning submit.
- Production `AuthoringMpTaxonomy.research` использует `recursion_limit=400`; дефолтные budgets —
  160 model calls, 400 tool calls и 3600 seconds (`TAXONOMY_AGENT_MAX_MODEL_CALLS`,
  `TAXONOMY_AGENT_MAX_TOOL_CALLS`, `TAXONOMY_AGENT_DEADLINE_SECONDS`). `InMemorySaver` сохраняет
  partial history для trace после recursion stop; checkpoint даёт read-only ledger и не запрашивает
  MEMORY/final/blocked вместо продолжения tools. Превышение бюджета остаётся failed, а не публикацией preview.
- Agent tools не сохраняют и не публикуют. `submit` использует последнюю успешную
  валидацию и case research identity; контроллер затем вызывает save/publish. Winning terminal
  submit восстанавливается кодом после graph/budget stop по case+research+state_hash+preview;
  `budget.exceeded` остаётся честным, незавершённый case по-прежнему failed.
- Compact `inspect_normalization` не отдаёт lineage или RAW без явного запроса, но включает
  normalized `allowed_values` из FieldDefinition для полных closed-domain value maps.
  Если compaction скрыла inspection, повторяется compact, а не full ради восстановления
  значений. Для MP validation compact/full также содержат полный parser-owned `negative_evidence`;
  агент обязан проверить все записи, а не самостоятельно выбранную выборку. Полный observation остаётся
  внутренним engine input и доступен с `detail='full'` для аудита.
  Ordinary evidence создаёт контроллер из этого observation и `apply_mapping`; skeleton
  workflow и observation markers запрещены. Custom evidence не переписывается.
- `search_mappings` ограничен scoped parser по умолчанию и bounded summaries; полные
  definitions возвращаются только для выбранных результатов с `detail='full'`. Opt-in
  `all_parsers=True` включает tokenized AND query и deterministic ranking для sibling
  conventions; summaries содержат sources/targets, текущий normalization release предпочтителен.
- Compact guidelines и stable prompt обязаны сохранять semantic invariants: action/object/status,
  полный monotonic severity map, reviewed category policy, subject/event_src, dedicated
  targets и semantic preview review. Обычная model-facing upsert schema не содержит evidence
  или `expected_event`; controller-derived evidence остаётся внутренним контрактом.

## Непреодолимые правила

- Не менять normalized-схему под старые имена R028 (`src_ip`, `dst_ip`, `action`).
  Mapping пишется против актуальных полей Normalization Registry.
- MP event всегда плоский. Неизвестные и automatic taxonomy fields запрещены. Для
  `action=deny + object=connection + status=failure` engine возвращает
  `semantic_action_result_conflict`: успешный запрет имеет `status=success`.
- Девять required fields выводятся из `TaxonomyField.required`, а не из отдельного
  списка в engine. Нельзя подставлять defaults или текущее время.
- Каждый normalized field либо участвует в mapping, либо имеет непустую причину в
  `unused_normalized_reasons`. Условный mapping — явный способ обработки формы
  источника; condition, не совпавшая с наблюдением, просто не создаёт target.
- Если meaningful distinct normalized value не имеет dedicated non-automatic target,
  строки сохраняются в свободные `datafield1..10`, signed integers — в `numfield1..5`;
  специализированный counter предпочтительнее `numfield`. Hashes/internal identifiers,
  interface names и labels нельзя выбрасывать только из-за отсутствия dedicated field.
  Для дублей, transport-only metadata, исчерпанной ёмкости и неподдерживаемых типов
  нужна конкретная unused reason. Engine проверяет наличие reason, но не оценивает её
  смысл: semantic acceptance обязателен для изменений mapping prompt/инструкций.
- Любое output field имеет mapping provenance: normalized source/constant, исходное
  значение, condition/timezone и фактически использованный `value_map`.
- Повтор одного входа обязан давать равные event, lineage, errors и
  `unmapped_normalized`; порядок ошибок стабилен.
- Новый машинный код ошибки требует записи с recovery в `ERROR_CATALOG` и
  bare-литерала в тесте, который вызывает настоящий emitter.
- Closed model-facing tool arguments используют typed Pydantic models; `definition: dict` не должен скрывать
  доменную схему. Regression проверяет `convert_to_openai_tool`; сложные validation responses содержат
  `valid_example`, preview errors — явный `error/recovery`.
- Все доменные модели и поля документированы. Новые поля появляются только вместе
  с потребителем.

## Reference и полный поиск

`reference/mp_siem_8.0.json` извлечён READ-ONLY из исследовательского SQLite R028.
Это данные, а не executable seed: 212 fields, 232 enum values, 222 categories.
При обновлении reference пересчитать `content_hash`, сохранить каноническую
сортировку и обновить count/hash-тесты осознанно. Старые mapping revisions из той
же БД не являются источником normalized names.

Отдельный read-only `reference/mp_siem_28.0.json` содержит 301 field, 311 Enum values и
311 categories; canonical hash `46690162f81b263d3a8e3b09b63e2aa202af0a52498616eff3e9173ec4e05972`.
`load_taxonomy("mp_siem_28.0")` загружает его для MP variant validation, а вызов без аргумента
сохраняет legacy 8.0 behavior. Syntax version и taxonomy content identity не смешиваются.

Ordinary/semantic/hybrid search обязан покрывать ВСЕ documents выбранного snapshot
(666 для 8.0, 923 для 28.0), включая optional, datafield/numfield, descriptions, Enum values
и полную category hierarchy. Каждый документ
имеет `description_en` и aliases (curated для required/network/semantic fields, deterministic
fallback для остальных); оба языка участвуют в exact text и embeddings без query-time translation.
Summary сохраняет `metadata` (тип/flags/Enum owner/category hierarchy), а full добавляет
text/content_hash. Индекс
персистируется per embedding model; embedding I/O только в services через
`agent_core.embedding`. Lazy reindex и publication reindex атомарны с их транзакцией.
`provider_mode` честно сообщает `semantic`/`lexical`/`lexical_fallback:<диагноз>`.
Нельзя сокращать поиск до required fields или глобально отключать настроенный provider.

## Controller target modes и выбор reference

- Модули MP-контура: `services/mp/{runtime,publication,ingestion,artifacts,normalization}.py`,
  `agent/mp_tools.py` и `storage/mp/artifacts.py` (MP-only persistence вне mode-neutral
  storage-корня); `services.runtime` — нейтральный фасад с
  `runtime_class_for_mode` (ленивый MP-импорт: Factory-процесс не грузит MP SDK),
  shared `services.ingestion` диспатчит по `record["mode"]`.
- `AuthoringMpTaxonomy.research`/`run_suggest` принимают `target_mode=native|mp` (default `native`).
  Native не получает MP SDK tools, formula/task arguments или XP prompt instructions и
  не запускает SDK; обычный taxonomy search/mapping остаётся. `mp` добавляет SDK tools и обязательную
  `mp_formula`; controller независимо повторяет official compile/replay перед publication.
  Собранный prompt всегда получает и `service.taxonomy`, и target mode, поэтому 28.0 guidance не подменяется 8.0.
- `RuntimeMpTaxonomy(..., taxonomy=...)` требует явный `mp_siem_8.0|mp_siem_28.0` без implicit default;
  HTTP/CLI/Dream/Outbox соблюдают тот же контракт. Одна БД не используется как два одновременных active
  taxonomy registry: cross-reference active release отклоняется typed scope error.
- MP static validation не является runtime replay или external acceptance.
- Для MP `/v1/map` и `/v1/research` обязателен exact `parser_formula_sha256`: Taxonomy через owning Parser
  получает formula metadata/description/negative evidence и строит отдельный MP ParserSnapshot со всеми
  active Normalization evidence; caller-provided описания не являются trusted input. Native metadata path не меняется.
- Ordinary mapping upsert сохраняет предыдущие полные observations и их event descriptions. Без полного custom
  migration разрешены только additive output fields: изменение/удаление уже доказанного output даёт
  `taxonomy_mapping_regression`. Строковая константа, найденная только в части RAW evidence, отклоняется как
  `taxonomy_constant_not_invariant`; optional поле лучше удалить, чем подставить значение следующей RAW.
- При неизменном mapping active XP artifact остаётся authoritative и replay-ится на новой RAW; второй artifact
  для того же `(taxonomy_release, parser_id)` не создаётся. Новый mapping получает новый release/artifact.

## Native Factory control plane

- `domain/models/factory.py` фиксирует Core v2 из десяти полей; `event_type` — массив semantic dictionary values с
  `module_refs`, `event_modules` — точные имена фактически применённых modules. Обязательный model-authored
  `origin_v1` — обычная extension без `FactoryResult.origin`. Core v1 читается через legacy-aware replay/hash gates.
  Normalized sources `origin_v1` нельзя переносить в заменяющий module: при emit origin facts фактически применённый
  `origin_v1` обязателен, а другой origin-подобный module не заменяет его. `FactoryModuleField.required=true` — default,
  исключённый из JSON для сохранения legacy identity;
  `required=false` разрешает пропустить только отсутствующее optional value, а required source сохраняет
  `factory_module_incomplete`. `upsert_mapping` для scoped parser заменяет все его предыдущие normalization-release
  mappings в новом active candidate, но сохраняет mappings других parser IDs; historical archives используют exact releases.
- `RuntimeNativeTaxonomy` отделён от MP `RuntimeMpTaxonomy`. Migration 0007 хранит exact Factory releases/drafts;
  empty DB не имеет synthetic snapshot. Genesis и последующие drafts публикуются только после exact evidence/
  regression gates; active metadata и draft rows блокируются в одной транзакции.
- Migration 0008 добавляет per-record archive/Core state. `POST /v1/factory/persist` сохраняет versioned
  canonical JSON+gzip envelope с read-back, затем десять Core-полей в ClickHouse и `core_ready`; `/v1/map`
  остаётся чистым. Identity-first `ORDER BY (tenant_id, record_id)` выбран измеренным benchmark; retries,
  post-insert crash и cross-tenant reads проходят exact reconciliation без дублей.
- Migration 0009 и `POST /v1/factory/modules/search` добавляют exact-release typed module projections.
  `materialize=never` только читает готовый source set; `auto` повторно исполняет archived input через тот же
  `apply_factory`, сверяет полный archived expected result, атомарно пишет Parquet и публикует readiness только
  после hash/schema/row-count/logical read-back. Corrupt archive/replay mismatch не дают `empty`; valid Parquet с
  другими logical rows не перезаписывается. ClickHouse читает только catalog-selected file с tenant/range predicates;
  naive driver timestamps трактуются явно как UTC. Late arrivals создают новый `source_set_hash`.
- Migration 0010 добавляет `iceberg_table + snapshot_id` к semantic readiness. Root Compose использует
  `TAXONOMY_FACTORY_PROJECTION_BACKEND=iceberg`: PyIceberg публикует каждый exact source set одним atomic
  delete+append snapshot, retry ищет commit по snapshot property, а ClickHouse 26.8 LTS читает только pinned
  snapshot через `DataLakeCatalog` с tenant/range predicates. Polaris 1.9.1 хранит metadata в отдельной
  `polaris_schema` общей PostgreSQL БД; SeaweedFS 4.59 хранит bytes. Static S3 credentials без STS не покидают
  backend, bootstrap catalog/grants/bucket идемпотентен и отклоняет storage-config mismatch.
- `POST /v1/factory/events/search` выполняет tenant-scoped Core search по record/time/type/severity/message и
  возвращает полное `core + applied_modules + lineage + releases`. Каждый applied module включает model-authored
  `description`, typed `fields` (meaning/aliases/consumer), `values` и `content_hash`; legacy archive без этих
  metadata читается через `factory_result_matches` без ослабления value/hash checks и обогащается exact-release replay.
  `FactoryEventService` повторно проверяет archived replay и читает каждый applied module через day-range + exact
  `record_id` в общем projection search. Partial
  coverage не отдаёт частичное событие: `materialization_required|materialization_incomplete|stale|failed` явно
  различаются. `materialize=never` не пишет, `auto` достраивает только отсутствующие projections.
- `TAXONOMY_DATABASE_URL` обязателен и принимает только `postgresql+psycopg`. Registry tests используют
  guarded shared fixture либо unique disposable PostgreSQL DB; SQLite fallback удалён.
- `TAXONOMY_MODE` default `factory`; MP включается только явным `TAXONOMY_MODE=mp`. Одна физическая БД имеет
  один active semantic registry: nonempty MP/Factory scope отклоняется с `config_mode_mismatch` до mutations.
- Factory `/v1/map` дополнительно принимает record/tenant/received/raw_reference и возвращает typed
  `FactoryExecutionResult`. MP-only artifact routes в Factory mode возвращают HTTP 409
  до side effects; `/v1/analysis*` и `/v1/requirements` — общие контракты для MP и Factory. `AuthoringNativeTaxonomy`
  обслуживает `/v1/research` через typed Factory session/tools/case-form, bounded loop, durable research/
  traces/feedback и controller-only genesis/draft publication с replay. Model-facing `FactoryModuleEdit` и
  `FactoryMappingEdit` содержат только semantics/expected values: observation inputs, evidence envelopes и content hashes
  прикрепляет контроллер. Успешный submit сразу является code-derived terminal без обязательного повторного model JSON;
  invalid terminal без submit сохраняет bounded `completion_diagnostics` с точным schema error и content preview.
  `InMemorySaver` сохраняет partial history не только после recursion stop, но и после provider/model exception;
  `recover_partial_messages` вызывается перед пробросом ошибки, поэтому context/tool failure не остаётся без evidence.
  `validate_factory` возвращает bounded `evidence_diagnostics` с expected/actual Core diff и module values в том же
  validation pass; assertion values не заменяют executable mappings, timestamp expectations записываются в UTC `Z`.
  `request_factory_semantic_input` создаёт `SemanticCapability` из exact unused capture или exact normalized-lineage
  capture и останавливает publication; optional `expected_value` запрашивает каноническую проекцию, отличную от исходного
  capture. `SemanticExample.source_value` сохраняет исходное значение для resolver/Parser golden tests, а `value` —
  canonical output для normalized replay. Одинаковый source/type/output под другим именем отклоняется как
  `requirement_conflict`; ошибочный local request до durable creation отменяется `cancel_factory_semantic_input`.
  Разные semantic components одного compound source остаются допустимыми. Без точного evidence запрос запрещён. Общий `execute_requirement` использует Factory research/replay adapters
  и закрывается только после фактического normalized-field lineage в FactoryResult. Deterministic discovery доказывает `factory_module_incomplete` по exact
  historical evidence той же RAW; `factory_record` — опциональная часть общего requirement, обязательная для Factory.
- Factory research сохраняет каждое meaningful distinct normalized value в Core или предметном module с lineage.
  Отсутствие готового target/module и сохранность во входном normalized evidence не являются причиной потери: модель
  создаёт/развивает module и `module_refs`. `unused_normalized_reasons` допустим только для exact duplicate:
  другое emitted normalized-поле обязано иметь то же значение и тип. Distinct value нельзя скрыть prose reason,
  transport-only label или parser identity; deterministic validation отклоняет его до publication. Coverage учитывает
  sources только фактически применённых Core/module projections: referenced, но non-applicable module не закрывает значение.
  Структурный gate
  проверяет exact duplicate; semantic live acceptance дополнительно сравнивает фактические output values/lineage
  со всеми distinct inputs и не принимает origin-only публикацию с потерянными event facts. Constant разрешён только
  для parser-invariant факта:
  varying severity/version/account/address/timestamp/path из одного observation нельзя зашивать в family mapping.
  Второй compatible event с изменёнными severity/device version обязан пройти без LLM и stale constants.
- `ObservedNormalizedField.allowed_values` переносит closed domain из Normalization в typed observation (отсутствующий null
  исключается из JSON/hash для legacy identity). Каждый normalized `value_map` обязан точно покрывать transformed domain;
  отсутствие domain даёт `factory_value_map_domain_required`, расхождение — `factory_value_map_domain_mismatch`.
  Для числового Core `event_severity` итоговая severity не убывает с ростом числа (`factory_severity_map_nonmonotonic`);
  reverse-priority источник канонизируется Normalization. Replay текущего ключа не заменяет полную проверку map.
  Direct Core severity mapping допустим только когда весь declared normalized domain уже входит в Factory enum; иначе
  `value_map` обязан покрывать и те значения, которых не было в первом observation. Проверка действует на live research/runtime
  record; stored evidence остаётся incremental и не требует атомарной миграции всех parser IDs одним scoped upsert.
- Normalization `unused_capture_reasons` — untrusted rationale, не разрешение потерять значение. Factory researcher обязан
  проверить каждый unused capture по parser contract/event consumers; meaningful значение запрашивается через typed
  semantic input, а не отбрасывается как constant/metadata или «Taxonomy назначит позже».
- `FactoryApplicability.all_of/none_of` читает только normalized fields. Parser/family scope задаётся только
  через `parser_ids/families`; metadata conditions отклоняются `factory_condition_metadata_forbidden` до preview.
- Новые modules должны быть максимально общими: vendor/parser/message-ID живут в aliases/values, а не в schema names
  без необходимости. `FactoryModuleReuseReview` обязателен для каждого нового non-origin module и содержит реальные
  existing modules в `considered`; draft publication проверяет `factory_module_reuse_required`. Account subject
  использует общие `subject_kind/subject_name`, а не vendor/action-specific `operator_*` схемы.
- `get_factory_candidate` по умолчанию возвращает `detail=compact` без stored positive/negative evidence, но со всеми
  semantic rules и module definitions. `detail=full` оставляет mapping evidence только текущего scoped parser и никогда
  не возвращает module observations; чужой parser scope недоступен. Это предотвращает превышение model context в history.

## Deterministic HTTP runtime и Docker

- `Dockerfile` собирает `taxonomy-api` с `--extra api`; root `compose.yaml` публикует порт 8802 на
  loopback. MP `compose.mp.yaml` добавляет один shared SDK sidecar для всех агентов без изменения
  агентского image; canonical formula/graph bytes сохраняет только Taxonomy. `TAXONOMY_API_HOST/PORT/BEARER_TOKEN`, `TAXONOMY_REFERENCE`, `TAXONOMY_TARGET_MODE=native|mp`
  и `TAXONOMY_TRACE_DIR` (default `tmp/taxonomy-api`; Docker `/var/lib/taxonomy-agent/traces`) типизированы
  в `config.Settings`. Factory при пустом target выбирает Native и очищает irrelevant MP reference;
  MP требует явные target и `TAXONOMY_REFERENCE`.
  Явный `native` в MP — только standalone mapping-only diagnostic; полный runtime и Gateway требуют
  `target_mode=mp` и downloadable XP.
- `POST /v1/map` принимает полный NormalizationResult и обе upstream release identities. Публичный
  `RuntimeMpTaxonomy.map_normalized` сверяет их с активными реестрами, заново присоединяет trusted
  parser/field metadata и вызывает `apply_mapping`; повторной нормализации и LLM-вызова нет.
- Отдельный `POST /v1/research` принимает typed NormalizationResult + releases, запускает durable case и
  live agent с `allow_save=True + allow_publish=True`, затем выполняет `map_normalized` replay. Gateway
  вызывает его только при `taxonomy_mapping_not_found` или `taxonomy_mp_artifact_not_found`;
  blocked/replay failure не считаются событием.
  Перед research при stale `MappingDefinition.normalization_release` вызывается
  `RuntimeMpTaxonomy.refresh_normalization_release`: fresh observations + exact-event replay всех stale
  evidence и только затем rebase через обычный publish. При изменении смысла —
  `taxonomy_maintenance_failed`, numeric pin молча не меняется и case не создаётся.
- HTTP API создаёт свежий runtime service на запрос, чтобы видеть releases, опубликованные после старта.
  Явный `RuntimeMpTaxonomy.map_raw(parser_id, raw, context)` остаётся convenience-входом;
  compatibility-alias `map` удалён.
- `X-Runtime-Run-Id` коррелирует внешний Gateway run с trace/case/research/analysis IDs. MP и Factory
  создают отдельный внутренний `run_id`; внешний ID не подменяет его. Migration 0003
  добавляет durable `taxonomy_traces` и analysis tables; reads идут из owning DB, без host paths. `durable_trajectory`
  записывает `running` row после каждого event/model/tool call; финальный `save_from_file` лишь обновляет status/IDs.
  `TAXONOMY_TRACE_RETENTION` (default 5) ограничивает artifacts per status.
- `POST /v1/analysis/run` — детерминированный tool-less анализ traces/open feedback с typed findings и
  baseline только после `succeeded`; auto-apply запрещён. Analysis run сам содержит runtime_run_id. MP и Factory
  используют owning feedback и фактический active release; пустой Factory имеет `base_release=0` без synthetic release.
- Migration 0006 добавляет `taxonomy_semantic_requirements`: root requirement, upstream Normalization ID,
  exact revisions и waiting_normalization. Для одного события допустим `capabilities[]` bundle с общим
  upstream и closing только после replay всех полей. Перед bundled mapping research Taxonomy через HTTP вызывает
  Normalization `POST /v1/maintenance/refresh-parser-pins`, затем подтверждает старые mappings через
  `refresh_normalization_release`. Taxonomy RequirementClient возобновляет уже succeeded upstream по read-back
  без повторного stale-revision execute и закрывается только final mapping replay.
- `POST /v1/requirements/discover` read-only: при pure `missing_required_field` ищет configured normalized source
  и возвращает bundle только из exact historical evidence с той же RAW, типом и значением. Missing rule, mixed errors,
  другой RAW или конфликт evidence дают `taxonomy_semantic_input_not_proven` без создания requirement.
- Migration 0005 добавляет `taxonomy_mp_xp_artifacts`: exact formula/graph bytes, official validation и
  case/research/runtime/release lineage. Новый mapping и XP сохраняются в одной publication transaction;
  `/v1/mp-artifacts` и `/v1/mp-artifacts/{id}/{formula.xp|formulas_graph.json|validation.json|package.zip}`
  выполняют read-back/download. Без XP в MP target нет successful event. `external_acceptance=not_run`.
  MP-only `/v1/mp-artifacts/latest-formulas` отдаёт без list cap max-taxonomy-release формулу на
  `(parser_id, taxonomy reference)` для независимого Logicore Export; endpoint read-only и не импортирует converter.
- Подробный сквозной контракт и команды — `docs/refactoring/RUNTIME.md`.

## CLI

- `taxonomy-agent --mode native|mp` выбирает `RuntimeNativeTaxonomy` или
  `RuntimeMpTaxonomy` (default Native). `status`, `map`, `research` и `draft-publish`
  работают в обоих режимах; MP-only `search`/`draft-save` не имитируются в Native.
- Native `map` вызывает `AuthoringNativeTaxonomy` только после обязательной
  record/tenant/received/raw-reference metadata; MP `map` использует
  `AuthoringMpTaxonomy` и сохраняет controller `target_mode` отдельно от runtime mode.

## Проверки

```powershell
uv sync
just test          # ruff + import-linter + docs + errors + pyright + pytest
just test-fast     # только pytest; БД не нужна
```

Изменения других пакетов и общего `agent_core` не входят в работу этого контура.

## Известные ограничения

- Taxonomy не подключена к `src/web`; typed observation, собственный feedback и durable semantic
  RequirementClient к Normalization — текущие границы среза. Прямого Exchange с Parser у неё нет.
- Nonempty unused reason — структурная, а не смысловая гарантия. После правок prompt
  нужен live-smoke с проверкой фактических значений event; одного replay недостаточно.
- Подтверждённый corpus — 11 Cisco parser IDs / 1752 rows, а не все vendors и releases.
  Durable Taxonomy Dream/ingestion workers реализованы (`DREAM.md`); Dream не делает semantic merge и не закрывает
  feedback автоматически. Factory stale-normalization apply остаётся failed до появления typed exact-evidence rebase.
  Factory research и durable requirement resume используют общий Semantic Exchange в MP и Factory.
  Model task содержит только requirement ID, capability names и exact releases; durable `history/checkpoint/readback_evidence`
  и вторая копия normalized lineage не сериализуются в prompt. Фактические values читаются через observation tools,
  поэтому upstream readback не может превысить provider context до первого вызова.

Фактические результаты аудита и границы доказательства — в `AUDIT.md`.
