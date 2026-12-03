# Parser Registry Operator UI

React + FastAPI интерфейс автора Parser Registry. Предназначен для просмотра и изменения ParserDefinition, Literal, Atom и Composite, проверки Evidence, публикации immutable releases и анализа последствий изменений. Это не runtime-мониторинг и не интерфейс инцидентов.

LLM и embeddings не требуются для редактирования, выполнения и публикации.

## Сценарии

- **Подключение:** выбор найденной PostgreSQL-базы или ввод `PARSER_DATABASE_URL`; пароль в текущем подключении маскируется.
- **Проверка RAW:** dispatch произвольной строки по активному релизу с результатами `covered`, `unknown`, `ambiguous`, captures, residual и диагностикой.
- **Обзор:** активный release, число сущностей, последние изменения и незавершённые черновики.
- **Примеры:** positive/negative Evidence всех опубликованных парсеров, поиск и фильтры; это не отдельный событийный корпус.
- **Парсеры:** дерево `Family → ParserDefinition → Layer`; RecordSchema и Evidence раскрываются у конкретного парсера.
- **Компоненты:** вкладки Composite/Atom/Literal с количеством; лес корневых Composite с зависимостями `Composite → Atom/Literal`, regex, values и примерами у каждого узла. Для Atom/Literal показываются прямые и вложенные композиты и парсеры, где они используются, с переходами к ним.
- **Редактор:** создание ParserDefinition и компонентов, редактирование Layers, RecordSchema и Evidence.
- **Draft lifecycle:** save → diff → Components/Release validation → execute → publish.
- **Releases:** состав каждого снимка и diff added/removed/changed относительно предыдущего релиза, включая before/after.
- **Исследования:** ResearchReport, структура, стратегия, RecordSchema, особенности формата, pitfalls и uncertainties; отдельная таблица Feedback.
- **Качество:** конкретные нарушения required/conditional fields, RecordSchema, RAW substring и типов по положительным Evidence.
- **Документация:** встроенный operator guide и полные спецификации.

Интерфейс не привязан к Cisco: таблицы и детализация строятся из ParserDefinition, captures, RecordSchema и Evidence.

## Запуск backend

Из корня репозитория:

```bash
docker compose up -d
PYTHONPATH='.venv/Lib/site-packages' \
PARSER_DATABASE_URL='postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_quality_cold_20261203' \
PARSER_SEMANTIC_MODE='lexical' \
webui/.venv/Scripts/python.exe -m uvicorn webui.server.main:app --host 127.0.0.1 --port 8000
```

`PARSER_SEMANTIC_MODE=lexical` разрешает публикацию без embedding provider. Для настоящего semantic index уберите его и настройте рабочие `EMBED_*`.

Переменные данных:

- `PARSER_DATABASE_URL` — активный Registry;
- `PARSER_PROGRESS_PATH` — совместимый replay summary input, по умолчанию `research/quality-cold-replay-20261203.progress.jsonl`;
- `PARSER_SUMMARY_PATH` — replay summary, по умолчанию `research/quality-cold-replay-20261203.replay.summary.json`.

Evidence в интерфейсе не читается из `PARSER_PROGRESS_PATH`: источником служат опубликованные ParserDefinition активной БД. Summary используется только для сохранённых replay-метрик.

## Frontend

```bash
cd webui/frontend
npm run build
npm run dev
```

Production build складывается в `webui/frontend/dist` и раздаётся FastAPI. Development server работает на `127.0.0.1:5173` с proxy `/api` на порт 8000.

## Основной operator workflow

1. Выбрать БД и при необходимости проверить произвольную RAW через верхнюю панель.
2. Открыть существующий parser или создать новый на основе неизвестной строки.
3. Задать ParserDefinition, Layers, required fields, RecordSchema и ожидаемые captures.
4. Добавить компоненты формой или через Advanced JSON; не заменять Composite одним широким Atom.
5. Сохранить draft и посмотреть added/removed/changed.
6. Выполнить `Components` и `Release` validation.
7. Запустить parser на RAW и проверить captures, residual и failing path.
8. Опубликовать release и проверить его фактический diff в разделе «Релизы».

RAW остаётся immutable. Изменения относятся только к ParserDefinition и компонентам.

## Проверки

Backend:

```bash
PYTHONPATH='.venv/Lib/site-packages' \
PARSER_DATABASE_URL='postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_quality_cold_20261203' \
PARSER_SEMANTIC_MODE='lexical' \
webui/.venv/Scripts/python.exe -m unittest discover -s webui/server -p 'test_*.py' -v
```

Frontend:

```bash
cd webui/frontend
npm run build
```

Покрытие: API routes, connection/execute, release diff, Literal serialization, очистка кэша при refresh, draft lifecycle, releases/research/feedback и production build. Browser acceptance проверяет основные operator-сценарии.

## Документация в UI

Раздел «Документация» содержит operator guide и ссылки на:

- `docs/parser-tools-contract.md`;
- `docs/parser-bricks-spec.md`;
- `docs/parser-implementation-contract.md`;
- `docs/dag-v1-guide.md`;
- `research/049-quality-remediation.md`.
