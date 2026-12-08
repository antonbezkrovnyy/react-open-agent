# Как поддерживать

## Зачем эта страница

Список инвариантов, которые нельзя нарушить, и проверок, которые это ловят.
Если менять parser agent, начни отсюда.

## Import-границы

Четыре контракта в `pyproject.toml`:

```text
domain     не зависит ни от кого
engine     не импортирует storage/services/agent/entrypoints
storage    не импортирует engine/services/agent/entrypoints
services   не импортирует agent/entrypoints
```

Зависимость может идти только вниз. Проверка: `uv run lint-imports`.

## Кэши

| Кэш | Ключ | Инвалидация |
|---|---|---|
| `_compile_pattern_cached` | паттерн + отсортированные определения | `lru_cache(4096)` |
| `_DISPATCH_CACHE` | content hash + RAW + `PARSER_MAX_RAW_CHARS` | LRU 32 снимка / 4096 результатов; `clear_dispatch_cache()` |

Content hash кэшируется по идентичности объекта: **мутация снимка на месте
не инвалидирует кэш**. После изменений нужен новый объект или
`clear_dispatch_cache()`.

## DB-транзакции

- `SessionFactory.session_scope` всегда коммитит или откатывает.
- Публикация блокирует строки `FOR UPDATE`, проверяет stale, дедуплицирует по
  content hash и откатывает всё при ошибке semantic index.
- Черновик обязан иметь `version == 0`.
- `active_release` и `registry_format` живут в `parser_metadata`.
- Частичный уникальный индекс feedback работает только в PostgreSQL.

## Characterization / golden

`fixtures/characterization/runtime.json` и `tools.json` сравниваются
`tests/test_characterization.py`. Любое осознанное изменение поведения
движка или инструментов требует обновить golden-файлы и объяснить это в
коммите.

## Near-miss Evidence

- Каждый parser при наличии соседей обязан иметь пересечение negative
  evidence с их Evidence.
- `compute_near_miss_evidence` — чистая функция, не мутирует вход.
- `merge_parser_evidence` сохраняет исторические expected-значения и
  append-only negative evidence.

## Другие регулярно проверяемые инварианты

- Уникальность имён компонентов.
- Ровно один `$raw`-корень и отсутствие циклов в слоях.
- Tree-ссылки только на tree-композиты.
- Probe-остаток покрыт ровно одним потребителем.
- Ровно один parser на RAW при dispatch.
- `required_fields` = required-часть `record_schema`.
- `content_hash` не зависит от версии.
- Catch-all запрещён, unreachable components блокируют публикацию.

## Миграции

`upgrade()` и `downgrade()` обязательны. Проверяй round-trip на `parser_test`,
никогда на рабочих данных:

```powershell
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
uv run alembic upgrade head
uv run alembic downgrade base
uv run alembic upgrade head
```

## Чек-лист перед коммитом

```powershell
uv run ruff check src tests/characterization_support.py tests/test_characterization.py
uv run pyright
uv run lint-imports
uv run pytest -q -m "not db"
uv run pytest -q -m db
uv run mkdocs build --strict
```

## Чек-лист перед публикацией релиза

1. Draft сохранён и имеет `version == 0`.
2. `validate_draft(scope="components")` и `scope="release"` зелёные.
3. Нет open blocking feedback.
4. Semantic index доступен или осознанно используется lexical fallback.
5. После публикации: replay корпуса даёт то же покрытие без вызовов модели.

## Куда дальше

- Как расширять: [как расширять](extend.md).
- Диагностика сбоев: `parser/operations/troubleshooting.md`.
