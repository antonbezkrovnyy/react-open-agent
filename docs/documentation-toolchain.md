# Документация Parser Registry: источники и обновление

Документ фиксирует текущую модель документации после рефакторинга. Его цель —
поддерживать понятную и проверяемую документацию, а не создавать второй источник истины
в прозе.

## 1. Источник истины

Приоритет:

1. Код `src/parser_registry/` и Pydantic-схемы.
2. Тесты `tests/`, golden JSON `fixtures/characterization/` и replay-фикстуры.
3. ADR и нормативные контракты `docs/`.
4. Generated OpenWiki — только как вспомогательный навигатор с source evidence.

| Документ | Назначение |
|---|---|
| `README.md` | Запуск, проверка, структура и artifact policy |
| `docs/architecture-map.md` | Фактические слои, зависимости и publication flow |
| `docs/core-map.md` | Краткий onboarding и порядок чтения кода |
| `docs/parser-tools-contract.md` | Аргументы, результаты и side effects семи tools |
| `docs/adr/0001-onion-architecture.md` | Архитектурное решение и последствия |
| `CONTRIBUTING.md` | Команды проверки и правила изменений |
| `docs/refactoring-plan.md` | Выполненный план миграции |
| `docs/refactoring-agent-prompt.md` | Исходный сценарий агента для этого плана |

## 2. Что обновлять при изменении

- При смене границ или зависимостей: architecture map, ADR и import contracts.
- При смене моделей или tool responses: `docs/parser-tools-contract.md`, Pydantic-схемы
  и golden JSON.
- При изменении команд или БД: `README.md`, `CONTRIBUTING.md` и Alembic migrations.
- При изменении prompt text: отдельное согласование, hash в trajectory и документация
  контракта. В текущем рефакторинге текст не менялся.
- При появлении новых research-артефактов: не коммитить их. `research/*` игнорируется,
  кроме `research/README.md`.

Generated OpenWiki не редактируется вручную. Обновление выполняется через его
поддерживаемый процесс после проверки конфигурации, прошлых runs и стоимости model calls.
До такого обновления код и тесты остаются авторитетными источниками.

## 3. Проверяемая документация

Перед PR выполняются:

```powershell
uv run ruff check src agent.py registry_*.py grok.py pipeline.py tree_grok.py checkpoint.py trajectory.py validation.py feedback.py corpus.py
uv run pyright
uv run lint-imports
uv run pytest -q -m "not db"
```

С изолированной `parser_test` дополнительно:

```powershell
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
$env:PARSER_SEMANTIC_MODE="lexical"
uv run alembic upgrade head
uv run pytest -q
```

Golden JSON подтверждает runtime/tool responses, replay — поведение корпуса, а wheel
smoke — наличие prompt `.md` и Alembic resources в package.

## 4. Полезные следующие генераторы

Это опциональные улучшения, а не незавершённая часть рефакторинга:

- **Data dictionary** из `model_json_schema()`: поля, constraints, defaults и примеры
  для `domain/models.py` и `domain/tool_results.py`.
- **API reference** через mkdocstrings или pdoc для `engine`, `services` и `agent`.
- **Import/UML diagrams** из кода с проверкой drift в CI.
- **Trace → sequence diagram** из `TrajectoryRecorder`: Runner, Model, Tool, Engine,
  Storage и PostgreSQL.
- **Executable walkthrough** одной RAW: dispatch → diagnosis → layers → validation →
  publication, с assertions в тестах.

Генераторы должны быть детерминированными и проверяться в CI. Они не должны требовать
LLM или сетевые запросы для обычной сборки документации.

## 5. Архивы и local tooling

Historical research, Rust target, `.tmp_logicore*` и проектный `.kimi-code` находятся в
`C:\Users\aa.bezkrovnyy\Downloads\test_agent_artifacts`. Входные тестовые фикстуры
находятся в `fixtures/`, а не в архиве research.

Локальные MCP/OpenWiki настройки не являются обязательными для чтения документации:
все основные руководства доступны непосредственно в `docs/` и `README.md`.
