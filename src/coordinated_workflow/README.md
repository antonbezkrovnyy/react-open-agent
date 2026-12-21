# Coordinated Workflow

Опциональная точка входа для **создания combined-правил** по новым RAW/corpus-данным.
Это не production-приёмник потока логов и не пятый агент.

```text
request.json
  → Parser Agent (coordinated controller seam)
  → Normalization Agent
  → Taxonomy Agent
  → rule_orchestration
  → bundle.json + formula.xp + summary.json
```

## Граница текущей реализации

Поддержан RuBackup 603 **onboarding/reuse**: активный parser и normalization profile уже
существуют. Workflow не является универсальным clean-slate генератором. MP external acceptance
остаётся `unavailable` без официального runtime/KB и отдельной vendor проверки.

Три registries не образуют распределённую транзакцию. При ошибке `WorkflowStageError.details`
содержит уже созданные case IDs; runner не откатывает чужие registries и не очищает их схемы.

## Запуск

```powershell
cd src/coordinated_workflow
uv sync
uv run coordinated-workflow path/to/request.json --output-dir tmp/workflow
```

`request.json` имеет закрытую форму:

```json
{
  "rule_id": "rubackup.603.pool_group_deleted",
  "case_id": "ipv4_full_aware_timestamp",
  "raw": "<точная RAW из этого evidence case>",
  "context": {"reference_time": "2026-12-21T00:00:00+00:00"},
  "mp_formula": "<опциональный существующий formula.xp для валидации>",
  "evidence": {"schema_version": 1, "provenance": {}, "cases": []}
}
```

`evidence` обязан быть полным валидным `EvidenceCorpus`; сокращение `provenance`/`cases` выше
показывает только вложенность, не рабочий payload. `case_id` выбирается явно, а `raw` должен
точно совпадать с выбранным case. Workflow не читает case ID из trace и не выбирает latest row.
Опциональный `mp_formula` передаётся всем трём контроллерам как существующий кандидат для
official validation; это рекомендуемый путь onboarding/reuse вместо повторного blind authoring.

Используются существующие `PARSER_DATABASE_URL`, `NORMALIZATION_DATABASE_URL`,
`TAXONOMY_DATABASE_URL` и настройки LLM/embeddings агентов. Workflow не меняет их публичные
target defaults и не запускает standalone parser.

Собственные настройки workflow:

| Env | Default | Назначение |
|---|---|---|
| `COORDINATED_WORKFLOW_OUTPUT_DIR` | `tmp/coordinated_workflow` | Корень run-specific traces/artifacts |
| `COORDINATED_WORKFLOW_NORMALIZATION_CHECKPOINT_INTERVAL` | `10` | Checkpoint interval нормализатора |
| `COORDINATED_WORKFLOW_TAXONOMY_RECURSION_LIMIT` | `140` | Graph recursion limit taxonomy |

На успешном прогоне создаются `bundle.json`, `formula.xp`, `summary.json` и traces внутри
`<output_dir>/<run_id>/`. `summary.json` фиксирует stage IDs и независимые
validation/replay/external statuses.

## Проверки и live-smoke

```powershell
uv run ruff check .
uv run lint-imports
uv run pyright
uv run pytest -q
```

Изолированный live-сценарий (пересоздаёт только `parser_test` и отдельную SQLite taxonomy).
Он явно настраивает существующие official SDK/docs и SearXNG prerequisites; отсутствие установки
является failed preflight, а не успешным MP acceptance:

```powershell
uv run python tmp/smoke_rubackup_agent_payloads.py
```

Unit-тесты подменяют LLM-вызовы, но выполняют настоящие assembly, Native replay, MP static
validation и formula round-trip. Live-smoke дополнительно проверяет реальные agent loops и
пустые feedback-очереди.
