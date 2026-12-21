# Обработка ошибок и разбор траектории parser_agent

Документ описывает, как ошибка проходит от источника до модели/runner и как по JSONL-трассе установить фактическую причину, не догадываясь по одному коду.

## 1. Базовый принцип

Есть четыре разных исхода, которые не надо смешивать:

| Исход | Что означает |
|---|---|
| `ToolMessage.status="success"` | Инструмент технически выполнился |
| `payload.ok=false` | Операция или проверка не прошла |
| `payload.error="code"` | Типизированная причина отказа |
| Исключение | Неожиданный сбой или нарушенный инвариант |

Пример: `validate_draft` может иметь `status="success"`, но `ok=false` с issues. Это не внутренний сбой — проверка успешно нашла ошибки.

## 2. Уровни ошибок

### 2.1. Аргументы инструмента — Pydantic

Примеры: отсутствует обязательный аргумент, неверный enum, malformed ParserDefinition, `parser_id` не начинается с `family`, несовместимый ResearchReport.

```text
LLM tool call
  → StructuredTool args schema
  → ValidationError
  → RegistryTool.invoke
  → ToolMessage(status="error")
```

Модель получает:

```json
{
  "ok": false,
  "error": "invalid_tool_arguments",
  "invalid_parameters": [{
    "parameter": "parsers.0",
    "problem": "Value error, parser_id_family_mismatch:...",
    "received": "..."
  }]
}
```

Файл: `agent/tools.py:RegistryTool.invoke`.

### 2.2. Доменные ошибки

Домен проверяет структурные инварианты без БД/LLM:

- `parser_id_family_mismatch`;
- `contract_source_mismatch`;
- ровно один `$raw` root;
- уникальность имён;
- submitted case имеет submitted response.

Обработка зависит от места:

- args schema → `invalid_tool_arguments`;
- `save_draft` → `engine_error_code` или `invalid_draft`;
- `submit` → `invalid_response`;
- fallback runner → HumanMessage с validation recovery.

### 2.3. Детерминированные ошибки engine

Это обычно результат, а не исключение:

- `no_parser_matched`;
- `multiple_parsers_matched`;
- `composite_mismatch`;
- `ambiguous_parse`;
- `not_applicable`;
- `static_field_mismatch`;
- `missing_required_fields`;
- `invalid_field_type`;
- `capture_collision`.

```text
execute/dispatch/validate
  → dict(ok=false) или dict(error=...)
  → ToolMessage
  → следующий запрос модели
```

Движок не должен падать на обычной несовпадающей строке.

### 2.4. Ожидаемые отказы services

Services возвращают `ok:false` для управляемых ситуаций:

- `stale_draft`;
- `registry_validation_failed`;
- `semantic_index_failed`;
- `case_form_incomplete`;
- `case_already_submitted`;
- `case_draft_changed`;
- `missing_unknown_feedback`;
- `research_schema_mismatch`.

Они содержат recovery и часто details: expected/actual draft, missing fields, dispatch status.

### 2.5. БД и инфраструктура

Ожидаемая конкуренция устраняется до исключения:

- draft/feedback/exchange/embeddings/metadata — PostgreSQL upsert;
- case — `SELECT … FOR UPDATE`;
- case draft race — `case_draft_changed`;
- publish — draft + active metadata `FOR UPDATE` и повторный stale-check.

Транзакции:

```text
repository.flush
  → session_scope
      success → commit
      exception → rollback → raise
```

Неожиданное исключение в agent middleware:

```text
code-like сообщение найдено в ERROR_CATALOG
  → соответствующий код
иначе
  → tool_execution_failed + exception_type
```

Примеры внутренних инвариантов: `draft_version_must_be_zero`, `active_release_metadata_missing`, `active_release_missing`.

### 2.6. Внешние системы

- Web search: `empty_query`, `unsafe_query`, `invalid_limit`, `searxng_unavailable`.
- Semantic search: деградация в `lexical_fallback:<диагноз>`.
- Semantic index при publish: `semantic_index_failed` + rollback.
- LLM: до 5 SDK retries; затем `trace_error` + runner feedback `research_failed` + исключение наружу.

### 2.7. Runner и лимиты

- `agent_model_call_limit`;
- `agent_tool_call_limit`;
- `agent_deadline_exceeded`;
- `repeated_failed_tool_operation`;
- `case_scope_mismatch` при попытке использовать чужой case;
- `case_submit_required` при текстовом финале без submit;
- `invalid_response` при невозможности собрать доменный response в submit.

`agent/loop.py:_handle_tool_result` считает вызов failed, если:

```text
message.status == "error"
или payload.ok == false
или payload.error != null
```

Read-only failure может получить recovery. Повторяющаяся failed mutation после шанса исправить останавливает прогон. Только `submitted=true` с `case_id` текущего наблюдения завершает цикл без дополнительного финального ответа модели; текстовый ParserResponse в обход submit не принимается.

## 3. ERROR_CATALOG и recovery

Каталог: `domain/models/errors.py:ERROR_CATALOG`.

Публичный llm-код должен иметь:

- стабильное имя;
- `meaning`;
- `recovery`;
- `dynamic=True`, если есть суффиксы.

Пример dynamic-кода:

```text
static_field_mismatch:msg_id:expected=106023:actual=None
```

`explain(code)` сначала ищет exact match, затем dynamic prefix.

Почему коды были пропущены: старый `check_error_codes.py` проверял только:

