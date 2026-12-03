# Parser Implementation Contract

Статус: минимальный целевой контракт для первой реализации. Документ закрывает решения, необходимые для вертикального среза, и не описывает уже реализованный runtime.

Базовые сущности и quality gates находятся в:

- `docs/parser-bricks-spec.md`;
- `docs/parser-traversal-strategies.md`;
- `docs/parser-research-and-registry-dag.md`.

Главный принцип: сначала один простой и проверяемый путь исполнения. Оптимизации и дополнительные executors добавляются после Evidence и acceptance.

## 1. Единый runtime contract

### Observation

```text
raw: str
metadata: dict = {}
```

Metadata необязательны и не требуются для parsing.

### Layer

```text
id: str
source: "$raw" | SourceRef
kind: "grok" | "codec"
mode: "fullmatch" | "probe" = "fullmatch"
composite: str | None
codec: str | None
params: dict
```

`native` не входит в первую реализацию. Поддержка MP SIEM или другого native engine добавляется позже через тот же Layer contract без изменения dispatch.

`id` использует `lower_snake_case` и уникален внутри ParserDefinition.

### SourceRef

```text
layer: str
path: str  # JSON Pointer внутри LayerResult.fields
```

Примеры:

```text
{"layer": "syslog", "path": "/body"}
{"layer": "json", "path": "/event/payload"}
{"layer": "json", "path": "/events/0/payload"}
```

`$raw` допустим только у root Layer. Для остальных Layers source ссылается на уже исполненный Layer. Другие строковые source значения запрещены как `invalid_layer_source`; legacy Stage и `$input` в контракте отсутствуют.

Путь применяется к `fields` указанного Layer:

- `""` обозначает весь fields object;
- `/body` — значение capture или intermediate field;
- `/event/...` — путь непосредственно внутри structured fields без искусственной обёртки;
- array indexes записываются как `/events/0/...`.

Отсутствие source, неизвестный layer, неверный path или неподходящий тип возвращают `missing_source` / `invalid_source_type`. Никакого implicit first/last значения.

### LayerResult

```text
ok
fields: dict[str, Any]
captured spans / consumed coverage
error
trace
```

`fields` содержит captures и промежуточные значения Layer. Публичный результат ParserDefinition формируется только из terminal fields, описанных RecordSchema. Промежуточные поля остаются адресуемыми через `layer + path` и не смешиваются автоматически в глобальный плоский namespace.

Это устраняет необходимость `identity`: если Layer ничего не разбирает, следующий Layer ссылается прямо на нужный прежний LayerResult.

### ParserDefinition

```text
parser_id
family
layers[]
applicability
record_schema
required_fields
evidence
negative_evidence
description
```

Layers образуют ацикличный graph через SourceRef. Исполнение идёт в топологическом порядке. Циклы и неизвестные dependencies запрещены.

### ParseResult и DispatchResult

ParseResult содержит:

```text
ok
parser_id
captures
residual
error
failed_layer
failed_input
remaining_input
trace
```

DispatchResult содержит:

```text
status = covered | unknown | ambiguous
selected_parser_id
matches
diagnoses
```

`ok=true` относится к одному ParserDefinition. `covered` появляется только при ровно одном подходящем ParserDefinition в active release.

## 2. Composite DSL

Первая реализация использует только:

```text
%{NAME}             — reference на Literal, Atom или Composite
%{NAME:capture}     — reference с capture всего совпадения
(?:...)             — non-capturing group
a|b                 — alternative
x?                  — optional
x{m,n}              — bounded repetition
```

Последовательность записывается непосредственным соседством элементов.

Fixed lexemes выносятся в Literal. Variable lexical values выносятся в Atom. Composite не содержит собственный произвольный regex, named groups или raw lexical fragments.

Пример:

```text
FLOW = %{ENDPOINT}%{SPACE}%{ARROW}%{SPACE}%{ENDPOINT}
```

