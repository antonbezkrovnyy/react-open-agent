# Code Evolution Contour — граница и доказательства

Статус: **этап 1 реализован 2026-12-21**. Tool-less read-only анализатор читает
сохранённые observation traces и open feedback, а контроллер сохраняет typed findings
в PostgreSQL. Изменять исходный код, инструменты, Parser Registry или feedback этот
контур не вправе; auto-apply/auto-merge отсутствуют.

## Граница

Parser Dream обслуживает Parser Registry. Code Evolution Contour формирует findings
об исходном коде, инструментах, prompts, тестах, миграциях и архитектурных правилах,
но текущий входной срез ограничен observation traces и open feedback. Прямого читателя
репозитория у модели нет; file/function разрешены только при наличии evidence.
Он не решает задачи parser grammar или normalization.

Этап 1 — только read-only typed findings. Модель вызывается через `invoke` без tools;
запись собственных analysis tables выполняет детерминированный контроллер.

## Источники доказательств

- `parser_observation_traces`: полные gzip JSONL последних 5 succeeded + 5 failed;
- открытые записи `parser_feedback`, включая входящие для parser;
- `parser_dream_runs` и Dream artifacts остаются отдельным источником со своим retention;
- фактические exceptions, tool failures, duplicates, budgets, feedback details и
  явно доказанные `file:function`.

Анализатор получает traces через runtime/СУБД, не через файловые provenance paths.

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

## Запуск и персистентность

- Автоматический запуск — после каждых 5 новых parser ID из CLI, corpus, ingestion
  и watch. Baseline продвигается только после `succeeded`; failed run повторяется на
  следующем вызове и не сохраняет findings.
- Ручной запуск: `parser-analyze --force`.
- `parser_analysis_runs` хранит входной evidence snapshot, trace/feedback IDs, prompt
  hash, metrics и терминальный статус. `parser_analysis_findings` хранит каждый finding
  отдельной строкой с content-derived `finding_id`.
- Read API: `get_analysis_run`, `list_analysis_runs`, `list_analysis_findings`,
  `get_observation_trace`, `list_observation_traces`.
- Модель не получает tools и не закрывает feedback. Read-only не запрещает контроллеру
  писать в собственные audit-таблицы.

## Будущие, но ещё не реализованные гейты

`worktree → ruff → pyright → import-linter → error coverage → unit/db tests →
live-smoke затронутых агентов → acceptance/replay → code-derived verdict`.

`agent_core` требует проверки всех затронутых потребителей. Полный auto-apply и auto-merge
здесь не описываются как существующая функциональность.
