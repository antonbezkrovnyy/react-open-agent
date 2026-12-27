# Сквозные структуры данных

Этот документ — **карта фактических Pydantic-контрактов**, а не ещё одна независимая схема.
Источник истины — указанные ниже доменные модели. Если документ и код расходятся, это баг документа
или кода; их нужно исправить вместе.

Здесь перечислены структуры основного Native runtime и Semantic Exchange. Внутренние модели поиска,
Dream, MP XP и отдельные ORM-таблицы сюда не свалены: у них другие границы.

## 1. Главное правило

**Одинаковая семантическая структура объявляется один раз и переиспользуется.**

```text
одна Pydantic domain model
    ├── typed domain/runtime code
    ├── HTTP DTO, если входная форма совпадает
    ├── model-facing JSON Schema, если модель видит ту же форму
    └── JSON payload в storage
```

Отдельный класс оправдан только тогда, когда отличается хотя бы одно из следующего:

- **набор данных:** например, create input не содержит server-owned `status/history/release`;
- **инварианты:** edit разрешает незаполненный scope, а stored definition обязан содержать exact scope;
- **доверие:** LLM передаёт только намерение, а RAW/evidence/release прикрепляет контроллер;
- **техническая роль:** SQLAlchemy Record описывает таблицу и индексы, а не повторяет domain schema.

Не оправдано заводить второй класс только потому, что та же структура понадобилась в другом слое.

## 2. Сквозной поток данных

```text
RAW
  │
  ▼
Parser captures + parser_release
  │
  ▼
NormalizationResult
  ├── normalized: dict[name, value]
  ├── lineage: list[Provenance]
  ├── captures / unused_captures
  └── NormalizationContext
  │
  ▼  build_observation добавляет trusted FieldDefinition metadata
TaxonomyObservation
  ├── normalized: list[ObservedNormalizedField]
  │       └── name + type + description + value + allowed_values + lineage
  ├── ParserMetadata
  └── raw_evidence (только untrusted evidence, не mapping source)
  │
  ▼  FactoryRecordMetadata + TaxonomyObservation
FactoryInput
  │
  ▼
FactoryResult
  ├── FactoryCore
  ├── applied_modules
  ├── lineage
  └── releases
```

Semantic Exchange — побочный контур исследования, а не второй runtime data plane:

```text
Taxonomy tool intent
  → SemanticCapability[]
  → Taxonomy SemanticRequirement
  → Normalization TransformationRequirement
  → candidate replay + active read-back
  → новый NormalizationResult
  → повторный Taxonomy/Factory replay
```

В model task передаются только requirement ID, capability names и exact releases. Durable `history/checkpoint/readback_evidence`
и вторая копия normalized lineage в prompt не включаются: они остаются в owning DB, а фактические values доступны через
observation tools. Это сохраняет semantic context без превышения provider window на resumed requirements.

## 3. Канонические runtime-модели

### 3.1 `NormalizationContext`

Файл: `src/normalization_agent/src/normalization_agent/domain/models/registry.py`.

| Поле | Тип | Смысл |
|---|---|---|
| `reference_time` | `datetime \| None` | Опорное время с обязательным offset |
| `timezone` | `str \| None` | IANA timezone источника |
| `timestamp_rollover` | `past \| future \| nearest` | Политика разрешения отсутствующего года |
| `metadata` | `dict[str, object]` | Дополнительный контекст наблюдения |

Переиспользуется в `NormalizationResult`, `TaxonomyObservation` и `SemanticExample`. Отдельного
`TaxonomyContext` или `SemanticContext` нет и не нужно.

### 3.2 `FieldDefinition`

Там же. Это **schema normalized-поля**, а не значение конкретного события.

| Поле | Тип | Смысл |
|---|---|---|
| `name` | `str` | Canonical normalized name |
| `description`, `description_en` | `str` | Семантика поля |
| `type` | `FieldType` | `string/integer/number/boolean/ip/timestamp/json` |
| `examples` | `list[object]` | Примеры значений, не closed domain |
| `aliases` | `list[str]` | Синонимы для reuse search |
| `allowed_values` | `list[object] \| None` | **Полный closed canonical domain; `None` означает open domain** |
| `id` | `str` | Content identity через `identified()` |

