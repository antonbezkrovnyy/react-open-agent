# Dispatch и исполнение

## Зачем эта страница

Разобраться, что происходит с одной RAW-строкой: как выбирается парсер, как
исполняются слои, как читать trace и почему разбор мог не сработать. Все
примеры ниже получены реальным запуском движка, а не написаны по памяти.

## Как воспроизвести

```python
import json

from parser_registry.domain import Atom, Composite, EvidenceCase, FieldSpec, Layer, Literal, ParserDefinition
from parser_registry.engine import build_snapshot, execute_observation

literal = Literal(name="ACTION", values=["denied", "permitted"], negative_examples=["unknown"], description="Action word")
space = Literal(name="SP", values=[" "], negative_examples=["\t"], description="Single space")
count = Atom(name="COUNT", pattern=r"\d+", positive_examples=["1"], negative_examples=["x"], description="Decimal count")
composite = Composite(
    name="ACTION_COUNT",
    pattern="%{ACTION:action}%{SP}%{COUNT:count}",
    positive_examples=["denied 12"],
    negative_examples=["denied x"],
    description="Action followed by count",
)
parser = ParserDefinition(
    parser_id="demo.event",
    family="demo",
    layers=[Layer(id="root", source="$raw", composite="ACTION_COUNT")],
    required_fields=["action", "count"],
    record_schema=[FieldSpec(name="action", source="$.action"), FieldSpec(name="count", source="$.count", type="integer")],
    evidence=[EvidenceCase(raw="denied 12", expected={"action": "denied", "count": "12"})],
    negative_evidence=["permitted 3"],
)
snapshot = build_snapshot(literals=[literal, space], atoms=[count], composites=[composite], parsers=[parser])

print(json.dumps(execute_observation(snapshot, "denied 12"), ensure_ascii=False, indent=2))
print(json.dumps(execute_observation(snapshot, "denied x"), ensure_ascii=False, indent=2))
```

## Исход 1: covered

`execute_observation(snapshot, "denied 12")` возвращает (сокращённо):

```json
{
  "status": "parsed",
  "dispatch_status": "covered",
  "ok": true,
  "raw": "denied 12",
  "parser_id": "demo.event",
  "result": {
    "ok": true,
    "status": "parsed",
    "raw": "denied 12",
    "parser_id": "demo.event",
    "captures": {"action": "denied", "count": "12"},
    "residual": "",
    "error": null,
    "failed_stage": null,
    "failed_layer": null,
    "trace": [
      {
        "stage": 0,
        "layer": "root",
        "kind": "pattern",
        "mode": "fullmatch",
        "composite": "ACTION_COUNT",
        "codec": null,
        "source": "$raw",
        "input": "denied 12",
        "ok": true,
        "captures": {"action": "denied", "count": "12"},
        "matched": "denied 12",
        "residual": "",
        "error": null
      }
    ]
  },
  "captures": {"action": "denied", "count": "12"},
  "residual": "",
  "trace": ["...тот же trace..."],
  "error": null
}
```

Что здесь важно:

- `status` — итог для вызывающего (`parsed`/`rejected`), а
  `dispatch_status` — решение выбора парсера (`covered`/`ambiguous`/`unknown`).
  Это разные вещи, и их легко перепутать.
- `result` и `captures`/`trace` на верхнем уровне дублируют друг друга:
  `execute_observation` «расплющивает» вложенный результат, чтобы потребителю
  не приходилось лезть на два уровня вглубь.
- `count` имеет тип `integer` в `FieldSpec`, но capture приходит строкой
  `"12"`: парсер извлекает текст, приведение типов — задача потребителя.
- `error`, `failed_stage`, `failed_layer` равны `null` только при успехе.

## Исход 2: unknown

`execute_observation(snapshot, "denied x")`:

```json
{
  "status": "rejected",
  "dispatch_status": "unknown",
  "ok": false,
  "raw": "denied x",
  "parser_id": null,
  "captures": {},
  "residual": "denied x",
  "trace": [],
  "error": "no_parser_matched",
  "diagnosis": {
    "ok": false,
    "status": "rejected",
    "raw": "denied x",
    "parser_id": "demo.event",
    "captures": {},
    "residual": "denied x",
    "error": "no_match; pattern должен совпасть со всем входом слоя",
    "failed_stage": 0,
    "failed_layer": "root",
    "trace": ["...тот же шаг слоя с ok=false..."]
  },
  "matches": []
}
```

Как это читать:

1. `error="no_parser_matched"` — ни один парсер не разобрал строку.
2. `diagnosis` — **лучшая** из неудачных попыток, а не обязательно единственная.
   Выбирается попытка с максимальным `failed_stage`; при равенстве — первая.
3. `failed_layer="root"` и `failed_stage=0` говорят, что сломался первый слой.
4. `residual="denied x"` означает, что слой не покрыл ничего целиком:
   `fullmatch` требует совпадения со всем входом.
5. `trace` внутри diagnosis содержит вход и ошибку каждого слоя.

## Исход 3: ambiguous

Если добавить второй парсер с тем же слоем и другим `parser_id`:

```python
snapshot = build_snapshot(..., parsers=[make_parser("demo.event"), make_parser("demo.event_copy")])
```

```json
{
  "dispatch_status": "ambiguous",
  "ok": false,
  "error": "multiple_parsers_matched",
  "parser_id": null
}
```

