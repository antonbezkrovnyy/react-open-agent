# Разработка Parser Registry

## Структура

| Путь | Назначение |
|---|---|
| `src/parser_registry/` | parser agent; тесты, fixtures, examples и corpus — в `src/parser_registry/tests/` |
| `src/normalization_registry/` | normalization agent; тесты и fixtures — в `src/normalization_registry/tests/` |
| `src/web/` | операторский web UI: `server/`, `frontend/`, `tests/`, `tests_pytest/`, собственные `pyproject.toml` и `.venv` |
| `src/rust_log_data_plane/` | автономный Rust crate; в Python-runtime не входит |
| `src/deploy/` | `compose.yaml` и `searxng/` для локального PostgreSQL и websearch |
| `scripts/` | локальные проверки вместо GitHub Actions |

`pyproject.toml` и `uv.lock` остаются в корне: это единственный uv-workspace.
Alembic-конфиг parser живёт в `src/parser_registry/alembic.ini`, миграции
normalization — в `src/normalization_registry/migrations/`.

## Окружение

Требуются Python 3.14, `uv`, PostgreSQL и Docker Compose.

```powershell
uv sync
docker compose -f src/deploy/compose.yaml up -d postgres
```

`src/.venv` — рабочее окружение Python-пакета. Корневой `.venv` — junction на
него, чтобы стандартные команды `uv` продолжали работать. Web использует
`src/web/.venv`, frontend — `src/web/frontend/node_modules`.

Не коммитьте `.env`, credentials и research-артефакты.

## Проверка

Быстрый набор без PostgreSQL:

```powershell
./scripts/check-fast.ps1
uv run pre-commit validate-config
```

Интеграционный набор использует только `parser_test`:

```powershell
./scripts/check-db.ps1
```

Скрипт выставляет `PARSER_DATABASE_URL` на изолированную `parser_test`, если она
не задана, и запускает `alembic upgrade head` + `pytest -m db`.

Web UI проверяется отдельно:

```powershell
$env:PYTHONPATH="src/web/.venv/Lib/site-packages;src/.venv/Lib/site-packages;src"
./src/web/.venv/Scripts/python.exe -m unittest discover -s src/web/tests -p 'test_*.py'
uv run pytest -q src/web/tests_pytest
```

Frontend:

```powershell
cd src/web/frontend
npm ci
npm test
npm run build
```

## Архитектурные границы

- `domain` не импортирует другие слои проекта.
- `engine` остаётся детерминированным и не зависит от storage/services/agent.
- `storage` содержит только ORM, repositories, транзакции и миграции.
- Publication, semantic и остальная оркестрация находятся в `services`.
- `agent` и `entrypoints` являются внешними адаптерами.
- В корне репозитория не должно быть Python-модулей: все пакеты живут под `src/`.
- Не меняйте `ParserResponse`, имена/поля tools и текст промптов без отдельного
  согласования. Tool contract version фиксируется через `schema_version`.

Перед коммитом запускайте `lint-imports`, чтобы не ввести обратную зависимость.
Миграции БД должны иметь работающие `upgrade()` и `downgrade()` и проверяться на
`parser_test`, никогда на рабочих данных.

## Артефакты

`research/` игнорируется git: traces, progress JSONL, summaries, HTML и SVG не
коммитятся. Для долговременного хранения используйте внешний artifact-каталог
(`C:\Users\aa.bezkrovnyy\Downloads\test_agent_artifacts`), а не репозиторий.

Работайте маленькими логическими шагами: characterization/регрессионная проверка,
изменение, тест, коммит. Не удаляйте данные и артефакты молча — перемещайте их без
перезаписи с явным указанием места назначения.
