# Parser Registry 1.0.0 — спецификация

Статус: parser-only contract. Реализация — `registry_*.py`, `agent.py`, `corpus.py`, `validation.py`.

## 1. Публичная модель

- **Literal** — именованная непустая уникальная группа точных values с negative examples. Values сами являются positive examples; совпадение полное и case-sensitive.
- **Atom** — именованная маленькая regex-деталь с positive/negative examples.
- **Composite** — именованная grammar из `%{NAME}` и `%{NAME:capture}` ссылок на literals/atoms/composites. Тоже имеет examples. `syntax=tree` включает структурный DSL и tree diagnosis; `syntax=grok` сохраняет legacy regex compatibility.
- **FieldSpec** — контракт поля: `name`, `source`, `required`, `category=static/dynamic`, `type`, `role=terminal/intermediate`, `description`, `confidence`, `sources`, `allowed_when`, `required_when` и optional literal `value` для static field. Static value, lexical types и conditional constraints проверяются при execution; ноль и false не считаются отсутствием.
- **Layer** — узел DAG: `id`, `kind=grok/codec`, `mode=fullmatch/probe`, Composite или CEF/CSV/KV/JSON codec и `source=$raw` либо `SourceRef(layer,path)`. Path — JSON Pointer внутри `LayerResult.fields`.
- **CaptureCondition** — semantic applicability: значение capture, список допустимых значений или обязательное присутствие/отсутствие поля. Это не revision.
- **ParserDefinition** — стабильный `parser_id`, смысловая `family`, непустой DAG layers, required captures и Evidence. Legacy Stage отсутствует; обратной совместимости со старыми snapshots нет.
- **RegistrySnapshot** — literals, atoms, composites и parsers одной системы. `version=0` означает draft.
- **Registry Release** — опубликованный immutable snapshot с одним номером версии на весь Registry.
- **EvidenceCase** — RAW и optional expected captures. Negative Evidence содержит строки, которые parser обязан отклонить.
- **ResearchReport** — `essence`, `structure`, `strategy`, `record_schema`, `format_features`, `pitfalls` и `uncertainties`, без executable parser и decision. Каждый `record_schema.source` обязан существовать в `structure.path`.
- **ParserResponse** — `decision`, стабильный `parser_id`, `log_description`, `reason` и optional `research_report`. ResearchReport обязателен для `extend/new_branch` и его RecordSchema обязан совпадать с executable ParserDefinition. Никакого parser JSON.

Numeric revisions отдельных atoms, stages, parsers и Families отсутствуют. Content hashes — внутренний integrity mechanism, а не публичная модель работы инженера.

## 2. Сборка и расширение

`build_snapshot` принимает active snapshot и только изменённые кирпичики.

- Совпадение по имени заменяет объект **в draft**, не в production.
- Parser Evidence и negative Evidence сохраняются append-only; при публикации дополнительно восстанавливается Evidence из прежних releases. Нельзя сузить grammar, просто отбросив прежние примеры.
- Зависимости находятся из `%{NAME}` references автоматически.
- При безопасном изменении atom все composites пересобираются кодом.
- Циклы, неизвестные dependencies и одинаковые имена literal/atom/composite запрещены.
- Несовместимое изменение требует нового имени атома или отдельной parser-ветки, а не скрытого изменения всех parsers.

Изменение значения capture не меняет ни один объект.

### RecordSchema и documentation gates

- `required_fields` обязан совпадать с required-частью `record_schema`.
- Каждый capture, который parser реально возвращает, должен быть описан как required или optional FieldSpec.
- Каждая positive EvidenceCase должна содержать exact expected values всех required fields.
- Literal, Atom, Composite, ParserDefinition, Family и Response имеют descriptions. Model descriptions остаются гипотезами, execution является проверкой.
- При замене parser сохраняются Evidence, required fields и record_schema; полные expected values имеют приоритет над старыми incomplete values.

## 3. Execution и dispatch

ParserDefinition исполняет Layers в топологическом порядке. Каждый не-root Layer получает вход через `SourceRef(layer,path)` из `fields` предыдущего результата; независимые ветки одного structured документа допустимы. Legacy линейные stages сначала преобразуются в тот же Layer graph:

```text
RAW → Layer graph → captures + residual
```

Grok использует recursive references и `fullmatch` с timeout 1 second. Codec исполняется через `pipeline.try_parse`. `LayerResult.fields` содержит captures и служебный `$input` для compatibility links.

Tree Composites поддерживают sequence, non-capturing groups, alternatives, optional, bounded repetition и captures. Один tree executor используется для parsing и diagnosis, с memoization, limits по steps/candidates/backtracks/deadline, `ambiguous_parse`, `failing_path`, matched/remaining input и `confidence=confirmed|candidate`. Ссылки из tree Composite в legacy grok Composite запрещены.

Probe Layers поддерживают Grok и JSON. Они публикуют `$body`, `$remainder`, `$span`; непустой remainder требует ровно одного downstream consumer. Это позволяет покрыть `syslog prefix + JSON body + suffix` без catch-all.

Ограничения закладываются прямо в atom. Например PRI с сохранением angle brackets:

```regex
^<(19[01]|1[0-8]\d|[1-9]?\d)>$
```

Это 0..191. При встраивании атома в большую grammar внешние anchors удаляются compiler, поскольку полное совпадение выполняется уже на уровне каждого layer. IPv4 octets ограничены 0..255.

Отсутствие source layer/path, неверный source type, failed layer, nonempty residual или missing required capture означает failure. ParseResult содержит legacy `failed_stage` и стабильный `failed_layer`.

Runtime использует finite limits: `PARSER_MAX_RAW_CHARS`, tree steps/candidates/backtracks/deadline и JSON depth/fields. Agent имеет конечные model/tool/time budgets, finite model timeout и останавливается при повторной идентичной failed operation. Resource failures не маскируются под grammar mismatch. RAW и внешняя документация являются untrusted data.

Dispatch исполняет parsers active release:

- один match — `covered`;
- ноль matches — `unknown` с diagnosis;
- несколько matches — `ambiguous`; выбирать первый запрещено.

## 4. Draft и publication

```text
active release
  → изменённые кирпичики в draft с base_release
  → validate_draft
  → publish_draft
  → следующий Registry Release
```

Draft ID вычисляется из `(base_release, snapshot)`. Публикация допускается только при `active_release == base_release`; stale draft отклоняется без автоматического merge. Повторная публикация одинакового содержимого возвращает существующий release, а near-miss enrichment идемпотентен.

Publication повторно проверяет:

1. Content identity, dependencies и отсутствие циклов.
2. Все values literals принимаются, negative examples literals отклоняются; positive examples atoms/composites принимаются, negative отклоняются.
3. Positive parser Evidence исполняется с nonempty captures, required captures и expected values. `required_fields=[]` и `empty_captures` запрещены.
4. Negative parser Evidence отклоняется.
5. Каждая positive RAW глобально выбирает ровно один parser.
6. Все зависимые Evidence продолжают проходить после изменения literal/atom/composite.
7. Catch-all patterns, capture collisions и missing near-miss Evidence запрещены.
8. RecordSchema, static values, documentation и required expected captures проверяются.
9. Все Literal/Atom/Composite должны быть reachable хотя бы из одного ParserDefinition; `unreachable_component` блокирует active release.
10. `base_release` сверяется до validation и под lock активного release; stale draft получает `error=stale_draft` без изменения active release.

Ошибка оставляет active release неизменным. Успешная публикация атомарно создаёт новый release и обновляет `active_release`.

## 5. PostgreSQL persistence

`PARSER_DATABASE_URL` обязателен и использует `postgresql+psycopg://`.

| Таблица | Назначение |
|---|---|
| `parser_metadata` | `active_release` и `registry_format=bricks-v1` |
| `parser_releases` | Immutable snapshots с глобальным номером release |
| `parser_drafts` | Изменения до публикации и validation report |
| `parser_feedback` | Открытые ограничения и их resolution |
| `parser_research` | Принятые Responses модели и отдельно сохранённые ResearchReports |
| `parser_semantic_embeddings` | Derived semantic index: Family/Parser/Layer/Field/Literal/Atom/Composite/Evidence/ResearchReport, model и normalized vectors. Не source of truth. |

