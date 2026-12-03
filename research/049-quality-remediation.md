# R049 — Исправление quality-контура Parser Registry

> Основание: R048. Изменения вносились отдельными шагами и после каждого проверялись на одной RAW и focused tests. Это не описание планируемой архитектуры: ниже фиксируются только реализованные и проверенные изменения. Полный cold-результат будет добавлен после его фактического завершения.

## Executive summary

- Registry переведён на Layer-only execution. Legacy `Stage`, `ParserDefinition.stages`, Stage→Layer adapter и compatibility-ветки удалены; обратной совместимости со старыми snapshots нет.
- Semantic index расширен до Family, ParserDefinition, Layers, FieldSpec, Literal, Atom, Composite, Evidence и ResearchReport. Добавлены `kinds`, preflight и явный failure обязательной индексации.
- Prompt получил operational taxonomy и canonical timestamp example. Deterministic gates отклоняют static Atom, многосущностный Atom, references в Atom и implicit Composite syntax.
- `inspect` поддерживает targeted `component_name`; `execute` использует тот же аргумент. Diagnosis содержит failed layer/path/trace и один релевантный ParserDefinition.
- `validate_snapshot` возвращает `architecture`, `execution`, `semantic`, `documentation` scopes и `not_checked`.
- `timestamp` проверяется как реальная календарная дата/время, а не произвольная строка. Catch-all gate работает на Layers.
- Настоящий reranker API отсутствует; стадия пропускается. Chat-имитация reranker удалена.
- Полный regression suite: **84 passed**.

## 1. Однострочный model acceptance

Условия:

- вход: первая RAW `data/artifact_cisco_firewall.log`, пустая PostgreSQL DB `parser_quality_20261203`;
- run: `quality-one-20261203`;
- новый prompt, taxonomy gates, Layers и semantic preflight.

Фактический результат:

| Метрика | R048 первая RAW | R049 одна RAW |
|---|---:|---:|
| Model calls | 22 | **18** |
| Total tokens | 964 274 | **556 138** |
| Input tokens | 895 085 | 508 007 |
| Output tokens | 69 189 | 48 131 |
| ParserDefinition | 1 | 1 |
| Literal | 0 | **19** |
| Atom | 15 | **13** |
| Composite | 2 | **6**, все `syntax=tree` |
| Semantic embeddings | 0 | **62** |
| Итог | Опубликован | Опубликован и исполнен |

Tokens снизились на 42,3%, calls — на 18,2%. Это одна траектория, а не доказанная устойчивая стоимость: окончательная оценка только по полному cold.

`BSD_DATETIME` создан как Composite. Модель также вынесла статические лексемы и месяцы в Literal, punctuation — в отдельные Literals, а grammar — в tree Composites. `validate_snapshot` вернул `ok=true` и все scopes зелёные.

Артефакты:

- `research/quality-one-20261203.initial.summary.json`;
- `research/quality-one-20261203.progress.jsonl`;
- `research/quality-one-20261203.traces.jsonl`.

## 2. Однострочный offline replay

Тот же Registry, AI endpoint отключён:

- 1/1 `covered`;
- 0 model calls, 0 tokens;
- 0 failures и ambiguity;
- 0,244 s.

Артефакты: `research/quality-one-replay-20261203.replay.summary.json` и соответствующий progress.

## 3. Semantic index и поиск

Последовательно проверено на живом release 15 перед переходом к Layer-only snapshots:

- Family: 51 документ;
- Layers: 77 документов;
- FieldSpec: 313 документов;
- Evidence и ResearchReport: 396 документов.

Все vectors имеют 2560 dimensions, модель `embedding`. Search возвращает `mode=semantic`; примеры top-1:

- `cisco.asa.106023_host_icmp_nohash` для ICMP without ports;
- `cisco.firepower.connection_event` для Firepower URL reputation;
- `cisco.asa.106100` для access-list first hit;
- ResearchReport id=7 для portless protocol research.

`kinds` устраняет вытеснение ParserDefinition большим числом FieldSpec/Evidence. `save_research` обновляет индекс сразу. `semantic_index_failed` отклоняет publish при обязательной failed indexing; preflight возвращает реальную размерность vector.

