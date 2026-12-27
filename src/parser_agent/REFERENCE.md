# Parser Agent — технический reference

## CodecLayer

`CodecLayer` поля: `id`, `kind="codec"`, `codec`, `source`, `params`, `mode`.
У parser ровно один root `source="$raw"`; остальные слои используют
`SourceRef(layer,path)`, где `path` — JSON Pointer в `LayerResult.fields` родителя.
DAG обязателен, циклы запрещены. `fullmatch` требует полного совпадения, `probe` —
диагностический режим с отдельными coverage-правилами.

### JSON

Допустимые `params`:

- `max_depth:int >= 1`, default 64;
- `max_fields:int >= 1`, default 10000.

JSON root должен быть object. Ключи с `$` запрещены: они конфликтуют со служебными
`$input/$body/$remainder/$span`.

### CEF

`params={}` — параметры не поддерживаются. Вход: `CEF:<version>` + 6 header fields +
extension. Заголовок содержит `device_vendor`, `device_product`, `device_version`,
`signature_id`, `name`, `severity`.

### CSV

Допустимые `params`:

- `delimiter`, `quotechar`, `escapechar`, `doublequote`, `skipinitialspace`, `strict`;
- `label_separator`, `positional_prefix`, `positional_names`, `field_names`;
- `strip_keys`, `strip_values`, `allow_positionals`, `allow_empty_keys`,
  `allow_empty_fields`, `expected_columns`, `duplicate_policy`.

`duplicate_policy`: `error` (default), `first`, `last`.

### KV

Допустимые `params`:

- `pair_separator`, `key_value_separator`, `quotechar`, `escapechar`, `doublequote`;
- `skipinitialspace`, `strict`, `positional_prefix`, `positional_names`;
- `strip_keys`, `strip_values`, `allow_positionals`, `allow_empty_keys`,
  `allow_empty_values`, `expected_pairs`, `duplicate_policy`.

`duplicate_policy`: `error` (default), `first`, `last`.

## Fields и applicability

- `FieldSpec.source`: `$raw`, `$raw.<capture>` или `$.<capture>`.
- Static field: `category=static`, обязательны `value` и capture source.
- Dynamic field: `category=dynamic`, `value=null`.
- `required_fields` = обязательная часть `record_schema`.
- `required_when`: поле обязательно при совпадении указанных captures.
- `allowed_when`: поле разрешено только при совпадении указанных captures.
- `CaptureCondition`: `equals`, `one_of` или `present`; читает captures, а не RAW.
- `0` и `false` — значения, а не отсутствие поля.
- `EvidenceCase.expected={}` выводится кодом. Позитивная evidence на разных RAW
  append-only; на той же RAW текущий case заменяет прежний expected. `negative_evidence`
  — replacement-set текущей версии, старые негативы из истории не наследуются.

`IssueKind` — тип validation issue, не обязан совпадать с `error`. `error` — строка
публичного operational failure. `covered/parsed/open/submitted` — статусы, не ошибки.

## ToolResult и ToolMessage

`domain/models/tool_results.py:ToolResult` — маркерная обёртка
`schema_version="1.0"` с `extra="allow"`, а не закрытая per-tool схема.

- `ToolMessage.status="success"` — техническое выполнение инструмента.
- `payload.ok=false` — ожидаемый domain/service failure.
- `payload.error` — код из `ERROR_CATALOG`, если он публичный.
- Исключение middleware — `tool_execution_failed` + `exception_type`, если нет
  более конкретного кода.

Общий контракт результата: `ok`, `error`, `recovery` и дополнительные details.
Полные payload-структуры остаются специфичными для каждого инструмента.

## Trajectory provenance

Dream manifest содержит `code_commit`, `worktree_dirty`, `source_snapshot_sha256`,
`system_prompt_sha256`, `observation_template_sha256`, `tool_schema_sha256` и
`tools.schema.json` с фактическими схемами.

Обычная trajectory не содержит raw HTTP request и `reasoning_content`. Видимые
`content`, tool calls, usage_metadata и tool results — не скрытые рассуждения модели.
После close полный observation JSONL сохраняется в `parser_observation_traces`
(`gzip+base64`, SHA-256), retention — последние 5 succeeded + 5 failed. JSONL path —
только provenance; read-only анализатор читает содержимое из СУБД.

## Trace Analysis runbook

