# Parser Registry tools: фактический контракт

Документ описывает **текущие** семь model-facing tools из `parser_registry.agent.tools` (доступных также через compatibility shim `registry_tools.py`), их side effects и возвращаемые значения. Это не идеализация API: раздел «Проблемы дизайна» фиксирует, где контракт провоцирует лишние вызовы и большие траектории.

## 1. Модель исполнения

Модель исследует одну RAW и предлагает изменения. Детерминированный код исполняет Registry, проверяет Evidence и публикует release.

```text
active release
  → inspect(raw)
  → web_search(обезличенные identifiers, если нужен внешний контекст)
  → execute(raw, parser_id/component_name)
  → save_draft(changes)
  → execute(..., draft_id)
  → validate_draft(draft_id)
  → publish_draft(draft_id)
  → execute на новом active release
```

`feedback` используется отдельно для ограничений и не заменяет ошибку исполнения.

Основные правила:

- RAW — неизменяемые untrusted data;
- Registry состоит из Literal, Atom, Composite и ParserDefinition с Layers;
- draft всегда строится от `base_release`;
- публикуется весь Registry Snapshot как один release;
- старые Stage/snapshots не поддерживаются;
- semantic score только ранжирует candidates и не назначает parser;
- anti-loop `repeated_failed_tool_operation` реализован runner-ом, а не tool.

## 2. Общие формы результатов

Каждый tool response содержит `schema_version: "1.0"`, добавленный типизированной Pydantic-обёрткой без изменения остальных полей. Для краткости это поле опущено в JSON-примерах ниже; остальной envelope зависит от конкретного tool.

| Форма | Где используется |
|---|---|
| `status` | `inspect`, dispatch внутри `execute`: `covered`, `unknown`, `ambiguous` |
| `ok` | `execute`, `save_draft`, `validate_draft`, `publish_draft`, `feedback` |
| `error` | Строковый код ошибки, обычно без отдельного `message/recovery` |
| `captures` | Значения, извлечённые Layers и объединённые ParseResult |
| `fields` | Значения конкретного Layer, включая `$input`, `$body`, `$remainder`, `$span` |
| `residual` | Неразобранный остаток входа |
| `issues` | Машинные нарушения validation с `kind` и дополнительными details |
| `scopes` | Раздельные `architecture`, `execution`, `semantic`, `documentation` verdicts |

Успешный `inspect` не содержит `ok`: наличие parser определяется через `status`. Успешный `execute(parser_id)` возвращает `ok=true`.

## 3. `inspect`

### Назначение

Проверяет RAW через active release и возвращает компактный dispatch либо один полный component.

### Аргументы

| Поле | Тип | Обязательность | Смысл |
|---|---|---|---|
| `raw` | `str` | Да | Одна исходная строка |
| `component_name` | `str \| null` | Нет | `parser_id` или имя Literal/Atom/Composite |

### Обычный вызов

```json
{
  "release": 1,
  "status": "unknown",
  "parser_id": null,
  "captures": {},
  "error": "no_parser_matched",
  "parsers": [],
  "literals": [],
  "atoms": [],
  "composites": [],
  "composite_patterns": {},
  "family_descriptions": {},
  "semantic_search": {
    "mode": "semantic",
    "model": "embedding",
    "candidates": []
  },
  "diagnosis": {}
}
```

`parsers` содержит summaries, а не полные RecordSchema всех parsers:

- `parser_id`, `family`, `description`;
- `applicability`;
- `required_fields`;
- `layers`.

`semantic_search` вызывается только при непокрытии и фильтруется `kinds={"parser"}`, чтобы FieldSpec/Evidence не вытесняли ParserDefinition.

### Targeted вызов

```json
{
  "release": 1,
  "status": "covered",
  "parser_id": "cisco_asa.syslog.acl_deny_106100",
  "captures": {},
  "error": null,
  "component_kind": "composite",
  "component": {
    "name": "BSD_DATETIME",
    "syntax": "tree",
    "pattern": "%{MONTH}%{SPACE}%{DAY}%{SPACE}%{YEAR}%{SPACE}%{TIME}",
    "dependencies": {},
    "description": "...",
    "positive_examples": [],
    "negative_examples": [],
    "id": "..."
  }
}
```

Возвращаются полные pattern/values, examples, dependencies и description. Список `parsers` и библиотека в targeted ответ не включаются.

Если имя отсутствует:

```json
{
  "error": "component_not_found",
  "component_name": "UNKNOWN"
}
```

### Diagnosis при `unknown`

Добавляются:

- `parser_id`, `failed_stage`, `failed_layer`, `error`;
- уже полученные `captures`, `residual`;
- `failing_path`, если tree executor его локализовал;
- полный layer `trace`;
- один полный ParserDefinition с RecordSchema;
- `recovery`, если есть конкретный failing path.

