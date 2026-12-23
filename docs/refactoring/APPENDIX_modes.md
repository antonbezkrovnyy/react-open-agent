# Приложение: режимы, defaults и output contracts

Read-only; ничего не запускалось. `confirmed` — видно в коде, не runtime-прогон.

## 1. Фактический glossary

| Контур/режим | Что фактически делает |
|---|---|
| Parser native | Native grammar/components Registry, без MP tools/formula/task/coordinated slots (`agent/modes.py:8-20,49-63`; `agent/tools.py:844-853`). |
| Parser mp | Тот же Native Registry/output; добавляет official MP docs/rcc/normalizer tools; formula необязательна в обычном MP case (`agent/tools.py:793-853`; `services/cases.py:190-212`). |
| Parser coordinated | Только internal `make_coordinated_agent/run_coordinated_observation`; требует coordinated_extraction + mp_formula; public принимает только native\|mp (`agent/observation.py:18-48`). |
| Normalization native | Canonical fields/types/transforms/profiles + lineage, без MP tools. |
| Normalization mp | Тот же NormalizationResult; MP tools, formula/task необязательны; отдельного XP output нет (`agent/tools.py:578-625`). |
| Normalization coordinated | Native candidate + closed coordinated_payload + mp_formula; payload не Rule (`services/cases.py:212-227`). |
| Taxonomy MP + native | Mapping-only: полный reference search + flat event + lineage, без SDK/XP (`entrypoints/api.py:395-430`). |
| Taxonomy MP + mp | SDK tools + обязательная formula при submit; official compile/replay перед publish; event + durable XP (`services/cases.py:105-125`). |
| Taxonomy factory | Отдельные FactoryService, releases/modules/dictionaries; FactoryExecutionResult; только target=native (`config.py:9-12,69-78`). |
| Taxonomy coordinated | MP tools + formula; RuBackup closed neutral payload; не Factory API target. |
| Runtime target=normalized\|event | Pipeline boundary, не semantic native mode (`api.py:38-46`). |
| Coordinated Workflow | Optional internal composition, не production runtime и не semantic registry. |

## 2. Env/CLI/API defaults

| Настройка | Code default | Root Compose/example | Допустимые значения/оговорки |
|---|---|---|---|
| PARSER_TARGET_MODE | None, обязателен | `${PARSER_TARGET_MODE:?...}`, example=native | native\|mp |
| NORMALIZATION_MODE | native | `${NORMALIZATION_MODE:-native}` | native\|mp process-level |
| TAXONOMY_MODE | factory | `${TAXONOMY_MODE:-factory}` | mp\|factory |
| RUNTIME_TAXONOMY_MODE | factory | зеркалит TAXONOMY_MODE | mp\|factory; нет startup handshake |
| TAXONOMY_TARGET_MODE | native | `${TAXONOMY_TARGET_MODE:-native}` | native\|mp; factory требует native |
| TAXONOMY_REFERENCE | mp_siem_8.0 | mp_siem_28.0 | 8.0\|28.0, только MP |
| TAXONOMY_FACTORY_PROJECTION_BACKEND | parquet | iceberg | parquet\|iceberg |
| persist | none | — | none\|runtime (Factory+event) |
| materialize | never | — | never\|auto |

DB defaults: Parser требует PostgreSQL DSN; N/T default sqlite, root Compose
общий PostgreSQL; Gateway default sqlite, Compose RUNTIME_STATE_DATABASE_URL.

## 3. Допустимые/спорные сочетания

| Сочетание | Статус |
|---|---|
| Parser/Norm native, Taxonomy mp target native, Runtime mp | Допустимо, synthetic MP smoke: native-tooling mapping, flat event, XP не требуется. |
| Parser/Norm native\|mp, Taxonomy mp target mp, Runtime mp | Допустимо: XP-producing; XP gate в Taxonomy. |
| Taxonomy factory target native, Runtime factory | Допустимо; Parser/Norm формально могут быть mp, но acceptance не найден. |
| Taxonomy factory target mp | Недопустимо: config_mode_mismatch. |
| Runtime/Taxonomy modes различаются | Settings не блокируют; startup handshake нет, ошибка на /v1/map. |
| Runtime factory + target=normalized | Допустимо, но Factory metadata обязательны до agent call. |
| persist=runtime + normalized/MP | Недопустимо. |