```text
ERROR_CATALOG → наличие кода в тестах/golden
```

Он не проверял обратное направление:

```text
реальные эмитенты в коде → ERROR_CATALOG
```

Двунаправленный контроль встроен в `just error-codes` и `just test`:

1. `agent_core.checks` проверяет catalog code → tests/golden;
2. `scripts/error_coverage.py` проверяет `raise`, `error`-поля, error-return и
   f-string prefixes → catalog;
3. llm-коды обязаны иметь recovery;
4. internal/public коды классифицируются явно;
5. `test_source_emitters_are_catalogued_and_catalog_has_no_duplicates` закрепляет
   это в обычном pytest;
6. Матрица пишется в `tmp/error_coverage.json`.

Ruff, pyright и import-linter эту семантику не проверяют.

## 4. Как читать JSONL-траекторию

Трасса — `TrajectoryRecorder`, append-only JSONL. Обычно это `tmp/*.trace.jsonl`.

### Основные события

| Событие | Что показывает |
|---|---|
| `trace_start` | `trace_id`, case_id, контекст |
| `observation_start` | RAW, полный observation prompt, prompt hashes |
| `step_start` | Начало LLM-цикла |
| `tool_call` | Имя и аргументы вызова, duplicate flag |
| `message` с `message_type="ai"` | Видимый текст модели, tool calls, usage_metadata |
| `message` с `message_type="tool"` | ToolMessage: name, content, status, tool_call_id |
| `trajectory_checkpoint` | Attempt ledger и актуальный `case_status.workspace` |
| `compaction` | Сколько элементов свёрнуто только в model-request |
| `runner_feedback` | Runner создал feedback на invalid response/issue |
| `response_accepted` | ParserResponse принят кодом |
| `case_submitted` | Research пришит к submitted case |
| `research_saved` | ID сохранённого research |
| `trace_error` | Финальное необработанное исключение |

### Порядок разбора инцидента

1. **Проверь `trace_id` и время.** Не смешивай события разных прогонов и не доверяй логу рядом без сверки ID.
2. **Найди AI tool call и соответствующий ToolMessage** по `tool_call_id`.
3. **Проверь аргументы против tool schema**, не против своего предположения.
4. **Различи `status` и payload**: success transport не означает domain success.
5. **Выпиши `error`, `exception_type`, `failure`, `recovery`, `invalid_parameters`.**
6. **Определи уровень**: args → domain → engine → service → storage → external → runner.
7. **Проверь побочные эффекты**: draft ID/status, case status/form, active release, feedback.
8. **Посмотри следующий AI response**: исправила ли модель аргументы/grammar, повторила ли неизменённый вызов.
9. **Проверь compaction**: compacted history не равна полной сохранённой истории.
10. **Проверь финал**: `response_accepted`, `case_submitted`, `research_saved` или `trace_error`.

### Примеры

#### `inspect` → `tool_execution_failed`

Недостаточно сказать «неправильная RAW». Нужны exception type и воспроизведение. Фактической причиной оказался параллельный Alembic `KeyError: 'script'`; serial inspect проходил.

#### `validate_draft` → `ok=false`, `composite_mismatch`

Это domain failure при успешном вызове. Смотри `failure.name`, `failed_input`, `matched_prefix`, `failing_path` и следующий save_draft.

#### `set_case` → `invalid_tool_arguments`

Проверь `invalid_parameters`. В примере `structure.path="pri"` не совпал с `record_schema.source="$raw.pri"`. Это ошибка входного ResearchReport, а не сбой storage.

#### `no_parser_matched`

На стартовом release 0 это ожидаемый dispatch unknown, а не внутренний сбой.

## 5. Чего не делать при анализе

- Не придумывать скрытые reasoning модели: доступны только content, usage_metadata, tool calls и результаты.
- Не считать каждый `error` фатальным: ожидаемые unknown/validation failures — часть workflow.
- Не повторять mutation без изменения аргументов.
- Не нормализовать ошибочные paths/args молча: это скрывает нарушение контракта.
- Не чинить concurrency только prompt-запретом: нужны locks/upsert/optimistic guards.
- Не запускать DB-голодные проверки параллельно: можно получить собственную гонку вместо дефекта кода.
- Не читать ORM-объекты после закрытия session.

## 6. Ingestion outbox

`parser-ingest` хранит RAW в `parser_ingestion_outbox` до terminal outcome.
Статусы: `pending/running/covered/researched/failed/dead_letter`. Dedup — canonical
hash RAW. Worker захватывает `parser_ingestion_worker` advisory lock; stale running
возвращается в `failed`. `failed` имеет `next_retry_at`, после второй попытки —
`dead_letter`. Это не временный exception без сохранения: raw, attempts, response,
error и trace path остаются в outbox.

## 7. Минимальный чеклист после live-прогона

```text
[ ] submitted/response_accepted/research_saved либо trace_error
[ ] все ToolMessage с error/ok=false разобраны
[ ] open feedback проверен и разобран
[ ] draft/case/release согласованы
[ ] verdict выведен кодом
[ ] compaction не уничтожила персистентную историю
[ ] checkpoint workspace соответствует финальному состоянию
[ ] нет повторяющихся failed mutations
```

Для превращения инцидента в typed finding для будущего code-evolution контура —
см. `CODE_EVOLUTION.md`: evidence, confidence и происхождение каждого примера
обязательны. Сам по себе code из трассы ещё не является разрешением на apply.