Это позволяет менять последний failed component, а не перебирать весь Registry.

## 3.1. `web_search`

### Назначение

Ищет внешнюю документацию через SearXNG для новой message/product grammar, неизвестного vendor или назначения поля. Не участвует в regex execution и replay.

### Аргументы и результат

- `query`: короткие обезличенные идентификаторы — vendor, product, message ID, field name;
- `limit`: от 1 до 10, по умолчанию 5.

```json
{
  "ok": true,
  "query": "Juniper Junos RT_FLOW_SESSION_DENY",
  "count": 1,
  "results": [{
    "title": "System Log Messages Reference",
    "url": "https://www.juniper.net/...",
    "snippet": "...",
    "engine": "...",
    "score": 1.0
  }]
}
```

`SEARXNG_BASE_URL` по умолчанию `http://127.0.0.1:58080`, `SEARXNG_TIMEOUT_SECONDS` — 15. Опциональный `SEARXNG_API_KEY` передаётся как Bearer token и не попадает в результат.

Полная RAW, newline и IP-адреса в query отклоняются с `unsafe_query`. Сетевой сбой возвращается как `searxng_unavailable` с типом исключения и не означает отсутствие документации. Snippet — навигационный контекст, а не самостоятельное доказательство полной grammar; URL можно сохранить в `FieldSpec.sources` или `Uncertainty.sources`.

## 4. `execute`

### Назначение

Исполняет dispatch, конкретный ParserDefinition или component на active release/draft.

### Аргументы

| Поле | Тип | Смысл |
|---|---|---|
| `raw` | `str` | Вход для исполнения; для Layer payload это может быть подстрока исходной RAW |
| `parser_id` | `str \| null` | Исполнить ParserDefinition |
| `draft_id` | `str \| null` | Использовать draft вместо active release |
| `component_name` | `str \| null` | Исполнить Literal/Atom/Composite |

Выбор операции:

1. `component_name` имеет приоритет и вызывает `execute_grok`;
2. иначе `parser_id` вызывает `execute_parser`;
3. если оба отсутствуют, выполняется `dispatch`;
4. `draft_id` только выбирает Snapshot и не является исполняемой сущностью.

Одновременная передача `component_name` и `parser_id` не отклоняется: побеждает `component_name`. Это недостаток контракта.

### Успешный ParserResult

```json
{
  "ok": true,
  "parser_id": "cisco_asa.syslog.acl_deny_106100",
  "captures": {
    "pri": "132",
    "timestamp": "Feb 12 2023 13:00:30",
    "host": "10.11.200.67"
  },
  "residual": "",
  "error": null,
  "failed_stage": null,
  "failed_layer": null,
  "trace": []
}
```

`trace` содержит LayerResult-записи:

- `stage`, `layer`, `kind`, `mode`, `composite`, `codec`, `source`;
- `input`, `ok`, `captures`, `matched`, `residual`, `error`.

### Неуспешный component/tree result

```json
{
  "ok": false,
  "captures": {},
  "matched": "Feb 12",
  "residual": " unexpected",
  "error": "composite_mismatch",
  "failing_path": ["BSD_DATETIME", "YEAR"],
  "matched_prefix": "Feb 12",
  "failed_input": " unexpected",
  "remaining_input": " unexpected",
  "confidence": "confirmed",
  "trace": []
}
```

Legacy grok может вернуть только общий `no_match` и полный residual. Tree дополнительно возвращает `failing_path`, matched prefix и failed/remaining input.

### Ошибки выбора

- `draft_not_found`;
- `parser_not_found`;
- отсутствие component обычно приводит к ошибке execution, а не к отдельному `component_not_found` в `execute`.

## 5. `save_draft`

### Назначение

Создаёт новый draft или изменяет существующий draft до публикации. Не меняет active release.

### Аргументы

| Поле | Тип | Смысл |
|---|---|---|
| `literals` | `list[Literal]` | Полные определения новых/заменяемых Literals |
| `atoms` | `list[Atom]` | Полные определения Atoms |
| `composites` | `list[Composite]` | Полные определения Composites с явным `syntax` |
| `parsers` | `list[ParserDefinition]` | Полные определения ParserDefinition |
| `family_descriptions` | `dict \| null` | Описания Families |
| `draft_id` | `str \| null` | База для продолжения существующего draft |

По умолчанию база — active release. Компоненты заменяются по стабильному имени, ParserDefinition — по `parser_id`. Переданный объект заменяет соответствующий компонент целиком; это не patch по отдельным полям. При ремонте всегда передаётся последний `draft_id`, чтобы не создавать новую базу и не генерировать весь Registry повторно.