Важно: наблюдаемое `value=6`, список примеров и `allowed_values=[0, …, 10]` — три разных понятия.
`allowed_values` нельзя передавать через prose или выводить из одного наблюдения.

### 3.3 `NormalizationResult`

Там же. Это результат детерминированного runtime, а не model-authored DTO.

| Поле | Тип | Смысл |
|---|---|---|
| `ok` | `bool` | Отсутствие errors и выполнение profile contract |
| `parser_id` | `str` | Parser scope |
| `raw` | `str` | Исходное наблюдение |
| `context` | `NormalizationContext` | Контекст replay |
| `captures` | `dict[str, object]` | Проверенные parser captures |
| `normalized` | `dict[str, object]` | Canonical event data |
| `lineage` | `list[Provenance]` | Происхождение каждого normalized value |
| `unused_captures` | `dict[str, object]` | Captures без потребителя в правилах |
| `errors` | `list[str]` | Catalogued failures |
| `parser_trace` | `list[dict]` | Parser execution trace |

`Provenance` хранит `field/value/source_kind/source_values/rule/transform/lookup/evidence/context`,
parser identity, input/output types, coercion и component identity. `source_values` — это exact capture
inputs; `value` — фактический normalized output. Их нельзя подменять друг другом.

### 3.4 `TaxonomyObservation` и `ObservedNormalizedField`

Файл: `src/taxonomy_agent/src/taxonomy_agent/domain/models/mapping.py`.

`TaxonomyObservation` — единственный mapping input. Он не дублирует `NormalizationResult` произвольно:
`build_observation` соединяет его значения с trusted `FieldDefinition` и release metadata.

| Поле | Тип | Смысл |
|---|---|---|
| `event_description` | `str` | Описание parser event family |
| `parser` | `ParserMetadata` | `parser_id/family/parser_release/normalization_release` |
| `normalized` | `list[ObservedNormalizedField]` | Значения + trusted schema + lineage |
| `unused_captures` | `list[UnusedCapture]` | Непотреблённые captures для semantic review |
| `context` | `NormalizationContext` | Тот же canonical context |
| `raw_evidence` | `str` | Только untrusted evidence; mapping source использовать запрещено |

Каждый `ObservedNormalizedField` содержит ровно:

```text
name, type, description, value, allowed_values, lineage
```

`allowed_values` копируется из `FieldDefinition`; Taxonomy не угадывает его из текущего значения.

### 3.5 `FactoryInput`, `FactoryCore`, `FactoryResult`

Файл: `src/taxonomy_agent/src/taxonomy_agent/domain/models/factory.py`.

`FactoryInput = FactoryRecordMetadata + TaxonomyObservation`.

`FactoryRecordMetadata` содержит `record_id/tenant_id/received_timestamp/raw_reference`.

`FactoryCore` — стабильные десять полей:

```text
record_id, tenant_id, schema_version, received_timestamp, raw_reference,
event_timestamp, event_type, event_modules, event_severity, message
```

`FactoryResult` содержит только:

| Поле | Тип | Смысл |
|---|---|---|
| `core` | `FactoryCore` | Stable Core |
| `applied_modules` | `list[FactoryAppliedModule]` | Полностью применённые предметные modules |
| `lineage` | `list[FactoryLineage]` | Provenance Core и module values |
| `releases` | `FactoryReleaseIdentities` | Exact parser/normalization/factory/dictionary identities |

`FactoryExecutionResult` — отдельный diagnostics envelope: `ok/result/errors`. Он не дублирует событие,
а отделяет успешное содержимое от транспортного результата исполнения.

`FactoryArchiveEnvelope = schema_version + input + normalization + expected + content_hash`. Projection identity
состоит из `factory_release`, `module.content_hash`, `source_set_hash`, `iceberg_table` и `snapshot_id`. `materialize=never`
не пишет; `materialize=auto` повторяет archived input через `apply_factory`, затем проверяет bytes/hash/schema/row count/logical
content и публикует readiness только после полного read-back.

