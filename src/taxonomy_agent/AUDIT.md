# Аудит taxonomy_agent — 2026-12-18

Исторический аудит на дату. Пути, counts и smoke reports ниже относятся к тому срезу и к git history,
а не к текущей архитектуре; актуальные контракты — `AGENTS.md`, `README.md` и `docs/refactoring/RUNTIME.md`.
Документ фиксирует фактические гарантии того среза, найденные регрессии и границы acceptance.

## Что проверено

- Входной контракт: `NormalizationResult + ParserDefinition/FieldDefinition metadata
  → TaxonomyObservation`; RAW доступен только как untrusted evidence.
- Полный MP SIEM 8.0 reference: 212 fields, 232 Enum values, 222 categories и 666
  searchable documents с RU/EN описаниями, aliases и metadata. Exact, semantic и hybrid
  search используют один полный corpus, включая optional `datafield*`/`numfield*`.
- Детерминированный mapping: плоский event, required fields, типы/Enum/categories,
  запрет unknown/automatic targets, explicit deny/status invariant, provenance каждого
  output и стабильные errors.
- Case/research/feedback: verdict выводится кодом, agent tools не сохраняют и не
  публикуют; только controller вызывает save/publish после независимой валидации.
- Persistence: собственные Alembic migrations, versioned drafts/releases и атомарная
  публикация с semantic reindex.

## Корни семантических регрессий

Сравнение `d6f7c25` с упрощённой версией показало, что проблема была не только в prompt:

1. Полный `get_taxonomy_guidelines` был заменён compact выдачей без правил
   action/object/status, importance, category и actor/source. Например, потерялся явный
   invariant `deny connection → status=success`.
2. Из stable prompt исчезли semantic sequence, запрет guessing по имени поля, id/msgid
   convention, exact Enum/value_map requirements и minimal-repair workflow.
3. Compact inspection не содержал `FieldDefinition.allowed_values`, хотя complete
   closed-domain value maps требовались. Compaction скрывал первичный inspection, и модель
   была вынуждена повторно запрашивать большой full observation или сокращать source domain.
4. Taxonomy summary потерял `metadata` с типами/flags/category hierarchy, а English
   descriptions status/importance были слишком неоднозначными.
5. `search_mappings` не давал запросить sibling definitions через tool boundary, а query
   и неупорядоченный `limit=3` мешали единым conventions между parser variants.
6. Полный rendered prompt всё ещё содержал nested `expected_event` и MappingEvidenceCase,
   хотя markdown-тест утверждал, что ручной expected event удалён.
7. Преждевременный `blocked` принимался за terminal result при незавершённых lookups.
8. Исторический acceptance скрывал severity проблему controller repairs: единой политики
   `warning=medium` не было ни в model input, ни в semantic assertions. Возвращать repairs
   было бы неправильно — политика должна быть явной.

## Что исправлено

### Prompt и tools

- Compact guidelines и stable prompt теперь содержат action/object/status, полный monotonic
  severity map, reviewed category branches, subject/event_src, dedicated targets, id/msgid,
  exact value_map/Enum rules и semantic preview review.
- `deny/connection/failure` дополнительно отклоняется детерминированным engine как
  `semantic_action_result_conflict`; это явный invariant bundled guideline, а не vendor hack.
- Compact inspection включает `allowed_values`; после compaction повторяется compact, а не
  full ради восстановления normalized values. Lineage и RAW остаются opt-in.
- Taxonomy summary снова включает `metadata`; curated descriptions различают action result,
  security importance и event category.
- `search_mappings` сохраняет defaults current parser/summary/limit=3. Opt-in
  `all_parsers=True` включает tokenized AND query, поиск по constants/value_maps, sources в
  summaries и deterministic current-release/relevance ranking.
- Model-facing upsert schema больше не содержит evidence или `expected_event`. Controller
  по-прежнему вычисляет ordinary evidence из полного internal observation.
- Prompt запрещает `blocked` из-за pending lookups, unfinished design или repairable
  validation issues и требует одну complete definition с минимальными concrete repairs.

### Reviewed semantic policy

Для Cisco acceptance зафиксирована единая проверяемая политика:

- `emergency/alert/critical/error=high`, `warning=medium`, `notice=low`,
  `informational/debug=info`; source-driven map покрывает весь domain;