При замене ParserDefinition Evidence объединяется с историей. Content hashes и dependency pins пересчитываются детерминированно. Циклы и неизвестные dependencies отклоняются. Недостижимые компоненты можно сохранить в draft, но publication gate их отклонит.

### Успех

```json
{
  "ok": true,
  "draft_id": "sha256...",
  "status": "draft",
  "base_release": 1
}
```

Повтор одинакового snapshot на той же базе возвращает существующий draft ID. Draft опубликованного release изменить нельзя.

### Ошибки

- `draft_not_found`;
- `published_draft_is_immutable`;
- `invalid_draft` + `message`, например `unknown_dependency:X`, `dependency_cycle:X`, `component_names_must_be_unique`.

`save_draft` не означает, что snapshot прошёл полную validation: `validate_draft` вызывается отдельно.

## 6. `validate_draft`

### Назначение

Проверяет draft без изменения active release.

### Аргументы

- `draft_id: str`;
- `scope: "components" | "release"`, по умолчанию `release`.

`scope="components"` проверяет только dependency identity, taxonomy, descriptions и component examples. Он не требует ParserDefinition и не выполняет unreachable/global dispatch, поэтому probe/dummy parsers не нужны. `scope="release"` выполняет полную проверку перед publish.

### Успешный результат

```json
{
  "ok": true,
  "issues": [],
  "evidence": 1,
  "scopes": {
    "architecture": {
      "ok": true,
      "checks": ["component_taxonomy", "dependencies", "layers", "catch_all", "field_contract"]
    },
    "execution": {
      "ok": true,
      "checks": ["component_examples", "parser_evidence", "global_dispatch"]
    },
    "semantic": {
      "ok": true,
      "checks": ["field_value_types"]
    },
    "documentation": {
      "ok": true,
      "checks": ["required_descriptions"]
    }
  },
  "not_checked": ["independent_golden", "unknown_generalization"]
}
```

### Что реально проверяется

- dependency identity и pins;
- unreachable components;
- descriptions и positive/negative component examples;
- taxonomy Literal/Atom/Composite;
- явный Composite syntax;
- catch-all на Layers;
- ParserDefinition/FieldSpec contract;
- required и conditional captures;
- точные expected values positive Evidence;
- negative Evidence;
- sibling near-miss минимум;
- глобальный dispatch на positive Evidence;
- типы значений, включая реальный timestamp.

Failed positive component examples возвращают не только `{kind,name,raw,error}`, но и доступные `failing_path`, `matched_prefix`, `failed_input`, `remaining_input`, `residual` и `trace`. Это тот же diagnosis, что используется `execute`, поэтому дефект pattern можно отличить от лишнего символа в example без дополнительных guesses.

`ok=true` не доказывает независимую семантику, отсутствие ambiguity на всех возможных RAW или общность на незнакомых строках.

Ошибка `draft_not_found` возвращается в отдельном маленьком envelope без `scopes`.

## 7. `publish_draft`

### Назначение

Повторно проверяет draft, объединяет Evidence history и публикует один release всего Registry.

### Аргумент

`draft_id: str`.

### Успешная публикация

```json
{
  "ok": true,
  "draft_id": "sha256...",
  "version": 2,
  "status": "published",
  "issues": [],
  "evidence": 1763,
  "scopes": {},
  "not_checked": ["independent_golden", "unknown_generalization"],
  "semantic_index": {
    "ok": true,
    "mode": "semantic",
    "model": "embedding",
    "indexed": 62
  }
}
```

Если content уже опубликован, возвращается `status=unchanged` и существующий `version`. Повторная публикация опубликованного draft идемпотентна и возвращает сохранённый report.

### Ошибки

| Ошибка | Смысл | Состояние |
|---|---|---|
| `draft_not_found` | Draft отсутствует | Active release не меняется |
| `stale_draft` | `base_release` устарел | Draft помечается `stale` |
| `registry_validation_failed` | Есть validation issues | Draft `rejected`, release не создаётся |
| `semantic_index_failed` | Обязательная индексация не выполнена | Транзакция откатывается, release не создаётся |

При `PARSER_SEMANTIC_MODE=lexical` явно разрешён offline режим. При обязательном semantic mode `indexed=0` с provider error больше не считается успешной публикацией.

## 8. `feedback`

### Назначение

Сообщает об ограничении, читает открытые записи и закрывает устранённые. Не меняет Parser Registry.

### `report`

Обязательны `category` и `summary`; опциональны `evidence` и `blocking`.

```json
{
  "ok": true,
  "id": 16,
  "blocking": true
}
```

Одинаковые category+summary дедуплицируются, увеличивая `occurrences`.

Ошибка: `category_and_summary_required`.

### `list`

