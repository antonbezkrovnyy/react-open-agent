# Разработка Parser Registry

## Окружение

Требуются Python 3.14, `uv`, PostgreSQL и Docker Compose. Команды выполняются из
корня репозитория в PowerShell:

```powershell
docker compose up -d postgres
uv sync
```

Не коммитьте `.env`, credentials, generated OpenWiki и research-артефакты.

## Проверка

Быстрый набор без PostgreSQL:

```powershell
uv run pytest -q -m "not db"
uv run ruff check src
uv run pyright
uv run lint-imports
uv run pre-commit validate-config
```

Интеграционный набор использует только `parser_test`:

```powershell
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
$env:PARSER_SEMANTIC_MODE="lexical"
uv run alembic upgrade head
uv run pytest -q -m db
uv run pytest -q
```

Web UI проверяется отдельно:

```powershell
$env:PYTHONPATH="webui/.venv/Lib/site-packages;.venv/Lib/site-packages;src;normalization/src;."
./webui/.venv/Scripts/python.exe -m unittest discover -s webui/tests -p 'test_*.py' -v
```

## Архитектурные границы

- `domain` не импортирует другие слои проекта.
- `engine` остаётся детерминированным и не зависит от storage/services/agent.
- `storage` содержит только ORM, repositories, транзакции и миграции.
- Publication, semantic и остальная оркестрация находятся в `services`.
- `agent` и `entrypoints` являются внешними адаптерами.
- В корне репозитория не должно быть Python-модулей: parser agent живёт в `src/parser_registry`, нормализатор — в `normalization/src/normalization`, web UI — в `webui/`.
- Не меняйте `ParserResponse`, имена/поля tools и текст промптов без отдельного
  согласования. Tool contract version фиксируется через `schema_version`.

Перед коммитом запускайте `lint-imports`, чтобы не ввести обратную зависимость.
Миграции БД должны иметь работающие `upgrade()` и `downgrade()` и проверяться на
`parser_test`, никогда на рабочих данных.

## Артефакты

`research/*` игнорируется, кроме `research/README.md`. Не добавляйте traces,
progress JSONL, summaries, HTML и SVG в git; используйте внешнее хранилище.
Существующие артефакты этого checkout находятся в
`C:\Users\aa.bezkrovnyy\Downloads\test_agent_artifacts`.

Работайте маленькими логическими шагами: characterization/регрессионная проверка,
изменение, тест, коммит. Не удаляйте данные и артефакты — перемещайте их без
перезаписи с явным указанием места назначения.