Reranker отсутствует как стадия: `/rerank` вернул 404, chat-замена не используется.

## 4. Taxonomy и tools

Prompt теперь содержит правило самостоятельных смысловых частей:

- Literal — закрытый набор точных строк;
- Atom — одно динамическое значение без независимых captures, разделители IPv4/UUID допустимы;
- Composite — структура из самостоятельных смысловых частей, даже одна динамическая часть рядом со статической структурой.

Canonical example: `MONTH` Literal + `DAY/YEAR/TIME` Atoms → `BSD_DATETIME` Composite. Контрпримеры `first hit`, `300-second interval`, `user=alice`, IPv4 и UUID также включены.

Gate проверяет:

- `static_atom_should_be_literal`;
- `composite_atom_pattern`;
- `atom_contains_component_reference`;
- `implicit_composite_syntax`.

`inspect(raw, component_name=...)` возвращает полный component. Обычный inspect содержит компактные parser summaries, parser-only semantic candidates и diagnosis с `failed_layer`, `failing_path`, trace и одним полным ParserDefinition. Старого `grok_name` нет: execute и inspect используют `component_name`.

## 5. Semantic timestamp и adversarial checks

На модельном parser проверено:

| RAW timestamp | Результат |
|---|---|
| `Feb 12 2023 13:00:30` | Принят |
| `Feb 29 2023 13:00:30` | `invalid_field_type:timestamp` |
| `Feb 30 2024 13:00:30` | `invalid_field_type:timestamp` |
| `Feb 99 2023 99:99:99` | `composite_mismatch` |

Для BSD timestamp без года используется leap-year semantic check. Отдельный regression mutation доказывает, что невалидная календарная Evidence делает `scopes.semantic.ok=false`, даже если structural grammar совпадает.

`not_checked` явно оставляет независимый golden и unknown generalization вне заявленного `ok`.

## 6. Удаление legacy Stage

Удалены:

- `Stage` из schema;
- `ParserDefinition.stages`;
- Stage→Layer conversion и identity compatibility;
- `stages` из inspect/semantic/visualization;
- legacy fixtures вместо compatibility shim переведены на Layer DAG.

Проверка одной RAW через Layer-only executor дала полные captures, включая timestamp parts, host, ACL, endpoints, counters и HEX. Старый release с `stages` новый код намеренно не загружает.

## 7. Regression suite

После исправления fixture-нарушений нового контракта (`ASA_APP` переведён в Literal, syntax указан явно):

- **84 passed, 17 warnings**;
- Layers, Literals, tree grammar, codecs/probe, releases, security limits, ResearchReport, semantic index/preflight и adversarial timestamp входят в suite;
- failed provider test подтверждает отсутствие публикации и явный fallback report.

## 8. Полный cold после исправлений

`quality-cold-20261203` завершён на всех 1763 RAW с новой пустой PostgreSQL DB, затем выполнен `quality-cold-replay-20261203` с отключённым AI endpoint.

### Coverage и Registry

- cold: 1749 covered without model + 14 researched = **1763/1763 итогового покрытия**;
- одна failed первая RAW (`agent_model_call_limit`) позднее восстановлена второй исследовательской траекторией;
- replay: **1763/1763**, 0 model calls, 0 tokens, 0 failures, 0 uncovered, 0 ambiguous;
- release 14: **30 Literal, 16 Atom, 36 Composite, 13 ParserDefinition, 2 Families**;
- **479 semantic embeddings**;
- open/blocking Feedback: 0; все 18 записей resolved.

### Стоимость и скорость

| Метрика | R048 cold-scope | R049 quality-cold | Оценка |
|---|---:|---:|---|
| Model calls | 195 | 199 | +2,1% |
| Total tokens | 5 632 436 | 7 387 743 | **+31,1%** |
| Initial duration | 4605,518 s | 2100,995 s | **−54,4%** |
| Replay duration | 27,281 s | 560,417 s | **≈20,5× медленнее** |
| Literal | 0 | 30 | Строгая декомпозиция |
| Atom | 24 | 16 | Меньше, более строгие |
| Composite | 12 | 36 | Tree grammar стала детальнее |
| ParserDefinition | 13 | 13 | Без роста веток |
| Semantic embeddings | 0 | 479 | Полный index |