`FactoryModuleField.required=true` — default и не сериализуется, поэтому добавление этого признака не меняет legacy
content identity. `required=false` разрешает пропустить только отсутствующее optional output value; отсутствие required
source по-прежнему даёт `factory_module_incomplete`. В Core v2 normalized sources, принадлежащие `origin_v1`, нельзя
переносить в заменяющий module: при emit origin facts фактически применённый `origin_v1` обязателен, а модуль с другим
origin-подобным именем его не заменяет. Empty technical observation и события без origin facts сохраняют прежнее поведение.
`FactoryWorkbench.upsert_mapping` заменяет все предыдущие normalization-release mappings scoped parser в новом active
candidate и сохраняет mappings остальных parser IDs. Иначе новая валидная mapping оставалась бы рядом со stale evidence
и не могла пройти publication; exact historical archives от этого не зависят.

`get_factory_candidate(detail=compact)` не возвращает stored positive/negative evidence, сохраняя semantic rules и module
definitions. `detail=full` оставляет mapping evidence только текущего scoped parser и никогда не возвращает module
observations. Повторные full registry responses в model history способны превысить provider context даже при коротком task.

Normalized coverage вычисляется только по фактически применённым Core/module projections. `module_refs` сам по себе не
доказывает потребление значения: non-applicable module не скрывает uncovered source от `factory_unused_normalized_reasons_required`.
Direct Core severity mapping допустим только при полном вхождении declared normalized domain в Factory enum; иначе нужен
полный `value_map`, включая значения, отсутствующие в первом observation. Проверка выполняется на live research/runtime
record, а stored evidence продолжает incremental migration без перезаписи всех parser IDs одним scoped edit.

## 4. Semantic Exchange: одна вложенная модель уже переиспользуется

Файл канонических моделей:
`src/normalization_agent/src/normalization_agent/domain/models/transformations.py`.

### 4.1 `TransformationContract`

```text
type: str
nullable: bool = false
minimum: float | None = None
maximum: float | None = None
grammar: str = ""
source_capture: str | None = None
keep_raw: bool = false
allowed_values: list[object] | None = None  # omitted from JSON when None
```

Это ограничения ожидаемого normalized value. `source_capture` связывает output с exact capture lineage.
`nullable` отличает отсутствие/`None` от обязательного значения, а `minimum/maximum` проверяются численно во всех
candidate/active proofs. `allowed_values=None` оставляет domain открытым и не меняет legacy JSON identity. Переданный
список является явным **domain declaration** для `FieldDefinition.allowed_values`; порядок значений при proof не важен,
типы и полный состав важны. Список передаётся именно здесь, а не через `SemanticExample.value`.

Parser escalation использует отдельный существующий `ExtractionContract`: field и type выводятся из exact
`source_capture/source_value`, normalized `allowed_values` туда не копируется, а decomposition invariants валидируются до
HTTP. Невалидный или несовместимый request останавливается локально, а не превращается в HTTP 422 или невозможный golden.

`ExtractionContract` в Parser имеет похожие поля, но это **не тот же контракт**: у Parser decomposition
есть дополнительные инварианты `grammar + keep_raw`. Объединять их только из-за совпадения имён полей
нельзя.

### 4.2 `SemanticExample`

```text
raw: str
value: object
source_value: object | None = None   # omitted from JSON when None
context: NormalizationContext | None = None
```

- `source_value` — exact исходное значение capture;
- `value` — expected normalized output, который должен доказать `prove_capability`;
- при identity transformation они совпадают;
- при canonical projection они различаются;
- `context` обязан сохранять исходные replay conditions, когда они есть. MP requirement research использует context
  первого `SemanticExample`, а не пустой replacement; HTTP duplicate context допустим только как exact assertion
  `NormalizationResult.context`.

### 4.3 `SemanticCapability`

```text
semantic_capability: str
expected_contract: TransformationContract
evidence: list[SemanticExample]      # минимум один
```

Эта одна модель используется в:

- Taxonomy `FactorySession` при создании request;
- Taxonomy `SemanticRequirement`;
- Taxonomy HTTP `/v1/requirements` DTO;
- Normalization HTTP `/v1/requirements` DTO;
- Normalization `TransformationRequirement`;
- deterministic `prove_capability` и read-back.

То есть для этой вложенной структуры схема **уже общая**. Разные копии `SemanticExample` или
`SemanticCapability` в пакетах отсутствуют.

### 4.4 Tool intent не равен trusted evidence envelope

`request_factory_semantic_input` принимает только:

```text
semantic_capability: str
expected_type: FieldType
capture_name: str
expected_value: object | None = None
allowed_values: list[object] | None = None
```

