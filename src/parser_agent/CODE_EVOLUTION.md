# Code Evolution Contour — граница и доказательства

Статус: **предложение следующего контура, не работающая система**. Сейчас никакого
автономного агента анализа/изменения исходного кода нет. Этот документ задаёт его
границу и формат доказательств, но не разрешает изменять код.

## Граница

Parser Dream обслуживает Parser Registry. Code Evolution Contour должен анализировать
только исходный код, инструменты, prompts, тесты, миграции и архитектурные правила.
Он не решает задачи parser grammar или normalization.

Этап 1 — только read-only typed findings. Автоматический apply не реализован.

## Источники доказательств

- `AGENTS.md`, `ERROR_HANDLING.md`, `DREAM.md`, `LESSONS.md`;
- полные JSONL-траектории observations/Dream;
- `parser_dream_runs` и последние 5 succeeded + 5 failed/dead_letter/interrupted
  artifacts (plus pinned);
- error coverage, tests, migrations, acceptance/corpus reports;
- фактические exceptions и `file:function`.

Выводы строятся по возвращённым текстам, tool calls, errors, states и code. Нельзя
выдумывать скрытые reasoning модели или мотивацию.

## Typed Finding

Обязательная форма:

```json
{
  "category": "concurrency | error_contract | architecture | budget | tests | docs",
  "evidence": {
    "trace_ids": ["..."],
    "file": "path/to/file.py",
    "function": "function_name",
    "error": "фактический код/exception",
    "event": "trace event/line или reproduction id"
  },
  "problem": "Подтверждённая первопричина, а не симптом",
  "minimal_change": "Минимальное следующее действие",
  "required_tests": ["Проверка реального эмитента и regression"],
  "affected_packages": ["parser_agent"],
  "confidence": "confirmed | reproduced | suspected | interpretation"
}
```

`confirmed` — есть прямой traceback/result в трассе. `reproduced` — причина повторена
отдельным сценарием. `suspected` — код указывает на риск, но сбой не воспроизведён.
`interpretation` — аналитическое предположение, не факт.

## Пример из реального инцидента (составлен вручную)

Это пример формата, **не вывод существующего второго агента**:

```json
{
  "category": "concurrency",
  "evidence": {
    "trace_ids": ["smoke_agent_readable:L7-L11"],
    "file": "storage/db.py",
    "function": "SessionFactory.ensure_schema",
    "error": "KeyError: 'script'",
    "event": "parallel inspect + case_status reproduction"
  },
  "problem": "Parallel Alembic migrations share process-global proxy `script`; one EnvironmentContext removes it for another",
  "minimal_change": "Serialize schema initialization with RLock",
  "required_tests": [
    "concurrent inspect + case_status on empty DB",
    "migration round-trip"
  ],
  "affected_packages": ["parser_agent"],
  "confidence": "reproduced"
}
```

Происхождение:

1. `tmp/smoke_agent_readable.trace.jsonl`, L7: первый `inspect` вернул
   `tool_execution_failed`; L8: параллельный `case_status` успешен; L10-L11:
   повторный `inspect(raw="")` успешен.
2. Отдельный direct reproduction на пустой БД с параллельными `inspect` и
   `case_status` показал фактический `KeyError: 'script'` в
   `alembic/runtime/environment.py:_remove_proxy`.
3. До исправления `SessionFactory.ensure_schema` вызывал
   `storage/migrations.py:migrate` без синхронизации.
4. Исправление: `_SCHEMA_LOCK = RLock()` в `storage/db.py`; serial repeat успешен.
5. Регрессия: `tests/test_migrations.py:test_ensure_schema_serializes_concurrent_alembic_calls`.

## Правила этапа 1

- Findings не являются разрешением на изменение кода.
- Каждый finding содержит evidence и минимальные required_tests.
- Нельзя ослаблять release validation, поднимать лимиты вместо исправления причины,
  менять verdict моделью или добавлять одноразовый prompt под конкретную RAW.
- Parser/normalization задачи не подменяются код-анализом.
- Предложения apply проходят отдельную оценку на исторических инцидентах до любого
  worktree/auto-merge.

## Будущие, но ещё не реализованные гейты

`worktree → ruff → pyright → import-linter → error coverage → unit/db tests →
live-smoke затронутых агентов → acceptance/replay → code-derived verdict`.

`agent_core` требует проверки всех затронутых потребителей. Полный auto-apply и auto-merge
здесь не описываются как существующая функциональность.
