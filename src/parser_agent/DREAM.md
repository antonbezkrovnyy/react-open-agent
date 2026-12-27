# Dream — автономное обслуживание Parser Registry

Dream обслуживает только **реестр**: качество компонентов, evidence, recovery,
compaction, localization и связанную почту. Анализ observation traces/open feedback
и typed findings выполняет отдельный read-only Code Evolution-контур (`CODE_EVOLUTION.md`)
с собственным threshold 5 и таблицами; он не меняет Dream baseline или Registry.

## Режимы

### Review

Дешёвый read-only анализ без LLM:

- duplicate/unused/missing descriptions/type conflicts;
- capture-mutation probes;
- recovery report по переданным evidence;
- typed candidates с доказательствами.

Результат не разрешает менять grammar автоматически.

### Apply

Выполняет только typed maintenance operations:

- recovery известных RAW через обычный parser cycle;
- typed normalization requirements с golden tests; Exchange несёт полный requirement
  payload, поэтому Dream не импортирует storage normalization и не делает backend lookup;
- compaction при `compaction_equivalence`;
- localization с проверкой неизменного execution;
- verification, semantic index, draft cleanup;
- закрытие exchange mail только после всех зелёных гейтов.

Нет автоматической перезаписи Registry по одному LLM candidate. Изменения grammar
идут через `draft → validate → publish` обычного parser-контура.

## Автоматические триггеры

- **Новые parser definitions**: review/apply созревает при `>= 3` новых `parser_id`
  относительно baseline соответствующего режима.
- **Actionable exchange mail**: apply созревает независимо от числа parser.
- **Время**: review/apply созревает при `age >= max_age_seconds`.
- **Force**: явный вызов `maybe_run(force=True)` (например, конец corpus).
- **Watch**: проверка выполняется каждые `interval_seconds` без участия человека.
  PostgreSQL advisory lock (`parser_dream_registry`) не даёт второму worker
  одновременно обслуживать один реестр.
- **Parser feedback**: `parser_feedback` с `blocking=true` или recovered category
  участвует в due-check наравне с exchange; evidence закрывается только после
  зелёных гейтов через `resolved_parser_feedback`.

Baseline хранит `parser_ids` и timestamp отдельно для review/apply. Он продвигается
только после `succeeded`. При failed/dead_letter/interrupted задача не теряется.

Новые parser считаются по `parser_id`, не по номеру release: один release может
создать несколько parser, а другие releases — только менять существующий parser.

## Терминальные статусы

- `succeeded` — все обязательные проверки режима зелёные; для apply
  `application.ok=true`.
- `failed` — исключение или `application.ok=false`; baseline не продвинут.
- `interrupted` — `pending/running` с истёкшим lease при восстановлении scheduler;
  baseline не продвинут.
- `dead_letter` — исчерпаны `max_attempts`; baseline не продвинут. Это честный
  статус конкретного run, а не скрытый успех и не просьба человеку разобраться.

По умолчанию `max_attempts=2` (первая попытка + один retry). Каждая попытка — новый
`dream_run_id` с `options.retry_of`. Повтор исходной задачи разрешается только после
`next_retry_at`: backoff 60 секунд, затем ×2 до 3600. Force обходит backoff.
Open actionable feedback не вызывает apply до наступления `next_retry_at`.

## Траектории и artifacts

Каждый run создаёт:

```text
tmp/dream_runs/<dream_run_id>/
  manifest.json
  dream.trace.jsonl
  analysis.json             # review
  application.json          # apply
  localization.trace.jsonl
  observations/*.trace.jsonl
```

Manifest содержит run id, trigger/mode/status, base release, parser IDs, options,
code commit, `worktree_dirty`, `source_snapshot_sha256`, prompt hashes,
`tool_schema_sha256`, фактический `tools.schema.json`, metrics и путь к главной трассе.

`parser_dream_runs` хранит лёгкий manifest/report всех прогонов.
`parser_dream_artifacts` хранит полные JSONL в `gzip+base64` с SHA-256 и размером
исходника. Доступ для следующего агента — read-only через runtime:

- `get_dream_run(id)`;
- `list_dream_runs(status, limit)`;
- `get_dream_artifact(id, kind)` — decoded content;
- `list_dream_artifacts(id)` — metadata без content.

### Retention: последние 5 + 5

После каждого run из БД удаляются artifacts, кроме:

- последних 5 `succeeded` по `finished_at DESC`;
- последних 5 `failed/dead_letter/interrupted` по `finished_at DESC`;
- любых `options.pinned=true` независимо от возраста.

Run metadata не удаляется. Файловый архив `tmp/dream_runs` не очищается.
Удаляются только старые artifact-пакеты из БД.

## Инструкции для стадий

- Review: typed `DreamRequest`, детерминированные проверки, без Dream-LLM-prompt.
- Recovery: стандартный observation prompt + typed `guidance` с parser_id,
  failed layer/component, expected contract и golden tests.
- Localization: отдельные `LOCALIZATION_SYSTEM_PROMPTS` для `ru/en`; каждый вызов
  записывается в `localization.trace.jsonl` вместе с system/user/model messages.
- Любое apply: code-derived verdict и application.ok, не решение LLM.

## Запуск

### Полный corpus

```powershell
$env:PARSER_TRACE_PATH='tmp/cisco_full.traces.jsonl'
$env:PARSER_DREAM_AUTO='1'
$env:PARSER_DREAM_APPLY_AUTO='1'
$env:PARSER_DREAM_REVIEW_PARSERS='3'
parser-corpus ../../test_data/artifact_cisco_firewall.log --run-name cisco-full
```

После каждого material research scheduler проверяет threshold. В конце corpus
выполняется forced review/apply с corpus evidence. `PARSER_DREAM_AUTO` включает
review; `PARSER_DREAM_APPLY_AUTO` включает также apply. Summary содержит
`parser_ok`, `maintenance_ok`, а общий `ok = parser_ok and maintenance_ok`.

### Автономный watch без corpus

```powershell
parser-dream --target-mode native --watch --apply --interval-seconds 60 --review-parsers 3
```

Watch восстанавливает stale runs как `interrupted`, затем непрерывно проверяет
volume/time/actionable triggers. Остановка — Ctrl+C.

## Граница Dark Factory

Dream может автоматически завершать работу статусами `succeeded`, `failed`,
`dead_letter` или `interrupted`. Он не запрашивает действий человека и не изменяет
код/тулы агента. Предложения по эволюции кода должны проходить отдельный контур —
см. `CODE_EVOLUTION.md` (пока только read-only typed findings).
