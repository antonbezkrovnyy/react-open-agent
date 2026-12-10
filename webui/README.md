# Parser Registry Operator UI

React + FastAPI интерфейс независимых Parser Registry и Normalization Registry. Parser отвечает только за синтаксис и typed captures, Normalizer — за семантические FieldDefinition, MappingRule и lineage. Публикация immutable releases и анализ последствий разделены. Это не runtime-мониторинг и не интерфейс инцидентов.

LLM и embeddings не требуются для редактирования, выполнения и публикации.

## Сценарии

- **Подключение:** выбор найденной PostgreSQL-базы или ввод `PARSER_DATABASE_URL`; пароль в текущем подключении маскируется.
- **Проверка RAW:** total `parsed/rejected` с исходным RAW и причиной; `covered/unknown/ambiguous` показаны отдельно как dispatch status вместе с captures, residual и диагностикой.
- **Обзор:** активный release, число сущностей, последние изменения и незавершённые черновики.
- **Примеры:** positive/negative Evidence всех опубликованных парсеров, поиск и фильтры; это не отдельный событийный корпус.
- **Парсеры:** дерево `Family → ParserDefinition → Layer`; RecordSchema и Evidence раскрываются у конкретного парсера.
- **Компоненты:** вкладки Composite/Atom/Literal с количеством; лес корневых Composite с зависимостями `Composite → Atom/Literal`, regex, values и примерами у каждого узла. Для Atom/Literal показываются прямые и вложенные композиты и парсеры, где они используются, с переходами к ним.
- **Конструктор:** явный root pattern, Layer DAG с pattern/codec/SourceRef/params, библиотека с exact/semantic/hybrid search, визуальное дерево компонентов, автоматическая RecordSchema, Evidence и live preview несохранённого состояния.
- **Analyze и probe:** похожие Family/parsers и существующие композиты внутри RAW с matched fragment/span/captures.
- **Dream:** read-only отчёт о кандидатах на сокращение и актуализацию ядра: одинаковые определения, недостижимые компоненты, пустые описания, конфликты типов и английские описания для русской локализации. Кнопка **«Предложить решение»** передаёт конкретный кандидат read-only консультанту; он может использовать inspect/execute/web_search, но не save/publish. **«Запустить Dream»** после подтверждения выполняет replay опубликованной Evidence, typed feedback, компактизацию, двунаправленную локализацию описаний и Research, а также очистку published drafts через `POST /api/dream/apply`, показывает отчёт и блокирует одновременные запуски. Для UI используются русские тексты, для model/semantic index — английские.
- **Консультант:** плавающий чат с inspect/execute/web_search и preview текущей работы; может создавать/обновлять компоненты и вставлять их в grammar только локально. Сохранение нового draft требует явной команды и подтверждения; publish недоступен.
- **Draft lifecycle:** save → diff → Components/Release validation → execute → publish.
- **Releases:** состав каждого снимка и diff added/removed/changed относительно предыдущего релиза, включая before/after.
- **Экспорт YAML:** конкретный ParserDefinition или Family с dependency closure, Evidence, Research и связанным Feedback скачиваются из дерева парсеров или `/api/exports/parser-pack.yaml?parser_id=...` / `?family=...`. Импорт пока не реализован.
- **Исследования:** ResearchReport, структура, стратегия, RecordSchema, особенности формата, pitfalls и uncertainties; UI использует `response_ru`/`report_ru`, при отсутствии перевода — оригинальный текст; отдельная таблица Feedback.
- **Качество:** конкретные нарушения required/conditional fields, RecordSchema, RAW substring и типов по положительным Evidence.
- **Документация:** встроенный operator guide и полные спецификации.
- **Нормализация:** отдельная группа NORMALIZATION REGISTRY в том же UI: обзор, workspace с полным draft lifecycle, собственные Evidence, Field Registry, immutable releases, Research, Extraction Requirements, Dream и Feedback. Captures, normalized fields, типы, источники, lineage и unused captures видны раздельно. Профиль закреплён на parser release и schema hash.
- **Field Registry:** список FieldDefinition и NormalizationComponent, exact/semantic/hybrid поиск и parser usage; semantic режим может работать локально без embeddings. Блоки имеют абстрактные inputs, typed rules, content hash и ComponentBinding к captures конкретного parser.
- **Normalizer → Parser:** typed Extraction Requirements с Evidence, golden tests, coverage, consumer/impact, grammar разложения и versioned lifecycle.
- **Batch:** `normalization/src/normalization/batch.py` формирует missing/stale queue по family, вызывает generic normalization-agent, объединяет scoped work и создаёт один consolidated draft без автоматической публикации. Ошибки и model/token metrics сохраняются по каждому parser.
- **Независимые Dream и Feedback:** Parser и Normalizer имеют собственные consolidation reports, regression replay и адресный Capability Feedback. Оба применяются только явной командой пользователя. Normalizer Dream использует только собственную БД и Parser schema pins, не принимает corpus/datasets и публикует отдельный Normalization release после replay и validation.

