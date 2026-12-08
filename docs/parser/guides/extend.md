# Как расширять

## Зачем эта страница

Практический маршрут для разработчика: что именно менять и проверять, когда
добавляешь новую сущность в parser agent. Для каждого случая указано, в какой
слой класть код и какой контракт соблюдать.

## Правило №1: слой

Новый код кладётся в **самый нижний слой**, который может его содержать:

```text
domain < engine < storage < services < agent / entrypoints
```

Если нужен доступ к БД из `engine` — это ошибка дизайна, данные передаются
снаружи. Если `services` нужен tool агента — сначала подумай, не является ли
это нейтральной операцией сервиса. Подробнее: [луковичные слои](../architecture/onion-layers.md).

## Новый Literal / Atom / Composite

1. Добавь модель в вызов `build_snapshot(...)` или в `save_draft(...)`:
   `id` вычислится сам через `identified()`.
2. Для Atom используй динамический regex и не вставляй `%{...}`-ссылки.
3. Для Composite явно задай `syntax`: `regex` или `tree`.
4. Для tree-композита допустимы только `%{NAME}`, `(?:...)`, `|`, `?`,
   `{m,n}`.
5. Проверь: `validate_components(snapshot)`.

## Новая ветка parser

1. Собери `ParserDefinition`: DAG слоёв с ровно одним `$raw`-корнем,
   Evidence и negative evidence, полный `record_schema`.
2. `required_fields` обязаны совпадать с required-частью `record_schema`.
3. Сохрани draft, прогони `validate_draft(scope="components")`, затем
   `scope="release"`.
4. Опубликуй через `publish_draft`.

## Новый matcher

1. Добавь модуль в `engine/matchers/`.
2. Маршрутизируй его в `components.execute_component`.
3. Если matcher tree-подобный — расширь AST (`Node`), `PatternParser` и
   `Executor.evaluate`.
4. Добавь сценарий в `parser/workflows/` и проверь лимиты.

## Новый codec

1. Добавь ветку в `engine/pipeline.try_parse`.
2. Расширь `Layer.codec` Literal в `domain/models.py`.
3. Валидируй параметры по белому списку.
4. Помни: `probe`-режим сейчас разрешён только для `json`.

## Новый tool агента

1. Определи `@tool` в `agent/tools.py`.
2. Добавь в `REGISTRY_TOOLS` и `TOOL_RESULT_MODELS`.
3. При необходимости создай подкласс `ToolResult` в
   `domain/tool_results.py`.
4. Опиши контракт в `parser/integrations/services.md` или отдельной странице.
5. Изменение LLM-контракта (имя, аргументы, prompt text) согласуется
   отдельным шагом.

## Новый service

1. Файл в `services/`.
2. Разрешено импортировать `domain`, `engine`, `storage`, `config`; нельзя
   `agent`/`entrypoints`.
3. Если сервис работает с БД, выстави его через `services/runtime.py`.

## Новый repository или migration

1. ORM-модель в `storage/models.py`.
2. Функции с `Session` в отдельном модуле `storage/`.
3. Миграция `migrations/versions/000N_<name>.py` с `revision`,
   `down_revision`, `upgrade()` и `downgrade()`.
4. Фасад в `services/runtime.py`.
5. Проверь round-trip на `parser_test`.

## Новый prompt или entrypoint

- Prompt: Markdown в `agent/prompts/`, регистрация в
  `agent/prompts/__init__.py`; при изменении поведения поднять
  `PROMPT_VERSION` (это ручная константа).
- Entrypoint: модуль в `entrypoints/` с `main()` и `if __name__ ==
  "__main__"`. Console scripts в проекте не регистрируются.

## Чек-лист расширения

```powershell
uv run ruff check src
uv run pyright
uv run lint-imports
uv run pytest -q -m "not db"
uv run pytest -q -m db   # с PARSER_DATABASE_URL на parser_test
uv run mkdocs build --strict
```

## Куда дальше

- Что нельзя ломать: [как поддерживать](maintain.md).
- Точные сигнатуры: [API reference](../../reference/parser-domain-engine.md).