Строгая grammar и полный index подтверждены, но **общая экономия и производительность не доказаны**: tokens выросли, а replay существенно замедлился. Более быстрый cold wall time не компенсирует tree execution cost на массовом dispatch.

Артефакты: `research/quality-cold-20261203.initial.summary.json` и `research/quality-cold-replay-20261203.replay.summary.json` с соответствующими progress/traces.


## 9. Tool payload и адресные drafts

Анализ `quality-one-20261203.traces.jsonl` подтвердил два дефекта:

- полный Registry на 14–15K символов генерировался повторно;
- около 10K дополнительных аргументов уходило на фиктивные `probe.src1..7`, которые модель создавала только ради validation.

Добавлены `validate_draft(scope="components")` и явный `scope="release"`. Промежуточная component validation больше не требует reachable ParserDefinition, а prompt запрещает dummy parsers и требует продолжать последний `draft_id`.

Отдельный patch на одном Literal подтвердил: component validation и execute успешны, release scope честно возвращает `unreachable_component`, dummy parser не нужен.

A/B на одной и той же первой RAW:

| Метрика | `quality-one` | `patch-one` | Изменение |
|---|---:|---:|---:|
| `save_draft` payload | 53 179 | 41 753 | **−21,5%** |
| Общий tool payload | 54 749 | 44 270 | **−19,1%** |
| Фиктивные `probe.src*` | Есть | **Нет** | Устранены |
| Model calls | 18 | 23 | +27,8% |
| Total tokens | 556 138 | 653 892 | +17,6% |
| Duration | 263,852 s | 208,750 s | −20,9% |
| Literal / Atom / Composite | 19 / 13 / 6 | 19 / 11 / 5 | Другая декомпозиция |
| Semantic embeddings | 62 | 61 | Индекс работает |
| Replay | 1/1, 0,244 s | 1/1, 0,204 s | Без модели |

Это улучшение tool contract, но **не доказанная экономия исследования**: часть drafts модель всё равно начинает заново, calls/tokens выросли. Различия времени и состава сущностей являются variance одной траектории, а не доказанным общим эффектом.

Артефакты: `research/patch-one-20261203.initial.summary.json`, `.traces.jsonl`, `research/patch-one-replay-20261203.replay.summary.json`.


## 10. Feedback из модельных траекторий

В cold записано 18 Feedback, все имеют `status=resolved`; открытых и blocking на итог нет. Они содержат не только runner errors, но и пригодные contract-замечания:

- **Feedback 1 / `component_dsl`:** tree-DSL заставляет заводить Literal на каждый разделитель, включая один пробел; record_schema source и required/optional contracts вызывали каскадные ошибки. Это прямое свидетельство раздувания tool payload.
- **Feedback 13 / `diagnostics`:** `validate_draft` возвращал `{kind,name,raw,error}` без failing_path/offset, хотя `execute` давал matched prefix/residual и позволял отличить дефект pattern от лишнего пробела в example.
- **Feedback 14 / `coverage_gap`:** обнаружена отсутствующая hostname+port-bearing комбинация; отдельная ветка добавлена и подтверждена execute.
- **Feedback 17 / `field_contract`:** модель сначала неверно объявила codec-derived captures обязательными вручную, затем сама зафиксировала корректное поведение auto-generated optional RecordSchema. Это не требует нового gate, но требует документации.

По Feedback 13 исправлен `grok_example_issues`: failed positive examples теперь возвращают доступные `failing_path`, `matched_prefix`, `failed_input`, `remaining_input`, `residual` и `trace`, то есть ту же диагностику, что `execute`. Regression подтверждает `failing_path[-1]=COUNT` и `remaining_input="X 12"`.

Feedback 1 остаётся подтверждением того, что обязательные punctuation Literals раздувают первичную grammar; это не объявляется удобным окончательным DSL-контрактом.