- access-control deny → `Access/Authorization/Network`;
- periodic ACL usage accounting → `Accounting/Network Accounting/Firewall Rules Usage`;
- ACL decision rule → `subject=rule + subject.name`;
- dedicated `interface`, `tcp_flag`, `count.*` предпочтительнее fallback;
- initiator bytes/packets → out, responder bytes/packets → in;
- observer hostname разводится по условиям IP/hostname;
- hashes, hit kind, destination interface и interval сохраняются в fallback;
- placeholders `Unknown`, `Risk unknown`, `::` не материализуются в datafields;
- duplicate outcome/numeric severity/PRI/application marker/raw message имеют конкретные
  unused reasons вместо дублирования события.

Сохранённые definitions получены одноразовым reviewed merge старых и новых артефактов:
старое и новое не принимались wholesale. Из нового оставлены подтверждённые deny-status,
counter direction, conditional host и coverage improvements; из старого — dedicated targets
и semantic conventions. Runtime/controller repairs в acceptance отсутствуют.

Для ASA 106100 смысл hash codes подтверждён официальной документацией Cisco: первый
относится к object-group ACE, второй — к constituent regular ACE. Это внутренние
идентификаторы сработавших ACL entries, видимые через `show access-list`, а не хэши
содержимого пакета:
<https://www.cisco.com/c/en/us/td/docs/security/asa/syslog/asa-syslog/syslog-messages-101001-to-199021.html#con_4769049>.

## Live-smoke: два независимых финальных прогона

Команда: `uv run python tmp/smoke_agent.py`. Оба прогона завершились `submitted
new_mapping`, сохранили draft без публикации, получили `active_release=0`, пустой feedback
и прошли все fallback/semantic assertions:

| Метрика | Run 1 | Run 2 |
|---|---:|---:|
| Model calls | 20 | 30 |
| Total tokens | 426338 | 675908 |
| Duplicate tool calls | 0 | 2 |
| Semantic checks | all green | all green |

Для сравнения: старый smoke использовал 24 calls / 991699 tokens / 6 duplicates, а v3 —
38 calls / 984766 tokens / 9 duplicates и допустил `status=failure`. В финальных событиях:

- deny `status=success`, `warning=medium`, reviewed deny category;
- ACL `subject=rule`, `subject.name=CSM_FW_ACL_`;
- `source_interface=Outside → interface`;
- `acl_hit_count=1 → count.packets`;
- hit kind, destination interface и оба hash codes сохранены в datafields;
- placeholder datafields отсутствуют.

Артефакты: `tmp/smoke_taxonomy_report.json`, сохранённые v4 reports и JSONL traces.
Метрики не являются performance SLA: число вызовов между прогонами меняется, но semantic
checks воспроизвелись 2/2.

## Полный live + deterministic replay

Команда: `uv run python tmp/acceptance_cisco_mapping.py --live`.

- один live case `cisco.106100.first_hit.asa_host`;
- 26 model calls, 648992 total tokens, 146.772 seconds;
- candidate прошёл structural и semantic full-corpus validation перед заменой definition;
- 11 mappings, 49 normalized FieldDefinitions;
- **1752/1752 events accepted**;
- **1752/1752 одинаковых результатов** во втором проходе;
- corpus/release hashes совпали;
- open feedback 0, failures пусты, repairs отсутствуют;
- deterministic replay занял 6.274 seconds и использовал 0 LLM calls/tokens.

`--replay-only` использует те же semantic gates без LLM, embeddings или БД. Невалидный
candidate отклоняется, а не исправляется контроллером. Артефакты —
`tmp/taxonomy-cisco-acceptance/manifest.json`, summaries, definitions и replay JSONL.

## Статические и integration gates

- `src/taxonomy_agent`: `just test` — Ruff, Pyright, domain docs, error catalog,
  4 import contracts и **178 passed / 5 deselected**.
- `checks/check-fast.ps1`: parser **182 passed**, normalization **164 passed**,
  taxonomy **73 passed**, web **5 passed**; Ruff/Pyright/import contracts зелёные.
- Последний отдельный taxonomy DB gate: **5 passed**; Alembic upgrade head выполнен.
  Исторические агрегированные counts выше относятся к исходному прогону, а не к текущему дереву.
- `git diff --check` не выявил whitespace errors.