После этого `FactorySession` сам находит exact capture, RAW и context и создаёт канонический
`SemanticCapability`. `expected_value` запрашивает canonical projection; `allowed_values` объявляет closed domain.
Если `expected_value` пуст при lineage request, session использует фактическое normalized value соответствующего
`expected_type`, а `source_value` отдельно сохраняет исходный capture. Поэтому integer `6` и string `"6"` не
перепутываются. Несколько разных normalized outputs одного capture без явного `expected_value` отклоняются как
ambiguous, а не выбираются произвольно.

Передавать весь `SemanticCapability` напрямую от LLM нельзя: это позволило бы
модели подделать trusted RAW/source/context evidence. Здесь общая модель используется для semantic
payload, а tool input намеренно уже.

## 5. Create, Durable, Edit и ORM — почему это разные классы

| Роль | Примеры | Что содержит | Почему не один универсальный класс |
|---|---|---|---|
| **Create input** | `SemanticRequirementCreate`, `TransformationRequirementCreate` | Только client-writable scope, capabilities и base releases | Не принимает forged `status/history/revision/readback` |
| **Durable requirement** | `SemanticRequirement`, `TransformationRequirement` | Immutable request + ID + state + history + releases + checkpoints + read-back | Это lifecycle aggregate, а не просто capability payload |
| **Model edit** | `NormalizationProfileEdit`, `FactoryMappingEdit`, `FactoryModuleEdit` | Только model-writable semantics и optional assertions | Controller прикрепляет trusted scope/evidence/identity |
| **Stored definition** | `NormalizationDefinition`, `FactoryMappingDefinition`, `FactoryModuleDefinition` | Полный bound contract и обязательную evidence | Stored release не может иметь незаполненный edit scope |
| **ORM Record** | `TaxonomySemanticRequirementRecord`, `TransformationRequirementRecord` | Table columns, indexes и JSON `payload` | Persistence technology, не вторая semantic schema |
| **Execution result** | `NormalizationResult`, `FactoryExecutionResult` | Фактический output и diagnostics | Не authoring edit и не stored registry definition |

ORM `payload` сериализует domain model; переносить Pydantic-валидацию в SQLAlchemy Record или использовать
ORM-модель как tool schema не нужно.

## 6. Где сейчас действительно есть лишнее дублирование

1. `SemanticRequirement` и `TransformationRequirement` повторяют mirrored single-capability fields
   (`semantic_capability/expected_contract/evidence`) и почти одинаковый bundle validator. Это сделано для
   backward-compatible reads, но clean-break рефакторинг должен либо сократить эту повторяемость, либо явно
   оставить её как отдельную compatibility цену. Не добавлять третью копию.
2. Оба HTTP `*Create` повторяют capability-input subset. Общие вложенные модели они уже переиспользуют;
   упрощать можно только client-writable envelope, не открывая server-owned durable fields.
3. Похожие имена `*Edit` и `*Definition` не являются автоматически дублированием: у них разные обязательные
   поля и доверие. Сливать их нужно только после сравнения инвариантов, а не по числу полей.

Это локальные кандидаты на маленькие code slices. Они не оправдывают универсальный `UniversalRequest`
для Parser, Normalization, Taxonomy, API, LLM и БД сразу.

## 7. Typed различие value projection и domain declaration

`SemanticCapability` различает два требования без чтения prose или суффиксов имени:

1. **Value projection:** `SemanticExample.value` содержит expected normalized output; при необходимости он отличается
   от `source_value`;
2. **Domain declaration:** `TransformationContract.allowed_values` содержит полный closed domain, который обязан
   совпасть с `FieldDefinition.allowed_values` выбранного normalized-поля.

`semantic_capability` остаётся machine identifier, но его суффикс `.domain` больше не является носителем контракта.
Список домена запрещено передавать через `expected_value`: там остаётся output конкретного observation.
`prove_capability` проверяет `value + type + exact source_capture + context`, а при declared domain дополнительно
требует точное type-strict совпадение полного domain. Open/incomplete/wrong domain не даёт candidate или active
read-back и поэтому не проходит publication/replay gates. Тот же `SemanticCapability[]` передаётся в
`NormalizationSession`: неполный bundle отклоняется при `validate_draft` и `submit` до `mark_submitted`, поэтому модель
может исправить его в том же bounded research, а finalizer независимо повторяет proof после loop. `run_suggest` возвращает
в `result["work"]` полный `session.candidate()` со всеми существующими profiles, а не parser-scoped edit buffer
`session.work`: candidate hash обязан совпасть с сохранённым draft, исследование одного parser не удаляет profiles остальных.

