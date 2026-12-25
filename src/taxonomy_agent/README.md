# taxonomy-agent

Детерминированный третий контур: результат `normalization-agent` преобразуется в
Native typed Factory event или плоское MP SIEM event с полной mapping lineage. Пакет включает полный
ordinary/semantic/hybrid search, собственную SQLAlchemy/Alembic схему и раздельные
`RuntimeNativeTaxonomy`/`RuntimeMpTaxonomy`. Bounded research выполняют
`AuthoringNativeTaxonomy`/`AuthoringMpTaxonomy`; оба используют case/research/feedback и полные трассы.
Durable Dream и typed ingestion outbox описаны в `DREAM.md`.

## Публичный runtime

```python
from taxonomy_agent import RuntimeMpTaxonomy
from taxonomy_agent.services.reference import load_taxonomy

service = RuntimeMpTaxonomy(taxonomy="mp_siem_28.0")  # explicit reference; RuntimeNormalization по умолчанию
active = service.load_active()
status = service.status()

found = service.search_ordinary("src.port", kind="field")
semantic = service.search_semantic("peer endpoint", kind="field")
hybrid = service.search_hybrid("Firewall Rules Usage", kind="category")

candidate = active.model_copy(update={"version": 0, "mappings": [definition], "content_hash": ""}).identified()
saved = service.save_draft(candidate, normalization_release=normalization_release)
published = service.publish_draft(saved["draft_id"])
assert published["ok"], published

result = service.map_raw(parser_id, raw, context)
assert result.ok, result.errors

# Уже выполненная Normalization: повторный parser/normalization проход не нужен.
result = service.map_normalized(
    normalization_result,
    parser_release=parser_release,
    normalization_release=normalization_release,
)
assert result.ok, result.errors
```

Отдельный Docker runtime запускается корневым `compose.yaml`: `taxonomy-api` слушает порт 8802 и принимает
`POST /v1/map` с полным `NormalizationResult` и обеими release identities. Сквозной пользовательский вход —
Gateway `POST /v1/process`; см. `docs/refactoring/RUNTIME.md`. `/v1/map` не вызывает LLM и ничего не публикует.
Отдельный `/v1/research` исследует отсутствующий mapping через живой агентский loop, gated save/publish
и обязательный replay; Gateway вызывает его в `authoring="auto"` только при `taxonomy_mapping_not_found`
или `taxonomy_mp_artifact_not_found`.

`load_active()` возвращает version 0 из полного bundled seed до первой публикации.
Доступны `load_release`, `get_draft`, `drafts`, `releases`, taxonomy getters и
`search_taxonomy(query, kind="", mode="exact|semantic|hybrid", detail="summary|full")`
(по умолчанию summary; full сохраняет text/content_hash/metadata). Database URL —
`TAXONOMY_DATABASE_URL` (обязательный `postgresql+psycopg` DSN; других fallback drivers нет). Схема создаётся только
собственными Alembic migrations с версией `taxonomy_alembic_version`:

```powershell
uv run alembic -c alembic.ini upgrade head
```

Migration `0001` создаёт `taxonomy_metadata`, `taxonomy_releases`, `taxonomy_drafts`,
`taxonomy_semantic_embeddings`. Migration `0002` добавляет фактически используемые
`taxonomy_cases`, `taxonomy_research` и `taxonomy_feedback`. Migrations `0003`–`0004` добавляют
traces/analysis, `0005` — durable MP XP artifacts, `0006`–`0010` — semantic requirements и Factory
registry/persistence/projections, `0011` — durable Dream runs/artifacts и typed ingestion outbox.

## Durable MP SIEM XP artifacts

HTTP process с `TAXONOMY_TARGET_MODE=mp` требует полную `mp_formula` перед submit. После agent loop
controller сам выполняет official `rcc + normalizer-cli` на точной formula и positive/negative evidence.
Изменённый mapping release и exact `formula.xp + formulas_graph.json + validation report` сохраняются
атомарно в `taxonomy_mp_xp_artifacts`; metadata включает case/research/runtime и все release identities.