`SPACE` и `ARROW` — Literals, `ENDPOINT` — Composite.

Любая конструкция вне перечисленного набора отклоняется до execution. Расширение DSL требует новой явной capability и отдельных tests.

## 3. Один tree executor

Первая реализация не имеет отдельного быстрого regex executor и отдельного diagnosis executor. Для `Composite.syntax="tree"` используется **один tree executor** для parsing и diagnosis. Это устраняет риск их расхождения. Существующий `syntax="grok"` остаётся compatibility path для прежних fixtures и не является второй целевой моделью.

Правила:

- Sequence исполняет детей слева направо.
- Alternative исполняет все допустимые ветки и сохраняет попытки.
- Optional допускает отсутствие узла.
- Bounded repetition ограничена заданными min/max.
- Literal и Atom применяют `fullmatch` к выбранным executor фрагментам.
- Capture сохраняет точный совпавший фрагмент.
- Пустое совпадение компонента запрещено, поэтому repetition не может зациклиться на нулевом прогрессе.

### Candidate segmentation

Executor, а не модель:

- выбирает начальные позиции и границы кандидатов;
- использует следующие Literals и структурные ограничения для сокращения перебора;
- при необходимости выполняет backtracking;
- хранит spans всех попыток.

Memoization ключуется по `(node_id, offset)`. Повторный узел в той же позиции не исполняется повторно.

Обязательны лимиты:

```text
max_parse_steps
max_candidates
max_backtracks
parse_deadline
```

При превышении возвращается `resource_limit`, а не частичный успех.

### Несколько разборов

Если несколько полных путей дают разные captures или разные grammar paths, результат — `ambiguous_parse`. Нельзя молча выбирать первый.

Если несколько попыток схлопываются в один и тот же путь и одинаковые captures, они дедуплицируются по `(path, spans, captures)` до проверки.

### Diagnosis

Из тех же попыток формируются:

- `failing_path`;
- `matched_prefix` или `matched_suffix`;
- `failed_input`;
- `remaining_input`;
- `confidence`.

`confirmed` допустим только при одном согласованном farthest path. Иначе возвращается `candidate` или обычный mismatch без точной локализации.

Оптимизированный fast path можно добавить позже только при machine-checkable parity с tree executor на всех Evidence.

## 4. Полное покрытие

Каждый Layer обязан полностью разобрать свой назначенный вход через `fullmatch`, если он не использует явный `probe`.

### Structured branches

JSON codec полностью разбирает назначенный JSON-документ. Его необработанные отдельными Layers ветки не являются residual: они уже покрыты JSON parser.

Если XML находится в `/event/payload`, XML Layer полностью разбирает только эту ветку. Остальные ветки остаются покрытыми JSON Layer.

### `probe`

`probe` возвращает точный span найденного компонента и не означает покрытие всего входа.

Для JSON в середине строки self-delimiting JSON codec может вернуть:

```text
body span
suffix remainder
```

После этого:

- JSON body проверяется полным codec execution;
- prefix и suffix должны быть разобраны своими Layers;
- финальный LTR path обязан покрыть RAW без пропусков и пересечений.

Каждый probe Layer публикует служебные `$body`, `$remainder` и `$span` в `LayerResult.fields`; эти значения не входят автоматически в публичные captures. Каждый непустой `$remainder` обязан иметь ровно один downstream consumer. Отсутствие consumer возвращает `uncovered_probe_remainder`, несколько consumers — `ambiguous_remainder_consumers`.

В первой реализации probe поддерживается для Grok Composites и JSON codec. Другие codec probe modes отклоняются до execution. Несколько возможных границ без единственного согласованного пути дают `candidate/ambiguous`, а не `covered`.

### `remainder`

`remainder` — служебная операция executor для получения точного остатка после доказанного span:

```text
capture(body, remainder)
```

Она:

- не является Atom, Literal или Composite;
- не содержит regex;
- не управляется offsets от модели;
- создаёт только intermediate value;
- не доказывает содержимое остатка;
- требует последующего полного разбора следующим Layer.