Parser, Normalization и Taxonomy replay сверяют фактические active releases с researched identities. Golden и event
comparisons рекурсивно type-strict (`True != 1`, включая nested JSON); `factory_record` входит и в requirement identity,
и в durable immutable fields. Pending semantic work остаётся `running`, genuine failure завершается `failed`, а bundle-only
Gateway requirement вычисляет RAW hash из `capabilities[].evidence`.

Regressions закрепляют одну форму на всех границах:

- OpenAI-facing tool schema содержит optional `allowed_values` array;
- FactorySession создаёт canonical `SemanticCapability` с normalized `value=6` и исходным `source_value="6"`;
- отсутствующий domain исключается из JSON, а declared domain меняет requirement identity;
- exact domain проходит proof, а missing/partial/open domain отклоняется;
- повторный domain request остаётся валидным follow-up round после P1.8.

Это не добавляет новых статусов или отдельных DTO для одной и той же вложенной структуры.

## 8. Правило изменения контрактов

Перед добавлением или копированием модели обязательно ответить:

1. Какой canonical model владеет этими данными?
2. Где она переиспользуется: tool, HTTP, runtime, storage?
3. Какие поля и инварианты действительно отличаются у новой роли?
4. Какие поля заполнит контроллер, а какие разрешено передать LLM/client?
5. Какой regression доказывает одну и ту же форму на всех границах?

Если отличается только потребитель — нового класса нет. Если отличается trust/lifecycle — отдельная роль
документируется в таблице выше. Любой новый cross-agent contract добавляется в эту карту в том же коммите.

## 9. Осознанные швы Native/MP (D-P4, карта с обоснованиями)

Сканер `checks/check-mode-boundaries.py` держит границы; записи ниже — легитимные
исключения, каждое с обоснованием. Снятие записи = физическое устранение шва.

| Шов | Где | Обоснование | Путь устранения |
|---|---|---|---|
| MP-доменные типы как контрактные данные | normalization `engine/parser_contract.py`, `services/runtime_base.py`, `workbench.py`, `publication.py`; parser `agent/loop.py`, `agent/prompts/__init__.py`; taxonomy `entrypoints/api.py` | Typed-формы обоих режимов описывают один контракт (parser snapshot/response); это данные, а не режимное ветвление | Выделить mode-neutral контрактные типы, если шов начнёт расширяться |
| Режимная ветка в storage | parser `storage/ingestion.py` (`target_mode == "native"` legacy-идентичность) | Миграция 0009: dedup-идентичность legacy-строк; behavior-critical | S13 destructive cleanup |
| Scope-guard в storage | taxonomy `storage/scope.py` (`require_registry_mode`) | Физический preflight «одна БД — один active registry» (`config_mode_mismatch`), не исполнение | Не устраняется — инвариант хранения |
| MP-only модуль в engine | taxonomy `engine/mp/siem.py` | MP syntax contour (WP1) живёт под `engine/mp/` — физическая mp-локация | Не устраняется |
| Общие механизмы agent_core | `llm`, `embedding`, `trajectory`, `requirements`, `exchange`, `limits`, `checkpoint`, `compaction`, `prompting`, `dream_trigger`, `settings` | Ядро не знает о режимах (grep: 0 упоминаний mp); оба режима потребляют одни механики | Не устраняется — по определению ядра |
| Ленивые MP-сервисные импорты в composition roots | `agent/cli.py`, `entrypoints/{api,ingest}.py` и т.п. (allowlist сканера) | Композиционный корень обязан собирать оба режима; выбор — явный `runtime_class_for_mode`/ветка по mode-конфигу | Остаются, пока есть оба режима в одном пакете |

Проверки швов: сканер (fast-гейт) + `tests/test_native_sdk_independence.py`
(subprocess с заблокированным SDK) + шаги гейтов `check-native.ps1`/`check-mp.ps1`.
