# Аудит taxonomy_agent — 2026-12-18

Документ фиксирует фактические гарантии текущего среза, найденные регрессии и границы
acceptance. Он не заменяет правила в `AGENTS.md` и публичный контракт в `README.md`.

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
  4 import contracts и **73 passed / 1 deselected**.
- `checks/check-fast.ps1`: parser **182 passed**, normalization **164 passed**,
  taxonomy **73 passed**, web **5 passed**; Ruff/Pyright/import contracts зелёные.
- `checks/check-db.ps1`: parser **79 passed / 2 skipped**, normalization
  **104 passed**, taxonomy **1 passed**; Alembic upgrade head выполнен для всех схем.
- `git diff --check` не выявил whitespace errors.

## Границы доказательства

- Semantic gates доказывают зафиксированную политику на 11 Cisco parser IDs и 1752 rows,
  а не универсальную правильность всех возможных MP SIEM mappings или других vendors.
- Engine не пытается угадать произвольную category/importance/actor semantics. Для них нужны
  reviewed acceptance и live assertions; только explicit deny/status invariant вынесен в код.
- Live-smoke исследует один representative parser. Остальные 10 definitions проходят offline
  full-corpus validation; 11 обязательных LLM-запусков и resume по-прежнему нет.
- Публикация покрыта unit/PostgreSQL gates, но отдельный live end-to-end с фактическим
  `publish_draft → TaxonomyService.map()` пока не выполнялся: smoke и acceptance намеренно
  не публикуют releases.
- Taxonomy отсутствует в `src/web`; операторский web UI обслуживает parser и normalization.
- Exchange с parser/normalization у taxonomy не реализован. Текущий typed input —
  observation; feedback хранится в собственной taxonomy схеме.
- Outbox и Dream намеренно отсутствуют; их таблицы и заготовки не нужны текущему потребителю.
- Semantic search зависит от внешнего embedding provider. При сбое поиск остаётся доступен
  lexical fallback и обязан честно вернуть `provider_mode`.

## Документация

Корневые README/AGENTS, `agent_core` и пакетные docs синхронизированы с тремя агентами,
актуальными modes `--metadata-only` / `--replay-only` / `--live`, compact tool payloads,
sibling search, semantic policy и отсутствием controller repairs. Устаревшие 11 обязательных
live-запусков, `--resume`, skeleton и manual ordinary evidence в инструкции не возвращаются.