- Автозапуск после каждых 5 новых parser ID из CLI/corpus/ingestion/watch.
- `parser-analyze --force` — ручной запуск независимо от threshold.
- Вход: сохранённые traces + open parser feedback. Модель не получает tools.
- `parser_analysis_runs` хранит status, evidence snapshot и metrics; каждый typed finding
  отдельно хранится в `parser_analysis_findings`.
- Baseline продвигается только после `succeeded`; unknown evidence и невалидный response
  дают `failed` без findings и без baseline advance.
- Read API: `get_analysis_run`, `list_analysis_runs`, `list_analysis_findings`,
  `get_observation_trace`, `list_observation_traces`.

## Corpus runbook

```powershell
parser-corpus <file> --target-mode native|mp --run-name NAME [--start-line N] [--end-line N] [--reset-progress]
```

Progress: `tmp/NAME.progress.jsonl`. Summaries: `NAME.initial.summary.json` или
`NAME.replay.summary.json`. `PARSER_TRACE_PATH` задаёт append-only JSONL всех
observations. `parser_ok` и `maintenance_ok` независимы; общий `ok` — их конъюнкция.
В `--target-mode mp` используется отдельный `entrypoints/mp_corpus.py`: RAW проходит только через
validated XP formulas и official `rcc/normalizer-cli`; Native Registry/releases/Dream не вызываются.
Unknown строки идут в XP-only research, затем повторный полный official replay. Replay исполняется
порциями до 100 RAW: каждая formula компилируется один раз на порцию, official streaming batch возвращает
независимый verdict для каждой RAW; после новой formula повторяются только unknown текущей порции.
Финальный проход заново проверяет весь выбранный corpus всеми formulas. Parser владеет только `TEXT`,
captures, `msgid` и проекцию `time` из захваченного timestamp без timezone conversion; остальные assignments
относятся к Normalization/Taxonomy. Revisions проверяются newest-first с fallback к старой рабочей revision;
несколько разных parser IDs, нормализовавших RAW, — `ambiguous`.

## Dream runbook

- Review каждые `PARSER_DREAM_REVIEW_PARSERS=3` новых parser_id.
- `PARSER_DREAM_AUTO=1` — scheduled review.
- `PARSER_DREAM_APPLY_AUTO=1` — также apply.
- `parser-dream --target-mode native --watch --apply --interval-seconds 60 --review-parsers 3` —
  автономный worker. PostgreSQL advisory lock и baselines разделены по target mode.
- `dead_letter` — статус конкретного run. Повтор задачи разрешается только после
  `next_retry_at`; backoff начинается с 60 секунд и удваивается до 3600.
- `interrupted` восстанавливается при запуске watch по lease expiry.

См. `DREAM.md` для статусов и retention 5+5.

## Authoring ingestion и HTTP API

```powershell
# enqueue + одна обработка
parser-ingest --target-mode native "<RAW>"

# persistent worker
parser-ingest --target-mode native --watch --interval-seconds 5 --limit 100

# HTTP: режим фиксирован при старте процесса через PARSER_TARGET_MODE
parser-api
```

`parser_ingestion_outbox` дедуплирует identity v2 из `(target_mode, raw)`; workers разных
режимов используют разные advisory locks и не читают чужую очередь. Статусы:
`pending/running/covered/researched/failed/dead_letter`. `failed` имеет
`next_retry_at`; после второй неуспешной попытки — `dead_letter`.
Stale `running` возвращается в `failed`. Python read API: `get_ingestion`, `list_ingestion`.

HTTP endpoints: `POST /v1/observations`, `GET /v1/observations/{id}`, `GET /v1/registry/summary`,
`GET /v1/config` и health checks. Это вход для parser research/replay, не высокопроизводительный
production log data plane. Полный env/default reference — `SETTINGS.md`.

## Миграции и ресурсы

- `uv run alembic upgrade head` после backup; downgrade идёт по цепочке 0009→…→0001.
- `parser_test` волатилен и пересоздаётся smoke/tests; постоянные acceptance-артефакты
  хранятся в `tmp/`.
- На 16-ГБ хосте использовать `pytest -n 2`, а не `-n auto`.
- Acceptance на одной RAW, replay активного parser и полный empty-DB corpus research
  — разные уровни проверки, а не доказательство unknown_generalization.

## Error coverage

`just error-codes` проверяет `ERROR_CATALOG ↔ tests` и AST emitters → catalog для
parser_agent и normalization_agent. Общий сканер — `agent_core.error_coverage`.