Интерфейс не привязан к Cisco: таблицы и детализация строятся из ParserDefinition, captures, RecordSchema и Evidence.

## Запуск backend

Из корня репозитория:

```bash
docker compose up -d
PYTHONPATH='src;normalization/src;.venv/Lib/site-packages;webui/.venv/Lib/site-packages' \
PARSER_DATABASE_URL='postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test' \
NORMALIZATION_DATABASE_URL='postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test' \
PARSER_SEMANTIC_MODE='lexical' \
NORMALIZATION_SEMANTIC_MODE='lexical' \
webui/.venv/Scripts/python.exe -m uvicorn webui.server.main:app --host 127.0.0.1 --port 8000
```

`PARSER_SEMANTIC_MODE=lexical` и `NORMALIZATION_SEMANTIC_MODE=lexical` разрешают поиск и публикацию без embedding provider. Для настоящих semantic indexes уберите их и настройте рабочие `EMBED_*`.

Переменные данных:

- `PARSER_DATABASE_URL` — активный Parser Registry;
- `NORMALIZATION_DATABASE_URL` — независимый Normalization Registry, Evidence, Research, Feedback и releases;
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
3. Вставить RAW, при необходимости выбрать codec и путь к строке; нажимать **«Добавить сущность»** и собирать grammar из существующих или новых компонентов без JSON.
4. Выполнить live preview, затем открыть настройки и проверить ParserDefinition, Layers, RecordSchema и Evidence. Несохранённая работа восстанавливается после reload в той же вкладке; **«Начать заново»** удаляет только её локальную копию.
5. Сохранить draft и посмотреть added/removed/changed.
6. Выполнить `Components` и `Release` validation.
7. Запустить parser на RAW и проверить captures, residual и failing path.
8. Опубликовать release и проверить его фактический diff в разделе «Релизы».

RAW остаётся immutable. Изменения в Parser workspace относятся только к ParserDefinition и компонентам.

Normalization workspace не редактирует grammar. Локальное предложение правил нормализации → preview с lineage → сохранение normalization draft → diff → полная parser + normalization validation → публикация отдельного release. Parser schema drift требует явного revalidation; автоматического re-pin нет. Preview показывает компактную таблицу значений, исходных значений и input/output типов, а lineage раскрывается по выбранной строке. Для unused captures показываются Parser description и явная причина — отсутствие правила нормализации в активном профиле. Для timestamp без года используется текущий год, без timezone — `Europe/Moscow`; явный context имеет приоритет.

## Проверки

Backend:

```bash
PYTHONPATH='src;normalization/src;.venv/Lib/site-packages;webui/.venv/Lib/site-packages' \
PARSER_DATABASE_URL='postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test' \
NORMALIZATION_DATABASE_URL='postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test' \
PARSER_SEMANTIC_MODE='lexical' \
NORMALIZATION_SEMANTIC_MODE='lexical' \
webui/.venv/Scripts/python.exe -m unittest discover -s webui/tests -p 'test_*.py' -v
```

Frontend:

```bash
cd webui/frontend
npm test
npm run build
```

Покрытие: API routes, total connection/execute, release diff, Literal serialization, очистка кэша при refresh, Parser/Normalization draft lifecycle, Normalization Evidence/Research/releases, сохранение NormalizationComponent в preview contract, Field Registry, Extraction Requirements, раздельные Dream/Feedback и production build. Browser acceptance проверяет основные operator-сценарии и Solaris normalization без записи в основную БД.

## Документация в UI

Раздел «Документация» будет наполнен заново после переписывания руководств.