```text
GET /v1/mp-artifacts?runtime_run_id=...
GET /v1/mp-artifacts/latest-formulas
GET /v1/mp-artifacts/{artifact_id}
GET /v1/mp-artifacts/{artifact_id}/formula.xp
GET /v1/mp-artifacts/{artifact_id}/formulas_graph.json
GET /v1/mp-artifacts/{artifact_id}/validation.json
GET /v1/mp-artifacts/{artifact_id}/package.zip
```

`latest-formulas` — read-only MP-only источник для независимого `logicore_export`: без list cap возвращает
одну запись с max `taxonomy_release` на каждый `(parser_id, taxonomy reference)`, включая exact UTF-8 formula и SHA-256.
В Factory mode он отклоняется существующим `config_mode_mismatch` guard.

ZIP содержит `formula.xp`, `formulas_graph.json`, `validation.json` и `manifest.json`; повторное чтение
даёт byte-identical содержимое. Без formula, successful official gates или durable read-back MP target
возвращает ошибку вместо successful event. `external_acceptance=not_run`: скачивание не является
доказательством последующего import в MP SIEM. `TAXONOMY_MODE=mp` требует явного
`TAXONOMY_TARGET_MODE`: `mp` — полный XP runtime; `native` — только явно выбранный
standalone mapping-only diagnostic, который Gateway MP readiness отклоняет.

## LLM mapping research и cases

```powershell
uv run taxonomy-agent init
uv run taxonomy-agent status                    # Native — default
uv run taxonomy-agent --mode mp status
uv run taxonomy-agent --mode mp --taxonomy mp_siem_28.0 search "source endpoint" --mode hybrid
uv run taxonomy-agent --mode mp --taxonomy mp_siem_28.0 map --parser-id cisco.106100.first_hit.asa_host --raw $raw --save
uv run taxonomy-agent map --parser-id $parser --raw $raw --save --record-id $id --tenant-id $tenant --received-timestamp 2026-12-23T00:00:00Z --raw-reference $archive_ref
uv run taxonomy-agent draft-publish DRAFT_ID    # отдельное решение контроллера, оба режима
uv run taxonomy-agent research                  # журнал per-run research, оба режима
uv run taxonomy-agent research 1                # полный результат одного прогона
```

Global `--mode native|mp` выбирает runtime (default `native`); `--taxonomy` обязателен для каждого
MP запуска и не имеет implicit default. `TAXONOMY_REFERENCE` играет ту же роль для HTTP/Dream/Outbox. `status`, `map`, `research` и `draft-publish` работают в обоих режимах;
`search` и MP TaxonomySnapshot `draft-save` остаются MP-only и честно отклоняются в Native.
Native `map` сначала выполняет `RuntimeNormalization`, затем вызывает
`AuthoringNativeTaxonomy`; четыре record metadata обязательны и не генерируются CLI.
Native authoring создаёт собственный case, поэтому внешние `--case-id`/`--case-less` и
MP arguments отклоняются до исследования.

MP `map` по умолчанию создаёт explicit case; `--case-id` продолжает открытый case, а
`--case-less` запрещает case tools и не выдумывает идентификатор. `--save` сохраняет
только независимо провалидированный candidate; `--publish` требует `--save` и идёт
исключительно через `publish_draft`. В tool surface нет `save_draft`/`publish_draft`.
`--target-mode native|mp` принадлежит MP controller (default `native`): SDK reference/
validation tools и XP instructions доступны только в `mp`; formula/task arguments
в native отклоняются.