Старые таблицы и Registries не читаются и не мигрируются.

## 6. Семь model operations

| Tool | Что делает |
|---|---|
| `inspect(raw)` | Active dispatch, diagnosis и компактный список кирпичиков |
| `web_search(query, limit?)` | Поиск внешней документации через SearXNG по обезличенным идентификаторам, без RAW |
| `execute(raw, parser_id?, draft_id?, component_name?)` | Execution parser/literal/atom/composite по имени |
| `save_draft(...)` | Меняет только переданные кирпичики и пересобирает зависимости |
| `validate_draft(draft_id)` | Полный deterministic Evidence report |
| `publish_draft(draft_id)` | Публикует один следующий release после повторных gates |
| `feedback(action, ...)` | Report/list/resolve ограничения |

Replay выполняет `corpus.py`, а не модель. Публикация не доказывает стоимость исследования.

### Semantic search

`inspect` для uncovered/ambiguous RAW вызывает `registry_semantic.search`:

- documents строятся для Family, ParserDefinition, Layers, FieldSpec, Literal, Atom, Composite, Evidence и ResearchReport; `kinds` ограничивает поиск нужным типом;
- embeddings сохраняются в `parser_semantic_embeddings` при публикации/save_research и обновляются по `(entity_kind, entity_id, model_name)` без duplicate INSERT;
- `EMBED_*` из `.env` имеют приоритет над stale shell-значениями; перед первым research выполняется vector preflight;
- score лишь ранжирует candidates. Reuse и publication решаются только execution и Evidence;
- failed mandatory indexing возвращает `semantic_index_failed` и не публикует release; search явно сообщает lexical fallback;
- при отсутствии настоящего reranker API стадия пропускается без chat-имитации;
- replay не вызывает semantic search и не создаёт embedding client.

## 7. Decisions

- `reuse` — active parser подходит без изменений.
- `extend` — существующий кирпичик или ветка безопасно расширены.
- `new_branch` — нужна новая parser-ветка или новая смысловая группа.
- `unknown` — parser=null и open blocking Feedback с этой RAW обязателен.

Для остальных decisions `parser_id` обязан существовать в active release и однозначно исполняться на RAW.

## 8. Reference semantic taxonomy для Cisco

Это ожидаемая смысловая иерархия, а не обязательные имена `parser_id`, которые агент обязан копировать.

| Family | Parser | Назначение |
|---|---|---|
| `cisco.106023` | `ports.asa_hostless` | TCP/UDP + порты, ASA без host |
| `cisco.106023` | `ports.asa_host` | TCP/UDP + порты, ASA с host |
| `cisco.106023` | `ports.pix_host` | TCP/UDP + порты, PIX с host |
| `cisco.106023` | `icmp.asa_hostless` | ICMP без портов, ASA без host |
| `cisco.106023` | `icmp.asa_host` | ICMP без портов, ASA с host |
| `cisco.106023` | `icmp.pix_host` | ICMP без портов, PIX с host |
| `cisco.106023` | `numbered.asa_hostless` | `Deny protocol N`, ASA без host |
| `cisco.106100` | `first_hit.asa_host` | `first hit`, ASA с host |
| `cisco.106100` | `interval.asa_host` | Interval, ASA с host |
| `cisco.106100` | `interval.asa_hostless` | Interval, ASA без host |
| `ipssi` | `kv` | RFC3164 без года + KV codec |

Это 11 semantic executable variants при трёх Families. Общие composites переиспользуются, а `CaptureCondition` различает `app`, наличие `host` и hit-mode. Минимальность как математический минимум не заявляется.

## 9. Release acceptance

- Полный suite проходит на `parser_test`.
- Safe atom extension публикует один следующий release без новых parsers; incompatible change отклоняется.
- Fresh-process Cisco replay: 1763/1763, 0 model calls, 0 tokens, 0 uncovered/ambiguous/blocking Feedback.
- SVG и offline HTML строятся из active release и проверяются в браузере.
- Старый DAG runtime не импортируется. Второго source of truth нет.
- Не заявляются golden correctness всех captures, cold research baseline или production scale без отдельных данных.
