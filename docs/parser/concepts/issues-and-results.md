# Issues и результаты

## Зачем эта страница

Научиться читать отчёты валидации и результаты исполнения: что означает
конкретный код, где искать причину и чем `ambiguous` отличается от
`unknown`. Это основной интерфейс диагностики.

## Результат исполнения

`ExecutionResult` возвращает `execute_parser`:

| Поле | Смысл |
|---|---|
| `ok` | Разбор успешен. |
| `status` | `parsed` или `rejected`. |
| `raw` | Исходная строка. |
| `parser_id` | Какой парсер исполнялся. |
| `captures` | Извлечённые поля. |
| `residual` | Непокрытая часть входа. |
| `error` | Код ошибки или `None`. |
| `failed_stage` | Индекс упавшего слоя. |
| `failed_layer` | Идентификатор упавшего слоя. |
| `trace` | Пошаговый след слоёв. |

`failure()` заполняет всё это централизованно, поэтому ошибка всегда имеет
одинаковую форму.

## Результат dispatch

`DispatchResult` — union трёх вариантов:

```text
covered    { status: "covered",    ok: true,  parser_id, result }
ambiguous  { status: "ambiguous",  ok: false, matches, error: "multiple_parsers_matched" }
unknown    { status: "unknown",    ok: false, matches: [], error: "no_parser_matched", diagnosis }
```

`execute_observation` разворачивает это в плоский ответ: `status`
(`parsed`/`rejected`), `dispatch_status`, `captures`, `residual`, `trace`,
`error`, `diagnosis`, `matches`.

## Коды IssueKind

`IssueKind` группирует проблемы по смыслу. Полные значения:
[API reference](../../reference/parser-domain-engine.md).

| Группа | Примеры |
|---|---|
| Архитектура | `architecture`, `structure`, `unreachable_component`, `catch_all`, `invalid_field_source`, `schema_required_mismatch`, `missing_near_miss` |
| Поля и схема | `duplicate_schema_field`, `missing_field_description`, `missing_static_value`, `dynamic_field_has_static_value` |
| Документация | `documentation` |
| Семантика | `semantic` |
| Evidence | `positive_evidence`, `pattern_positive`, `pattern_negative`, `negative_evidence`, `capture_mismatch`, `missing_expected_captures`, `undocumented_captures`, `global_dispatch` |

`Issue` разрешает дополнительные поля: в них кладутся детали вроде `name`,
`raw`, `error`, `failing_path`.

## Отчёт валидации

`validation_report(issues, evidence)` возвращает `ValidationReport`:

```json
{
  "ok": false,
  "issues": [{"kind": "structure", "error": "..."}],
  "evidence": 12,
  "scopes": {
    "architecture": {"ok": false, "checks": ["..."]},
    "execution": {"ok": true, "checks": ["..."]},
    "semantic": {"ok": true, "checks": ["..."]},
    "documentation": {"ok": false, "checks": ["..."]}
  },
  "not_checked": ["independent_golden", "unknown_generalization"]
}
```

`ok` истинно только при полном отсутствии issues. `not_checked` честно
перечисляет то, что детерминированная проверка доказать не может.

## Как читать ошибку

1. Посмотри `kind` и `error`.
2. Если есть `failed_layer`/`failed_stage` — открой `trace` и найди этот слой.
3. Сравни `captures` и `residual` с ожидаемыми.
4. Для `unknown` используй `diagnosis` из dispatch: это самая продвинутая
   неудача среди парсеров.

## Куда дальше

- Как исполняется parser: `parser/workflows/dispatch-execute.md`.
- Как проверяется snapshot: `parser/workflows/build-and-validate.md`.