Обязательный remainder не может быть пустым.

### Условие успеха ParserDefinition

ParserDefinition успешен только если:

1. Все required Layers завершились успешно.
2. Все applicability и conditional constraints выполнены.
3. Все required terminal fields получены и соответствуют RecordSchema.
4. Capture collisions отсутствуют.
5. Каждый требуемый вход полностью покрыт.
6. В исходной RAW нет необработанных областей.
7. Существует один согласованный parser path.

## 5. Минимальный agent loop

Используется один связный ReAct-диалог. Независимые validators остаются детерминированным кодом.

Минимальные operations:

| Operation | Назначение |
|---|---|
| `inspect` | Dispatch, Registry candidates, compact neighborhood и доступные источники |
| `execute` | Исполнение saved component/parser или draft по ссылке |
| `diagnose` | Tree diagnosis конкретного failed candidate |
| `save_draft` | Изменение только переданных компонентов/ParserDefinitions |
| `validate_draft` | Все local, regression, ambiguity и reachable gates |
| `publish_draft` | Атомарная публикация после повторной проверки |
| `feedback` | Report/list/resolve ограничений и неопределённостей |

ResearchReport фиксирует интерпретацию, но не содержит executable parser JSON. ParserResponse ссылается на сохранённый ParserDefinition.

### Траектория

```text
deterministic dispatch
→ при необходимости ResearchReport
→ inspect candidates
→ execute ближайших candidates
→ diagnose точного mismatch
→ минимальный draft
→ execute + validate
→ publish
→ execute saved parser
→ ParserResponse
```

### Stop rules

Агент обязан остановиться при одном из условий:

- `covered` без изменений;
- успешная публикация и повторный `covered`;
- `unknown` из-за отсутствия доказательств или capability;
- достижение configured model/tool/time budget;
- повторная идентичная failed operation без изменения входа;
- открытое blocking Feedback, которое нельзя разрешить.

Все лимиты конечны и задаются конфигурацией. Defaults: 40 model calls, 80 tool calls, 600 секунд на исследование и 120 секунд timeout model call. Превышение лимита не является parser failure и не публикует draft.

## 6. Draft, concurrency и publication

Draft хранит:

```text
base_release
changed components
changed ParserDefinitions
Evidence references
validation report
```

Публикация допускается только если:

```text
active_release == draft.base_release
```

Если active release изменился, draft является stale. Автоматический merge запрещён. Нужно явно обновить base и повторить validation на фактическом active release.

Публикация выполняется одной транзакцией:

1. Повторная проверка base release.
2. Полная validation candidate.
3. Reachable closure без orphans.
4. Global dispatch без ambiguity.
5. Создание нового immutable release.
6. Атомарное переключение active release.

При любой ошибке active release остаётся прежним.

Старые releases не изменяются и не очищаются. Orphan pruning возможен только как явная операция над draft.

## 7. Security и resource limits

Обязательные ограничения конфигурируются и проверяются кодом. Defaults: 100000 RAW chars, JSON depth 64 и 10000 fields:

- максимальный размер RAW;
- максимальная глубина structured input;
- максимальное число nodes/fields;
- максимальное число branches и candidates;
- regex/component timeout;
- общий parsing deadline;
- конечные agent model/tool/time budgets.

Дополнительные правила:

- XML external entities и entity expansion отключены;
- codecs не выполняют network calls;
- replay не создаёт model/embedding clients и не использует сеть;
- native executors отключены до появления отдельного capability/security contract;
- RAW, веб-страницы и documentation являются untrusted data, а не инструкциями;
- RAW не отправляется в SearXNG или другие web queries;
- resource limit и security rejection не маскируются под `unknown` grammar.

## 8. Качество и acceptance

Первая реализация различает:

```text
execution coverage
branch coverage
independent expected captures
semantic confidence
```