Agent sequence: `inspect_normalization` → scoped `search_mappings` → полный ordinary/semantic
reference search → один `upsert_mapping` с mappings и unused reasons → `preview_mapping` →
`validate_draft` → `set_case` / `case_status` / `submit`. Compact inspection не содержит lineage;
`detail='full'` сохраняет полный observation для аудита, а `include_raw=True` явно добавляет RAW
в compact response. Compact/full также возвращают полный parser-owned `negative_evidence` для обязательной
MP replay-проверки. Compact normalized items включают `allowed_values` из FieldDefinition;
после compaction повторяется compact inspection, а не full ради восстановления значений.
Контроллер сам создаёт ordinary evidence из полного внутреннего observation
и вычисляет его event через `apply_mapping`; model не собирает evidence вручную. Custom evidence
сохраняется без изменений. Model-facing upsert schema не содержит evidence/`expected_event`.
`search_mappings` по умолчанию использует parser текущей сессии, возвращает не более 3 compact
summaries и добавляет definitions только при `detail='full'`. Opt-in `all_parsers=True`
включает bounded sibling search с tokenized AND query, sources в summaries и deterministic
current-release/relevance ranking для единых semantic conventions между parser variants.
Вердикт `reuse/extend/new_mapping/blocked` выводится кодом,
а accepted response обязан содержать `state_hash` последней успешной валидации и
совпасть с winning submit этого research run. Blocked response требует limitations.
Case workspace содержит parser/base/release identities, state hash, outstanding slots,
working/published draft. Submission однократен под row lock; draft guard не перезаписывает
чужую работу. Сохранённый draft привязывается к уже submitted case контроллером.

Loop поддерживает recursion/model/tool/deadline limits, model/metrics factories,
`fold_calls=True` compaction, bounded checkpoints и append-only JSONL trace. Промпт
требует strict normalized lineage, девять required fields из reference, запрет automatic
fields и current-time fabrication. Compact guidelines сохраняют semantic invariants:
action/object/status, полный monotonic severity map (`emergency/alert/critical/error=high`,
`warning=medium`, `notice=low`, `informational/debug=info`), reviewed category policy,
subject/event_src и dedicated targets. Для meaningful distinct values без dedicated target
требуется fallback в `datafield1..10` (String) или `numfield1..5` (Integer). Перед submit
модель обязана проверить semantic preview; structural validation недостаточна. Engine также
отклоняет `deny/connection/failure` как `semantic_action_result_conflict`, потому что успешный
запрет имеет `status=success`. Боевой smoke (с реальными embeddings по умолчанию):

```powershell
uv run python tmp/smoke_agent.py
```

Он использует текущий Cisco first_hit fixture, завершается `submitted new_mapping`,
сохраняет draft без публикации и пишет `tmp/smoke_taxonomy_trace.jsonl` и report.
Помимо статуса smoke проверяет фактический event: `acl_hit_count → count.packets`,
оба ACL hash code и hit kind сохраняются в `datafield*`, а имена интерфейсов — в dedicated
`interface` или подходящих `datafield*`. Отдельные semantic checks требуют `status=success`,
`warning→medium`, `Access/Authorization/Network`, ACL как `subject=rule + subject.name` и
запрещают placeholder `"Unknown"` в datafields. Поэтому формально валидный, но семантически
неполный или противоречивый mapping не считается успешным smoke.

Acceptance на всех 11 Cisco parser_id разделён на три независимых режима:

```powershell
uv run python tmp/acceptance_cisco_mapping.py --metadata-only
uv run python tmp/acceptance_cisco_mapping.py --replay-only
uv run python tmp/acceptance_cisco_mapping.py --live
```

- `--metadata-only` проверяет static fixture, 49 FieldDefinitions, release/corpus hashes
  и строит все 1752 observations без LLM и БД.
- `--replay-only` загружает 11 сохранённых MappingDefinitions, валидирует их на полном
  corpus и дважды применяет каждый mapping: 1752/1752 events, exact lineage и равенство
  результата между проходами. Semantic gates проверяют severity policy, reviewed categories,
  ACL subject, dedicated/fallback targets, observer conditions, directional counters и запрет
  placeholder datafields. Неполный или семантически неверный definition отклоняется без repairs.
  LLM, embeddings и БД не используются.
- `--live` выполняет ровно одно исследование `cisco.106100.first_hit.asa_host`, затем
  валидирует candidate на всех его replay rows. Только успешный candidate заменяет
  сохранённую first-hit definition; остальные 10 definitions не меняются. После этого
  выполняется тот же полный replay. Сохранения draft и публикации release нет.

Артефакты — `tmp/taxonomy-cisco-acceptance/`: manifest, initial/replay summaries,
replay JSONL, definitions и live trace. Режима `--resume`, 11 обязательных live-прогонов
и controller repairs неполных mappings больше нет: неполный candidate является ошибкой.