## Границы доказательства

- Semantic gates доказывают зафиксированную политику на 11 Cisco parser IDs и 1752 rows,
  а не универсальную правильность всех возможных MP SIEM mappings или других vendors.
- Engine не пытается угадать произвольную category/importance/actor semantics. Для них нужны
  reviewed acceptance и live assertions; только explicit deny/status invariant вынесен в код.
- Live-smoke исследует один representative parser. Остальные 10 definitions проходят offline
  full-corpus validation; 11 обязательных LLM-запусков и resume по-прежнему нет.
- Публикация покрыта unit/PostgreSQL gates, включая duplicate submit/publish races,
  rollback после частичной записи vectors и cross-reference scope. Отдельный live
  `publish_draft → RuntimeMpTaxonomy.map_raw()` выполнен на реальном runtime/PostgreSQL с
  aware reference_time, точным event/lineage и повторным map из нового service instance.
  MP SIEM external acceptance этим не доказывается.
- Taxonomy не подключена к активному web UI; Web заархивирован и не является runtime consumer.
- Текущий typed input — observation; Taxonomy владеет feedback и durable Semantic RequirementClient к
  Normalization в MP/Factory. Прямого Exchange с Parser у Taxonomy нет.
- Durable Dream и typed ingestion outbox реализованы с CLI consumers (migration 0011, `DREAM.md`);
  semantic auto-merge/auto-close ими не заявляются.
- Semantic search зависит от внешнего embedding provider. При сбое поиск остаётся доступен
  lexical fallback и обязан честно вернуть `provider_mode`.

## Документация

Корневые README/AGENTS, `agent_core` и пакетные docs синхронизированы с тремя агентами,
актуальными modes `--metadata-only` / `--replay-only` / `--live`, compact tool payloads,
sibling search, semantic policy и отсутствием controller repairs. Устаревшие 11 обязательных
live-запусков, `--resume`, skeleton и manual ordinary evidence в инструкции не возвращаются.

## Дополнение: MP SIEM 28.0 и coordinated RuBackup (2026-12-18)

Добавлен отдельный, не меняющий legacy 8.0 runtime контур:

- `load_taxonomy("mp_siem_28.0")` загружает новый read-only reference: **301 fields**,
  **311 Enum values**, **311 category rows**, **923 derivable documents**. Canonical hash:
  `46690162f81b263d3a8e3b09b63e2aa202af0a52498616eff3e9173ec4e05972`.
  Источники и ограничения — `reference/mp_siem_28.0.provenance.*`.
- Typed MP AST, deterministic renderer, closed parser и static variant validation находятся
  в `domain/models/mp_siem.py` и `engine/mp_siem.py`. Повторный `just test`:
  **155 passed / 1 deselected**, Ruff/Pyright/domain docs/error contracts зелёные.
- Новый `src/rule_orchestration` связывает Semantic RuleSpec, Native definitions и фактический
  MP AST/formula в одном JSON RuleBundle. RuBackup synthetic replay: **6/6 exact cases**;
  повторные lowering/replay равны; MP formula совпадает с
  `tests/fixtures/rubackup_603_mp.rule`.

Эти результаты доказывают deterministic lowering, AST round-trip и Native replay только на
synthetic corpus. Они не доказывают vendor coverage, MP KEYVALUE/CSV/DateTime runtime
semantics, импорт в MP SIEM или differential replay. MP runtime replay остаётся `pending`,
external acceptance — `unavailable` до предоставления SDK/KB/test SIEM.

## Дополнение: WP5a onboarding/reuse live-smoke

Последовательный smoke `coordinated_workflow/tmp/smoke_rubackup_agent_payloads.py` подтвердил на
живой модели и реальных embeddings:

- parser `reuse`, case `submitted`, closed extraction payload;
- normalization `reuse`, case `submitted`, пять closed transformation operations;
- taxonomy `new_mapping`, case `submitted`, neutral event payload на `mp_siem_28.0`, без
  publication и без draft;
- deterministic assembly в один Semantic RuleSpec, Native replay **6/6**, MP validation
  `passed`, MP replay `pending`, external `unavailable`;
- open feedback parser/normalization/taxonomy: **0**;
- повторная материализация `formula.xp` и bundle без LLM, formula совпадает с golden.

