# AGENTS.md — pipeline_runner

Продуктовый параллельный runner над публичными HTTP/CLI интерфейсами трёх агентов
(parser, normalization, taxonomy). Решение о размещении — D-P2 в `DECISIONS.md`:
отдельный runner вне gateway; gateway остаётся HTTP-only runtime-фасадом.

## Жёсткие правила

- **Никаких импортов агентов, gateway, MP SDK** — только публичные HTTP API и CLI
  агентов; контракт форсируется AST-тестом `tests/test_boundaries.py` (import-linter
  не применяется: запрещённые пакеты — внешние по отношению к root package).
- **Своих таблиц нет.** Durable-состояние — outbox/requirements/releases агентов;
  runner хранит только append-only журнал прогона (resume/evidence), файл per run.
- **Бюджет LLM ≤ 12 одновременных запросов по всем агентам** — общий семафор
  оркестратора; 429/таймауты провайдера — экспоненциальный backoff, не дожим.
- **Authoring — отдельные compose-проекты/БД**, не `parser_test`; режим replay может
  работать против уже поднятого стека без authoring.
- **Вердикты деривирует код агентов, не runner.** Runner не «чинит» ответы модели,
  не подбирает промпты и не редактирует RAW; неизвестные/неуспешные стадии честно
  фиксируются в журнале и отчёте.
- Прогресс долгих прогонов виден: лог-строки + append-only журнал; после падения
  прогон возобновляется с выполненных семейств.
- Единица параллелизма — семейство формата внутри файла (структурная подпись строки),
  стадии (parser → normalization → taxonomy) перекрываются между семействами; батчи
  детерминированных стадий не занимают LLM-бюджет.

## Проверки

```powershell
uv run ruff check src tests
uv run pyright
uv run pytest -q
```

(import-linter к пакету не применяется — запрещённые импорты внешние; границу держит
AST-тест `tests/test_boundaries.py`.)

Пакет входит в `checks/check-fast.ps1`. Живые прогоны запускаются против
compose-проектов из `src/pipeline_runner/tmp/` (gitignored) — evidence в `PROGRESS.md`.