## Drafts и атомарная публикация

В draft сохраняется только snapshot с `version=0`. Его content-id включает
`base_release + normalization_release + snapshot`, поэтому одинаковое содержимое на
разных базах — разные черновики. `save_draft` идемпотентен для полной идентичности.

`publish_draft` — единственный путь в releases. Он:

1. отклоняет stale base и stale normalization release;
2. для **каждого** `MappingDefinition` проверяет targets, MP guideline order, полное
   normalized coverage и **каждый** exact evidence event (типы строгие, `True != 1`);
3. блокирует `taxonomy_metadata.active_release`, повторяет release-проверки и назначает
   следующий monotonic version;
4. перестраивает semantic index в той же транзакции.

Ошибка любого evidence или mapping не создаёт частичный release. Ошибка embedding
provider откатывает release, active metadata, частично записанные vectors и publication
status черновика. Изменения старого опубликованного snapshot не происходят.

## Normalization → observation → MP event

Единственный mapping input — `TaxonomyObservation`. Runtime вызывает существующий
`RuntimeNormalization.normalize`, валидирует результат как `NormalizationResult`, затем
`build_observation` соединяет normalized values с настоящими `ParserDefinition.description`,
`family`, parser release и полным набором `FieldDefinition` + lineage. После этого выбирается
active `MappingDefinition` для `parser_id + normalization_release` и вызывается чистый
`apply_mapping`. Возвращается `MappingResult`, включая typed
`taxonomy_mapping_not_found` / `stale_normalization_release`; LLM не вызывается.

RAW сохраняется только как untrusted `raw_evidence` и никогда не читается mapping engine.
`MappingRule.source_kind` допускает только `normalized_field` и `constant`. Отсутствующие
metadata/lineage возвращают typed errors; типы и описания не выводятся из значений.

Результат содержит плоский `event`, `lineage` каждого output field, стабильные `errors` и
`unmapped_normalized`. Каждое normalized field либо mapped, либо имеет непустую причину
в `unused_normalized_reasons`. `ok` выводится кодом как `not errors`.

Отсутствие dedicated semantic field не является основанием потерять meaningful distinct
value. Строки (hashes, internal identifiers, interface names, labels) сохраняются в
свободные `datafield1..10`, signed integers — в `numfield1..5`; если подходит dedicated
counter, например `count.packets`, используется он. Дубли уже смапленных значений,
transport-only metadata, исчерпание fallback-ёмкости и неподдерживаемый тип требуют
конкретной причины. Это контракт исследования: детерминированный engine гарантирует
непустую причину и типы, но не может доказать смысловую полноту произвольного текста.

## MP SIEM 28.0 syntax AST (WP1)

Отдельный от `MappingRule` контур `domain.models.mp_siem` + `engine.mp_siem` поддерживает
закрытый syntax subset для RuBackup 603: точные TEXT literals, direct/anonymous captures,
capture alternatives, `IPV4/IPV6/HOSTNAME/NUMBER`, `UNTIL`, терминальный `KEYVALUE`,
static field producer (`{msgid="603"}`), string constants, `$kv["key"]` и
`csv($kv["src"], "/", "")[0]`. Публичные операции:

```python
from taxonomy_agent.engine.mp_siem import (
    parse_mp_rule,
    render_mp_rule,
    validate_mp_rule,
    validate_mp_variant,
)
```

Renderer сохраняет порядок AST и не выбирает смысл. Parser возвращает `MpRuleParseResult`
с каталогизированными ошибками, а round-trip гарантируется как `AST → canonical text → тот же
AST`. Произвольные XP-выражения, comments/COND/subrules, token `?/+/*`, другие индексы и
недокументированное escaping не принимаются и не сохраняются как opaque text.

`MpSiemRuleVariant.syntax_version` всегда независимо равен `"28.0"`; `target` и
`taxonomy_reference_hash` пинуют отдельную taxonomy. RuBackup variant использует
`target="mp_siem_28.0"` и обязан валидироваться только против snapshot с тем же identifier и
content hash. Текущий 8.0 runtime по умолчанию не изменён. Versioned read-only loader:

```python
from taxonomy_agent.services.reference import load_taxonomy

mp28 = load_taxonomy("mp_siem_28.0")
```

Полный 28.0 reference содержит 301 field, 311 Enum values и 311 categories; variant test
дополнительно пингует его canonical hash и проверяет все RuBackup targets/constants против него.

Статическая валидация учитывает direct TEXT producers при required/duplicate checks, повторно
использует существующие Enum/type/automatic/category/source/id проверки и не исполняет MP codecs.
Она не доказывает missing-key/duplicate-key/escaping/CSV/IP/DateTime semantics, загружаемость или
cross-version compatibility. До import + exact replay в настоящем MP SIEM 28.0 результат —
только синтаксически и статически провалидированный candidate.

Канонический whole-rule fixture: `tests/fixtures/rubackup_603_mp.rule`.

## Полный persistent taxonomy search

`TaxonomySearchService` и runtime охватывают все **666 documents**: 212 fields,
232 Enum values и 222 categories, включая optional, automatic, datafield/numfield,
descriptions и полную category hierarchy. `kind=field|value|category` ограничивает выдачу.
Exact/substring, semantic и hybrid modes используют один и тот же полный corpus. Каждый документ
содержит исходное description, `description_en`, nonempty `aliases` и `metadata` (тип/flags,
Enum owner или category hierarchy); full добавляет text/content_hash. Для required/network/semantic fields
заданы curated English descriptions/aliases, для остальных документов используется детерминированный
fallback из канонического имени. Оба языка входят в exact/lexical scoring и embedding text; перевод
запроса не выполняется.

Vectors и content hashes сохраняются отдельно для каждой embedding model. Canonical state
в metadata подтверждает полноту индекса; lazy search строит отсутствующий индекс, publish
переиндексирует атомарно с release. Provider I/O использует только
`agent_core.embedding.encode/encode_many`; конфигурационная обвязка находится в
`services.semantic` и читает `EMBED_API_MODEL`, `EMBED_API_BASE_URL`, `EMBED_API_KEY`
(с общими `PARSER_AI_*` fallback). По умолчанию используется реальный настроенный provider.

Поиск не падает при provider failure: `provider_mode` честно сообщает `semantic`, `lexical`
или `lexical_fallback:<диагноз>`, а выдача продолжается lexical scoring.
`TAXONOMY_SEMANTIC_MODE=lexical` предназначен только для isolated tests/explicit local mode,
не для глобального отключения настроенных embeddings.

## Taxonomy reference и content identity

`services.reference.load_taxonomy()` читает READ-ONLY bundled `mp_siem_8.0.json` и
возвращает identified snapshot с 666 taxonomy entities и `mappings=[]`. Обновлённый
`TaxonomySnapshot.content_hash` — SHA-256 через публичный
`parser_agent.domain.models.primitives.canonical_hash`; каноническая сортировка делает hash
независимым от порядка коллекций, release `version` в него не входит. Consumed mappings
входят в hash, поэтому изменение любого mapping/evidence меняет identity release.

Девять required fields не захардкожены: engine получает их из `TaxonomyField.required`.
DateTime targets приводятся к UTC; naive timestamp требует explicit IANA timezone.
Condition formats — закрытый реестр `ip`/`hostname`. Неизвестные и automatic targets
запрещены, defaults и текущее время не подставляются.

Семантика Cisco-теста использует актуальные normalized names: `source_ip`,
`destination_ip`, `event_action`, `event_timestamp` и т.д., а не старые R028 aliases.

## Проверка

```powershell
uv sync
just test          # ruff + import-linter + docs + errors + pyright + non-DB pytest
just test-fast     # pure non-DB tests; registry suites используют isolated PostgreSQL
just db            # PostgreSQL integration marker; требует отдельную тестовую БД
```

Подробные правила слоёв — в `AGENTS.md`, `domain/AGENTS.md`, `engine/AGENTS.md`,
`storage/AGENTS.md` и `services/AGENTS.md`. Фактические гарантии, acceptance и известные
ограничения текущего среза собраны в `AUDIT.md`.