```json
{
  "ok": true,
  "feedback": [
    {
      "id": 16,
      "category": "research_failed",
      "summary": "...",
      "evidence": ["..."],
      "blocking": true,
      "status": "open",
      "occurrences": 1,
      "resolution": null
    }
  ]
}
```

### `resolve`

Требует `feedback_id` и `resolution`.

```json
{
  "ok": true,
  "id": 16
}
```

Ошибки: `feedback_id_and_resolution_required`, `feedback_not_found`.

## 9. Semantic preflight и search

Это не отдельные model tools, но они влияют на `inspect` и corpus.

### Preflight

Перед первым research corpus вызывает `registry_semantic.preflight()`:

```json
{
  "ok": true,
  "mode": "semantic",
  "model": "embedding",
  "dimension": 2560
}
```

При ошибке исследование останавливается с `semantic_preflight_failed`, а не начинает длинную траекторию в degraded mode.

### Search

- индексируются Family, ParserDefinition, Layers, FieldSpec, Literal, Atom, Composite, Evidence и ResearchReport;
- `EMBED_*` из `.env` приоритетнее stale shell-значений;
- `kinds` ограничивает тип результата;
- `mode=semantic` или явный `lexical_fallback:ErrorType`;
- candidates содержат `kind`, `id`, `score`;
- настоящий reranker отсутствует и стадия пропускается;
- replay не создаёт embedding client.

## 10. Типовые execution/validation ошибки

| Код | Значение |
|---|---|
| `no_parser_matched` | Ни один ParserDefinition не подошёл |
| `no_match` | Legacy grok fullmatch не совпал |
| `composite_mismatch` | Tree grammar не совпала |
| `ambiguous_parse` / `ambiguous_probe` | Несколько допустимых разборов |
| `empty_captures` | Parser ничего не извлёк |
| `missing_required_fields:...` | Обязательные captures отсутствуют |
| `capture_collision:...` | Одно имя получило разные значения |
| `static_field_mismatch:...` | Static field отличается от контракта |
| `invalid_field_type:...` | Значение не соответствует integer/ip/hex/timestamp/etc |
| `not_applicable:...` | CaptureCondition не выполнен |
| `resource_limit:...` | Ограничение RAW/parser/tree ресурсов |
| `repeated_failed_tool_operation` | Runner остановил повтор одинаковой failed operation |

## 11. Проблемы текущего дизайна

1. **`save_draft` слишком крупный.** Даже небольшое изменение требует полный component или ParserDefinition с Evidence/RecordSchema. Это увеличивает tokens и риск unintended replacement.
2. **`inspect` всё ещё масштабируется от всего Registry.** RecordSchema убрана из summaries, но возвращаются все parser descriptions/layers и все Composite patterns. На большом Registry снова нужен scoped inspect.
3. **`execute` перегружен.** Dispatch, ParserDefinition и component — три операции с разными result shapes и приоритетом `component_name`. Нужен явный запрет одновременного `parser_id+component_name` или разделение operations.
4. **Результаты неоднородны.** `status` против `ok`, `captures` против `fields`, `failed_stage` против `failed_layer`, component tree против legacy grok. Модели приходится различать много envelopes.
5. **Диагностика зависит от syntax.** Tree даёт failing path, legacy grok — только `no_match`. Поэтому выбор `syntax=grok` напрямую ухудшает repair-контур.
6. **Validation и indexing разделены на две операции.** `validate_draft.ok=true` не гарантирует, что последующий semantic index успешно завершится. `publish_draft` имеет отдельный `semantic_index_failed`.
7. **Semantic index пересобирает список документов целиком.** Content hashes предотвращают повторные vectors неизменных сущностей, но список и поиск existing records всё равно растут с Registry.
8. **Feedback не является recovery-инструкцией.** Он фиксирует ограничение, но не выбирает следующий tool или patch.

## 12. Минимальный целевой контракт

Без нового orchestrator и без сохранения compatibility:

- один `ok` и один structured error: `code/message/recovery/details`;
- явный запрет `parser_id+component_name` в `execute`;
- единый diagnosis shape: `failed_layer`, `failed_layer_index`, `failing_path`, `trace`, `recovery`;
- targeted `component(name)` отдельно от `inspect(raw)`;
- `save_draft` принимает минимальные component changes и показывает получившийся diff;
- validation и semantic indexing имеют один понятный publish verdict, без скрытого второго этапа;
- `inspect` получает scoped candidates вместо полного Registry;
- `status=covered|unknown|ambiguous` остаётся только у dispatch; остальные operations используют `ok`;
- `captures` остаётся результатом ParserResult, `fields` — только LayerResult;
- reranker остаётся optional и отсутствует, пока нет настоящего API.

Текущая реализация уже закрывает correctness gates, но перечисленные различия объясняют часть лишних model calls и почему tools трудно использовать предсказуемо.