## 4. Output contracts

| Путь | Успех/ограничения |
|---|---|
| Parser /v1/parse | один contract независимо от native\|mp; captures/residual/trace/parser release; MP не меняет форму. |
| Parser /v1/research | response/research/trace/case/parser/base/active releases/open feedback; formula остаётся case data. |
| Normalization /v1/normalize | полный NormalizationResult; LLM не вызывается. |
| Normalization /v1/research | case/research/trace/draft/publish/normalization/releases/open feedback; MP не добавляет XP. |
| Taxonomy MP native /v1/map | MappingResult + reference/release; XP отсутствует. |
| Taxonomy MP mp /v1/map | event + mp_artifact; без XP → taxonomy_mp_artifact_not_found. |
| Factory /v1/map | result:{core,applied_modules,lineage,releases}, mode=factory; Core v2 10 полей. |
| Factory persist | FactoryPersistenceResult; success только core_ready. |
| Factory modules/events search | typed records/events; no partial event, materialization errors. |
| Runtime normalized | normalized/captures/lineage/releases/authoring/runtime_run_id. |
| Runtime MP event | flat event + taxonomy/unmapped/releases; XP target + mp_artifact. |
| Runtime Factory event | typed result + releases.factory + optional persistence. |
| Coordinated | bundle.json/formula.xp/summary.json/traces; ok=true требует Native validation+replay и только MP static validation. |

## 5. MP reference 8.0/28.0

| Свойство | 8.0 | 28.0 |
|---|---|---|
| Fields/Enum/categories | 212/232/222 | 301/311/311 |
| Documents | 666 | 923 |
| Hash | 8f182a08…ef | 46690162…72 |
| Fallback | datafield1..10, numfield1..5 | datafield1..20, numfield1..5 |
| Default | library/CLI/code | root Compose/Coordinated |

- SUPPORTED_TAXONOMIES=(8.0,28.0); другой ID отклоняется.
- version-0 bundled seed; Factory empty — None без synthetic.
- cross-reference scope и nonempty MP/Factory scope взаимно запрещены.
- prompt/tools получают фактический reference (666→923, datafield1..20).
- target_mode=mp сам не переключает 8.0→28.0.
- latest-formulas max taxonomy_release per parser_id, без taxonomy в key.

## 6. Coordinated: задача и границы

Идея: один semantic investigation → связанный SemanticRuleSpec → Native + MP 28.0
outputs без повторного исследования. Internal mode нужен для получения трёх
submitted payloads (coordinated_extraction/coordinated_payload/coordinated_event).

Ограничения:
- поддержан только RuBackup 603 onboarding/reuse с active parser+profile;
- полный EvidenceCorpus, positive case_id, exact RAW;
- allow_save=False,allow_publish=False у N/T;
- нет cross-registry transaction/rollback; partial case IDs сохраняются;
- parser release guard — постпроверка после parser stage;
- workflow сам не вызывает official SDK; hard gate — Native replay + static MP
  validation + formula round-trip;
- supplied mp_formula не передаётся в final official-supply path;
- generic clean-slate/production ingestion/Factory/MP import не входят.

## 7. Противоречия конфигурации/доков

- code 8.0 vs Compose 28.0 reference; code parquet vs Compose iceberg.
- RUNTIME.md примеры без Factory metadata и ожидают flat event при default Factory.
- Gateway docs «не пишет БД» vs собственные run/stage audit tables.
- Runtime README без RUNTIME_TAXONOMY_MODE.
- README/AUDIT утверждают отсутствие Taxonomy Exchange vs durable requirements.
- Factory research/reverse в plans «не реализованы» vs присутствуют в коде.
- Core v2 «стабилен» vs «реализован, но не принят».
- Taxonomy README описывает MP 8.0-only, не default Factory.
- Coordinated README official validation claim vs отсутствие hard gate.
- DARK_FACTORY — архитектурный проект, не текущая реализация.

## 8. Unverified

- live runtime; Core v2 live+lakehouse acceptance; полный Cisco acceptance;
- MP import/vendor acceptance; coordinated official formula validation;
- mixed 8.0/28.0 artifacts; Parser/Norm mp + Factory; coordinated CLI + 8.0.