Общий `checks/check-fast.ps1` после изменений: **617 tests** (parser 187, normalization 170,
taxonomy 161, rule_orchestration 94, web 5), Ruff/Pyright/import contracts зелёные.

Это именно onboarding/reuse, а не clean-slate generation, full-corpus authoring, reverse
requirements, coordinated Native publication или MP runtime acceptance.

Дополнительный legacy Cisco live-smoke после изменения общего prompt также зелёный:
`submitted new_mapping`, unpublished draft, active release 0, semantic/fallback checks зелёные,
open feedback 0. Это подтверждает отсутствие регрессии legacy 8.0 поведения. После финальной
правки prompt повтор подтверждён trace `491b37b6f9c84cc6bd2617e7525be97f`: один upsert, ноль
duplicate tool calls, все semantic/fallback checks зелёные.

Дополнительные gates: `checks/check-db.ps1` — parser **80 passed / 2 skipped**, normalization
**107 passed**, taxonomy **1 passed**. Wheels для `rule_orchestration`, `taxonomy_agent` и
`mp_siem_sdk` собраны; MP 28.0 JSON/provenance, актуальный taxonomy prompt, backend modules и SDK
services включены в дистрибутивы. `git diff --check` не выявил whitespace errors.

## Дополнение: official MP SDK tools

`src/mp_siem_sdk` подключает официальные `rcc` и `normalizer-cli` без расширения custom XP AST.
`tmp/official_sdk_report.json` подтверждает graph build и **6/6 synthetic replay cases**, включая
сохранение timestamp offset, `.000` fractions и omission invalid `src` IP. Agent-facing
`validate_mp_formula` и `search_mp_siem_reference` проверены из всех трёх tool surfaces через
`tmp/smoke_agent_tools.py`. Живой `tmp/smoke_agent_tools_live.py` дополнительно подтвердил
`validate_mp_formula` из каждого LLM loop, submitted cases и open feedback 0; taxonomy
case `2fb9e37d4693457280275e052f69bdcb`, trace `4ffbb225d6f442008c0ac1210e3542c8`: 73 events,
0 duplicate tool calls. Общий
`checks/check-fast.ps1`: **633 tests** (parser 190, normalization 172, taxonomy 164,
rule_orchestration 96, mp_siem_sdk 6, web 5), Ruff/Pyright/import contracts зелёные. Это не MP
import acceptance и не vendor-confirmed coverage.

## Дополнение: audit hardening и clean Cisco single-pass (2026-12-19)

- Target modes скрывают MP tools из Native; paginated reference pages, process-wide caches, hybrid
  provider ranking и official graph/formula/report handoff не используют custom XP interpreter.
  Real semantic reference smoke завершился `provider_mode=hybrid`; embedding identity включает модель
  и provider, changed documents переиндексируются, scoring failures остаются в lexical fallback.
- SDK compile/replay/compare, bounded caches, exact field diffs, trailing-safe process capture и
  rejected/error trace покрыты tests и official smoke. Terminal normalization submit больше не принимает
  stale candidate, пропущенные unused reasons, failed validation или превышенный budget.
- Clean Cisco ASA 106100 chain завершён без resume: parser `reuse`, normalization `new_profile`,
  taxonomy `new_mapping`, open feedback 0. Official positive/near-miss replay проверил static message-ID
  applicability, truncated rejection, exact UTC/timezone, protocol, required frame, reviewed categories,
  severity map и meaningful datafield/count fallback. Артефакты —
  `mp_siem_sdk/tmp/cisco_agent_formula.xp` и `.report.json`. Это не MP import/vendor acceptance;
  `-10800` относится только к доказанному `+03:00` fixture, production timezone требует конфигурации.
- Live RuBackup smoke трёх loops: parser 1, normalization 2, taxonomy 1 validation call, submitted
  cases, точное сохранение supplied formula, open feedback 0; taxonomy trace 85 events / 1 duplicate.
- Текущий fast-gate: **682 non-DB tests**, Ruff/Pyright/import contracts зелёные. DB-gate:
  parser **83 passed / 2 skipped**, normalization **113 passed**, taxonomy **1 passed**, включая
  lossless embedding migration и terminal-submit cases. Wheels SDK, orchestration и taxonomy собраны,
  новые modules/prompts/reference присутствуют в дистрибутивах.
