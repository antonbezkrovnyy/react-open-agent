# Промпт на реализацию переноса механизмов надёжности

> **Исторический документ / superseded.** Первоначальный план переноса завершён;
> это не текущий backlog. Актуальные контракты и долги читай только в `AGENTS.md`
> и документации пакетов. Не выполняй повторно устаревшие чеклисты ниже.

Ты работаешь в монорепозитории с `parser_agent`, `normalization_agent` и
`agent_core`. Твоя задача — реализовать `PORTING_TASKS.md` для
`normalization_agent`, сохранив его архитектуру и доменные инварианты.

## Сначала прочитай

- Корневой `AGENTS.md`.
- `src/normalization_agent/AGENTS.md`.
- `src/normalization_agent/src/normalization_agent/**/AGENTS.md` по месту изменений.
- `src/normalization_agent/PORTING_TASKS.md`.
- `src/parser_agent/REFERENCE.md`, `DREAM.md`, `ERROR_HANDLING.md` и
  `CODE_EVOLUTION.md`.
- `src/agent_core/AGENTS.md`.

Перед изменением чужого пакета сначала прочитай его инструкции. Не переноси
Parser Registry, Parser Dream, parser-specific prompts или parser lifecycle.

## Жёсткие ограничения

- Вердикты только доменные: `reuse / extend / new_profile / blocked`; их выводит
  код, не модель.
- Публикация результата — только контроллером после независимой валидации,
  никогда моделью.
- `$raw` запрещён: используй capture JSON Pointer.
- Parser metadata ограничен `parser_id`, `family`, `parser_release`.
- Не ослабляй валидацию, не повышай лимиты вместо устранения причины, не делай
  одноразовых prompts под конкретную RAW.
- Изменения `agent_core` должны быть без доменных зависимостей и проверены обоими
  потребителями.
- Публичный error = запись в соответствующий `ERROR_CATALOG` + recovery +
  bare-литерал в тесте. Динамический суффикс = `dynamic=True`.
- Новые таблицы/миграции — только с реальным потребителем и round-trip миграцией.
- Не смешивай DB-голодные прогоны: `parser_test` не должен сбрасываться параллельно.
- Не выдумывай скрытые reasoning модели. Используй только traces, tool calls,
  видимые errors и фактическое состояние.

## Порядок реализации

### Этап 1. Ошибки и диагностика

- Унифицируй `invalid_tool_arguments` с компактными `invalid_parameters`.
- Добавь `exception_type` внутренним tool errors.
- Добавь `detail=summary|full` для больших validation traces.
- Проверь `explain(code)` и dynamic prefixes.
- Обнови документацию уровней ошибок и разбора траектории.

### Этап 2. Concurrency и persistence

- Добавь advisory locks для workers.
- Сериализуй Alembic initialization `RLock`.
- Используй `SELECT … FOR UPDATE` для case/draft state.
- Замени `get → INSERT` на atomic upsert.
- Добавь optimistic guard при смене рабочего draft.
- Гарантируй одного победителя `submit`.
- Напиши параллельные regressions до исправления и после него.

### Этап 3. Provenance, artifacts, checkpoint

- В manifest добавь `code_commit`, `worktree_dirty`, `source_snapshot_sha256`,
  prompt/tool-schema hashes и фактические schemas.
- Хранить run-specific `manifest.json` и JSONL.
- Artifacts: gzip+base64, SHA-256, исходный размер.
- Retention: последние 5 succeeded + 5 failed/dead_letter/interrupted, pinned не
  удалять. Run metadata и файловый архив сохранять.
- Дай read-only API runs/artifacts.
- Включи `fold_calls=True` только после live-smoke нормализатора.
- Checkpoint: короткий MEMORY, workflow нормализатора и
  `case_status.workspace` с `parser_id`, `parser_release`, `base_release`,
  `state_hash`, `verdict`, `outstanding`, working/published draft.

### Этап 4. Prompts

- Раздели стабильный system prompt и короткий observation с RAW/case_id.
- Добавь примеры `capture:$.field`, FieldDefinition, capture mapping, transforms,
  `required_when/allowed_when`, `state_hash`, verdicts и parser metadata.
- Обнови prompt goldens осознанно и сделай live-smoke.

### Этап 5. Ingestion outbox

- Persistent outbox для normalization work.
- Ключ дедупликации: `parser_id + parser_release + raw + normalization context`.
- Статусы: `pending/running/covered/researched/failed/dead_letter`.
- Retry/backoff, stale recovery, per-record traces и read-only API.
- Публикация только контроллером после independent validation.

### Этап 6. Dream scheduler

- Используй существующий `agent_core.DreamTrigger.due`.
- Триггеры: новые normalization profiles, материальные rules/transforms,
  typed requirements, actionable feedback, время.
- Apply только normalization operations: normalize/replay,
  transforms/lookups/profile maintenance, independent golden validation,
  semantic index, localization, cleanup.
- Baselines только после успеха; failed/dead_letter/interrupted не продвигать.
- Добавь task-level `next_retry_at` и exponential backoff.

## Что нельзя делать

- Не копировать ParserDefinition, Literal/Atom/Composite, layers, tree DSL.
- Не добавлять parser `preview_draft`, `remove_components`, `save_draft`,
  `publish_draft`.
- Не переносить parser verdicts `new_branch/reuse/extend` и parser workspace.
- Не переносить Cisco corpus и parser-specific captures.
- Не передавать `field_type_conflict` нормализатору: он сам обнаруживает и решает
  семантические различия.
- Не реализовывать Code Evolution auto-apply: он остаётся отдельным read-only
  предложением.

## Обязательные проверки по мере работы

- `uv run ruff check .`
- `uv run pyright`
- `uv run lint-imports`
- `just error-codes` — 0 uncatalogued emitters, 0 duplicate `_spec`.
- `just test-fast` для быстрых итераций.
- `just test` перед коммитом.
- `pytest -m db -n 2` для DB-слоя; другие DB-прогоны не параллелить.
- Live-smoke нормализатора после изменений цикла/prompts/ядра: submitted,
  корректный verdict, пустой feedback, полные traces и checkpoint workspace.
- Acceptance replay на пустой БД; не выдавать его за unknown_generalization.

## Формат завершения

Сделай атомарные коммиты по областям с плотной темой в нижнем регистре и телом:
что изменено, зачем и что реально прогнано. В конце сообщи:

1. Изменённые файлы и поведенческие контракты.
2. Результаты всех проверок.
3. Live-smoke/acceptance результаты и путь к трассам.
4. Оставшиеся ограничения и что не перенесено намеренно.
