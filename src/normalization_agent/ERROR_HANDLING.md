# Обработка ошибок и разбор траектории normalization_agent

Документ фиксирует границу между транспортным результатом инструмента, доменным
отказом и внутренним исключением. Коды ошибок — публичный контракт: их смысл и
recovery находятся в `domain/models/errors.py:ERROR_CATALOG`.

## 1. `ToolMessage.status`, `payload.ok` и `payload.error`

Это три независимых сигнала:

| Сигнал | Что означает |
|---|---|
| `ToolMessage.status="success"` | Вызов инструмента транспортно завершился и его результат сериализован |
| `payload.ok=false` | Доменная операция или проверка не прошла |
| `payload.error="code"` | Типизированная причина отказа; смотри также `recovery` и детали |
| `ToolMessage.status="error"` | Нарушена схема аргументов либо выполнение прервано исключением |

Например, `validate_draft` может вернуть `ToolMessage(status="success")` с
`{"ok": false, "error": "registry_validation_failed", "issues": [...]}`.
Проверка успешно выполнилась и нашла ошибки; это не внутренний сбой инструмента.
Нельзя считать такой результат успешной валидацией только по `status`.

Обратное тоже важно: внутреннее исключение middleware возвращает
`ToolMessage(status="error")`, `ok=false`, обычно
`error="tool_execution_failed"` и `exception_type="RuntimeError"` (или другой
фактический тип). Одновременно middleware сохраняет normalization Capability
Feedback с именем инструмента и диагностикой. Неожиданные Python-исключения не
превращаются механически в новые публичные коды.

### Аргументы инструмента

`RegistryTool.invoke` перехватывает Pydantic `ValidationError` до общего
`ToolNode`. И middleware, и interception используют один компактный формат:

```json
{
  "ok": false,
  "error": "invalid_tool_arguments",
  "invalid_parameters": [{
    "parameter": "field.name",
    "problem": "Input should be a valid string",
    "received": "123"
  }]
}
```

`parameter` — dot-путь из Pydantic `loc`, `problem` — краткое `msg`, а
`received` — `repr`, обрезанный до 500 символов. Полный validation dump и
длинное `Error invoking tool ... with kwargs` модели не нужны. Исправлять надо
аргументы по реальной tool schema, не ослабляя доменную валидацию.

## 2. Validation detail и рабочее состояние

`validate_draft(detail="summary")` по умолчанию возвращает первые 10 issues,
`issues_total`/`issues_truncated`, последний `failure`, счётчики trace и только
последние 12 элементов `failing_path`. Длинные диагностические строки
обрезаются на границе 500 символов. `detail="full"` возвращает полный отчёт.

Summary существует только на tool boundary. `session.last_full_validation`
всегда хранит полный результат; runner и финальные гейты не работают с усечённой
копией.

## 3. Частые коды и поля, которые нельзя путать

### `invalid_work`

Локальная `work` не собирается в `NormalizationSnapshot` на финальном гейте.
Это отказ формы рабочей копии, а не разрешение пропустить валидаторы. Исправь
конкретный кирпич через upsert, затем заново выполни preview и
`validate_draft`, получи новый `state_hash`.

### `invalid_rule_source`

Доменные модели заранее отклоняют неправильные `Rule.source`. Код
`invalid_rule_source:<rule_name>` — защита движка от повреждённых или обошедших
доменную границу данных. Он не означает, что неизвестный sourcekind разрешён.
Исправь source на документированный capture/const/lookup/transform/meta
контракт; не добавляй fallback к `$raw`.

### `state_hash` и `state_hash_mismatch`

`state_hash` — fingerprint содержимого текущей локальной work, а не `draft_id`.
Accepted `NormalizationResponse` обязан содержать точный hash последнего
успешного `validate_draft`. После любого изменения work прежний hash устарел.
`state_hash_mismatch` исправляется новым preview/validate и передачей нового
hash, а не копированием старого значения и не подменой его идентификатором
черновика.

### `case_draft_changed` и параллельный `submit`

