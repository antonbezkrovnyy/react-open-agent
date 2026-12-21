# Задание: перенос механизмов надёжности в normalization_agent

> **Исторический документ / superseded.** Чеклисты сохранены как запись исходного
> плана и намеренно не переотмечаются. Текущее состояние — `AGENTS.md` и код;
> не используй этот файл как невыполненный список работ.

Цель: перенести в normalization_agent проверенные механизмы parser_agent,
сохранив собственные доменные инварианты нормализатора. Не копировать Parser Registry,
Parser Dream или parser-специфичный lifecycle.

## Уже сделано

- Общий AST error coverage в `agent_core.error_coverage`.
- `ERROR_CATALOG` нормализатора дополнен и покрыт emitters.
- `just error-codes` выполняет catalog → tests и AST emitters → catalog.
- Общие compaction/trajectory/dream_trigger/exchange механизмы существуют.

## 1. Обработка ошибок и диагностика

- [ ] Проверить единый `invalid_tool_arguments` с компактными `invalid_parameters`.
- [ ] Добавить `exception_type` во внутренние tool errors.
- [ ] Добавить `detail=summary|full` для больших validation traces.
- [ ] Проверить `explain(code)` и dynamic prefixes для всех public errors.
- [ ] Зафиксировать разницу `ToolMessage.status`, `payload.ok`, `payload.error`.
- [ ] Обновить `ERROR_HANDLING.md` нормализатора примерами `invalid_work`,
  `invalid_rule_source`, `state_hash`, `preview_required`, `lineage_required`.

## 2. Concurrency и persistence

- [ ] Использовать advisory locks для автономных workers.
- [ ] Сериализовать Alembic initialization общим `RLock`.
- [ ] Применять `SELECT … FOR UPDATE` для case/draft state.
- [ ] Заменить `get → INSERT` на atomic upsert.
- [ ] Добавить optimistic guard при смене рабочего draft.
- [ ] Гарантировать одного победителя `submit`.
- [ ] Добавить параллельные regressions: потеря слотов, duplicate insert,
  duplicate submit, concurrent worker.

## 3. Provenance и artifacts

- [ ] В manifest добавить `code_commit`, `worktree_dirty`, `source_snapshot_sha256`,
  prompt/tool-schema hashes и фактические schemas.
- [ ] Хранить run-specific `manifest.json` и JSONL.
- [ ] Хранить artifacts как gzip+base64 с SHA-256 и исходным размером.
- [ ] Retention: последние 5 succeeded + 5 failed/dead_letter/interrupted;
  pinned не удалять. Метаданные runs и файловый архив сохранять.
- [ ] Предоставить read-only API runs/artifacts для следующего агента.
- [ ] Документировать: raw HTTP request и `reasoning_content` недоступны.

## 4. Checkpoint и compaction

- [ ] Включить `fold_calls=True` для больших старых AI tool arguments после
  live-smoke нормализатора.
- [ ] Сократить MEMORY и привести workflow к нормализатору:
  `inspect → preview_normalization → upsert → validate_draft → preview replay →
  save draft контроллером → submit`.
- [ ] В checkpoint добавить детерминированный `case_status.workspace`:
  `parser_id`, `parser_release`, `base_release`, `state_hash`, `verdict`,
  `outstanding`, working/published draft.

## 5. Prompts и examples

- [ ] Разделить стабильный system prompt и короткий observation с RAW/case_id.
- [ ] Добавить минимальные примеры нормализатора:
  - `capture:$.field`, не `$raw`;
  - FieldDefinition и capture mapping;
  - transforms и `source=transform`;
  - `required_when/allowed_when`;
  - `state_hash`;
  - `reuse/extend/new_profile/blocked`;
  - parser metadata: `parser_id`, `family`, `parser_release`.
- [ ] Обновить prompt goldens осознанно и сделать live-smoke.

## 6. Ingestion outbox

- [ ] Сделать persistent outbox для normalization work.
- [ ] Ключ дедупликации: `parser_id + parser_release + raw + normalization context`.
- [ ] Статусы: `pending/running/covered/researched/failed/dead_letter`.
- [ ] Добавить retry/backoff, stale recovery, per-record traces и read-only API.
- [ ] Публикация результата — только контроллером после independent validation,
  не моделью.

## 7. Dream scheduler для нормализатора

- [ ] Использовать существующий `agent_core.DreamTrigger.due`, не Parser Dream.
- [ ] Триггерить по новым normalization profiles и материальным изменениям
  rules/transforms, typed requirements, actionable feedback и времени.
- [ ] Apply только normalization operations: normalize/replay,
  transforms/lookups/profile maintenance, independent golden validation,
  semantic index, localization, cleanup.
- [ ] Baselines продвигать только после успеха; failed/dead_letter/interrupted
  не продвигать. Добавить task-level `next_retry_at` и exponential backoff.

## Не переносить

- ParserDefinition, Literal/Atom/Composite, layers, tree DSL.
- Parser `preview_draft`, `remove_components`, `save_draft`, `publish_draft`.
- Parser verdicts `new_branch/reuse/extend` и parser workspace как есть.
- Cisco corpus и parser-specific captures.
- Автоматическую публикацию модели.
- Прямую передачу `field_type_conflict` нормализатору: он обнаруживает и решает
  семантические различия самостоятельно.
- Code Evolution auto-apply: он остаётся отдельным предложением read-only.

## Приёмка

- [ ] `just test` нормализатора полностью зелёный.
- [ ] `just error-codes`: 0 uncatalogued emitters, 0 duplicate `_spec`.
- [ ] Parallel regressions зелёные.
- [ ] Live-smoke нормализатора: submitted, корректный verdict, пустой feedback,
  полные run-specific traces и checkpoint workspace.
- [ ] Empty-DB replay на независимом корпусе; acceptance не смешивать с
  unknown_generalization.

Правила: не ослаблять валидацию, не поднимать лимиты вместо устранения причины,
не менять verdict моделью, не делать одноразовые prompts под конкретную RAW.