`matches` содержит оба парсера: `['demo.event', 'demo.event_copy']`. Система
сознательно **не берёт первый попавшийся match**: неоднозначность требует
исправления applicability или грамматики.

## Алгоритм dispatch

```mermaid
flowchart TD
  A[dispatch(snapshot, raw)] --> B{есть в кэше?}
  B -->|да| C[deepcopy результата]
  B -->|нет| D[для каждого parser: execute_parser]
  D --> E{сколько ok?}
  E -->|1| F[covered + result]
  E -->|>1| G[ambiguous + matches]
  E -->|0| H[unknown + diagnosis]
  F --> I[сохранить в кэш]
  G --> I
  H --> I
  I --> C
```

Детали:

- Ключ кэша: `(content_hash снимка, raw, PARSER_MAX_RAW_CHARS)`. Версия
  релиза в ключ **не входит** — важен только контент.
- Content hash снимка кэшируется по `id(snapshot)` с проверкой идентичности
  объекта. Поэтому мутация снимка на месте не инвалидирует кэш; после
  изменений нужен новый объект или `clear_dispatch_cache()`.
- Наружу результат отдаётся через `deepcopy`, чтобы вызывающий не мог
  испортить закэшированный объект.
- `PARSER_MAX_RAW_CHARS` входит в ключ, потому что от него зависит исход
  исполнения.

## Алгоритм execute_parser

```mermaid
flowchart TD
  A[RAW] --> B{длина <= лимита?}
  B -->|нет| R1[resource_limit:max_raw_chars]
  B -->|да| C[ordered_layers]
  C --> D[следующий слой]
  D --> E[layer_input: $raw или SourceRef]
  E -->|ошибка| R2[failure: invalid_source / missing_source_path]
  E --> F{kind/mode}
  F -->|pattern| G[execute_component]
  F -->|codec| H[try_parse]
  F -->|probe json| I[probe_json]
  G --> J[trace + merge_captures]
  H --> J
  I --> J
  J -->|не ok| R3[failure: failed_stage/failed_layer]
  J -->|ok| K{есть ещё слои?}
  K -->|да| D
  K -->|нет| L[проверки: probe coverage, captures, applicability, поля]
  L -->|ошибка| R4[failure]
  L -->|ok| M[parsed]
```

Проверки после слоёв выполняются в таком порядке:

1. Остаток probe-слоя покрыт ровно одним следующим слоем.
2. `captures` не пусты.
3. `applicability` (`present`, `equals`, `one_of`).
4. Static-поля совпадают с `FieldSpec.value`.
5. Типы полей (`field_type_error`).
6. `allowed_when` и `required_when`.
7. Все `required_fields` присутствуют.

## Как читать trace

| Поле шага | Смысл |
|---|---|
| `stage` | Порядковый номер слоя после топологической сортировки. |
| `layer` | `Layer.id`. |
| `kind` | `pattern` или `codec`. |
| `mode` | `fullmatch` или `probe`. |
| `composite` / `codec` | Что именно исполнялось. |
| `source` | `$raw` или JSON-представление `SourceRef`. |
| `input` | Строка, поданная на вход слою. |
| `ok` | Успех слоя. |
| `captures` | Что слой извлёк. |
| `matched` / `residual` | Покрытая и непокрытая части входа. |
| `error` | Ошибка слоя. |

Полезная привычка: ищи первый слой с `ok=false`; всё, что после него, не
исполнялось.

## Дерево диагностики

```text
error
├── no_parser_matched
│   ├── diagnosis.failed_stage = 0, error no_match
│   │   ├── pattern не совпадает с RAW  → проверь атомы/литералы и порядок
│   │   └── regex слишком строгий       → ослабь pattern, добавь ветку
│   ├── missing_required_fields:<name> → capture не извлекается или переименован
│   ├── invalid_field_type:<name>      → тип в record_schema не совпал со значением
│   └── not_applicable:<field>         → applicability отсекает валидный разбор
├── multiple_parsers_matched
│   └── пересекаются applicability или слишком общие парсеры → сузь условия
└── parsed
    └── residual непустой? → слой в probe-режиме или codec не покрыл вход
```

## Ошибки и что они значат

| Ошибка | Причина | Куда смотреть |
|---|---|---|
| `no_parser_matched` | Ни один parser не подошёл | `diagnosis`, `trace` |
| `multiple_parsers_matched` | Несколько parser'ов разобрали RAW | `matches[*].parser_id`, applicability |
| `missing_required_fields:<name>` | Нет обязательного capture | `record_schema`, `required_fields` |
| `capture_collision:<name>` | Два слоя дали разные значения одного имени | `trace` |
| `uncovered_probe_remainder:<layer>` | Остаток probe никто не прочитал | Слои после probe |
| `ambiguous_remainder_consumers:<layer>` | Остаток probe читают несколько слоёв | `source` следующих слоёв |
| `invalid_field_type:<name>` | Тип capture не совпал с `FieldSpec.type` | `record_schema` |
| `resource_limit:max_raw_chars` | RAW длиннее лимита | `PARSER_MAX_RAW_CHARS` |

## Куда дальше

- Как собирается snapshot перед исполнением:
  [сборка и валидация](build-and-validate.md).
- Как читать отчёты и коды issue:
  [issues и результаты](../concepts/issues-and-results.md).
- Точные сигнатуры: [API reference](../../reference/parser-domain-engine.md).