`fill_form`, guarded `attach_draft` и `mark_submitted` читают case через
`SELECT … FOR UPDATE`. `expected_draft_id` перепроверяется в той же транзакции:
если другой worker сменил рабочий draft, операция возвращает `case_draft_changed`
с `expected_draft_id`/`actual_draft_id`, а не перезаписывает чужую работу.
Повторный `submit` после первого победителя возвращает `case_already_submitted`.
Это ожидаемые service-отказы с `ok=false`, а не повод повторять mutation без
изменения исходного draft. В case-less batch `set_case`/`case_status`/`submit`
вообще не предоставляются: `case_not_found` нельзя чинить угадыванием id, reasons
возвращаются в `NormalizationResponse` внешнему контроллеру.

### `preview_required`: маркер успеха, не отказ

Upsert может вернуть `{"ok": true, "preview_required": true}`. Здесь
`preview_required` — маркер следующего обязательного шага после успешного
изменения, а не `payload.error`. Следующий шаг — `preview_normalization`, затем
`validate_draft`. Отдельный публичный код `preview_required` описывает попытку
пройти проверку до требуемого preview; по `ok` и имени поля эти ситуации надо
различать.

### `lineage_required` и `missing_lineage`

`EvidenceCase.lineage_required` — булев флаг доказательного кейса. При `true`
каждое normalized-поле этого прогона должно иметь provenance. Это не код ошибки
и не просьба добавить строку `"lineage_required"` в output.

Если обязательное provenance отсутствует, release validation выдаёт issue
`missing_lineage` с parser/field/raw. Исправляются правила и их исполнение так,
чтобы normalized-значение получило lineage; нельзя просто выключить флаг или
удалить проверку. Каталожный код `lineage_required` относится к отдельному
publish-гейту и также не заменяет фактический `missing_lineage` issue.

## 4. Как разбирать JSONL-траекторию

Трасса append-only, обычно `tmp/*.trace.jsonl`. Полезные события:
`trace_start`, `step_start`, `message`, `trajectory_checkpoint`, `compaction`,
`recursion_partial_recovered`, `recursion_stop`, `trace_end`, `trace_summary`.

Порядок разбора:

1. Сверь `trace_id`, прогон и `tool_call_id`; не смешивай соседние запуски.
2. Найди AI tool call и соответствующий ToolMessage, проверь аргументы против
   фактической tool schema.
3. Отдельно выпиши `ToolMessage.status`, `payload.ok`, `payload.error`.
4. Для схемной ошибки смотри `invalid_parameters`; для исключения —
   `exception_type`; для validation summary — `failure`, totals и truncation.
5. Проверь `state_hash`, результат preview, issues и lineage, затем side effects:
   draft/case status, release и Capability Feedback.
6. Посмотри следующий ответ модели: исправлены ли аргументы/work или без изменений
   повторена failed mutation.
7. Учитывай, что compaction сокращает только model-request; сохранённая история и
   трасса остаются полными.
8. Заверши разбор по `trace_end`/`trace_summary` и открытому feedback, а не по
   одному изолированному сообщению об ошибке.

В трассе доступны сериализованные сообщения, видимый content, tool calls,
ToolMessage и usage metadata. **Сырой HTTP request/response LLM и
`reasoning_content` не записываются и не доступны для анализа.** Нельзя
восстанавливать скрытые рассуждения модели по догадке или выдавать предположение
за факт trajectory.

## 5. Контракт изменений

Новый публичный код требует записи в `ERROR_CATALOG`, recovery для LLM-кода и
bare-литерала в тесте. Динамический суффикс требует `dynamic=True` и теста
полной реально эмитированной строки. `explain_error` сначала проверяет exact
match, затем dynamic prefixes и catalogued-сегмент после `rule_name:`; неизвестный
код остаётся `None`, а tool `explain` возвращает `unknown_error_code`.

Не ослабляй схемы, evidence, preview, state_hash или lineage ради устранения
ошибки. `just error-codes` проверяет catalog → tests и AST emitters → catalog;
ruff/pyright сами по себе этот контракт не доказывают.