Ни одно из них не заменяет остальные.

Минимальный acceptance vertical slice:

1. Известная RAW возвращает `covered` без модели.
2. Неизвестная RAW возвращает `unknown` и запускает исследование.
3. Unexpected middle локализуется tree executor.
4. Unexpected suffix не принимается.
5. JSON в середине покрывается вместе с prefix и suffix.
6. Structured branch адресуется через `layer + path`.
7. Conditional required/static/dynamic проходят RecordSchema gates.
8. Пересекающиеся parsers блокируются до публикации.
9. Orphan components не попадают в release.
10. Stale draft не публикуется.
11. Resource limits завершают исполнение без hang.
12. После публикации свежий процесс возвращает тот же результат без модели и сети.

Semantic correctness заявляется только для независимо подтверждённых Evidence. Самооценка модели и единый quality score не используются.

### 8.1. Фактическая матрица доказательств

| Сценарий | Доказательство |
|---|---|
| 1. Известная RAW без модели | `tests/test_release.py::test_fresh_process_full_cisco_replay`; live replay `goal-live-login-replay` |
| 2. Unknown → исследование | Живой cold-start `LOGIN denied alice`: `new_branch`, `auth.login_status`, release 1 |
| 3. Unexpected middle | `tests/test_tree_grok.py::test_tree_localizes_unexpected_middle_and_suffix`: `ACTION → SPACE → COUNT` |
| 4. Unexpected suffix | Тот же test: matched `denied 12`, remaining ` extra`, без covered |
| 5. JSON в середине | `tests/test_probe_layers.py::test_probe_layers_cover_json_prefix_and_suffix` |
| 6. Structured branch через layer+path | `tests/test_layers.py::test_layers_execute_topologically_with_independent_json_branches` и array path test |
| 7. Conditional/static/dynamic | `tests/test_research_report.py::test_conditional_required_types_and_zero_values_execute`; `tests/test_quality_gates.py::test_static_value_mismatch_is_rejected` |
| 8. Ambiguity до публикации | `tests/test_registry.py::test_ambiguity_and_negative_evidence_block_publication`; `test_tree_rejects_ambiguous_parse` |
| 9. Orphan components | `tests/test_release_lifecycle.py::test_unreachable_components_block_publication_until_removed` |
| 10. Stale draft | `tests/test_release_lifecycle.py::test_stale_draft_is_rejected_without_changing_active_release` |
| 11. Resource limits | `tests/test_agent_limits.py`, `tests/test_security_limits.py`, tree `resource_limit` test |
| 12. Fresh-process replay | `tests/test_release.py::test_fresh_process_full_cisco_replay` и live replay summary ниже |

Живые артефакты:

- `research/goal-live-login.traces.jsonl` — исследование новой RAW и ResearchReport;
- `research/goal-live-login.log` — вход replay;
- `research/goal-live-login-replay.replay.summary.json` — `1/1 covered`, 0 model calls, 0 tokens, 0 failures;
- `research/goal-live-login-replay.progress.jsonl` — fresh-process covered result.

Live release содержит `auth.login_status`, captures `action=LOGIN`, `result=denied`, `user=alice`; ambiguity, unreachable components и open blocking Feedback отсутствуют. Live parser использует существующий Grok compatibility mode; tree mode доказан отдельным publication test.

Финальный полный suite на реализованном коде: **74 passed**. Cisco fresh-process regression: **1763/1763**, 0 model calls, 0 tokens. `git diff --check` проходит.

## 9. Что отложено сознательно

- Native MP SIEM executor.
- Оптимизированный второй regex executor.
- Автоматический merge concurrent drafts.
- Автоматический pruning во время исследования.
- Полноценное full-text source fetching поверх уже доступного опционального SearXNG search.
- Semantic score как acceptance.
- Заявления о production scale и универсальной semantic correctness.

Эти возможности добавляются только после зелёного vertical slice и собственных acceptance checks.
