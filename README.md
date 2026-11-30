# React Open Agent

Единый ReAct-агент для исследования сырых логов, построения Grok-парсеров и развития Parser Registry. Активный контур включает только исследование RAW, Grok и универсальные structured pipelines, captures, evidence и версии parser Families.

Это исследовательский проект. Покрытие корпуса и успешное сохранение parser candidate не означают production-готовность или эталонную точность всех captures.

## Активный контур

```text
RAW
→ latest + historical parser dispatch
→ единый ReAct-исследователь для непокрытой записи
→ Grok или structured pipeline
→ captures + validation
→ Parser Registry
→ повторный разбор без модели
```

Дополнительно реализован opt-in иерархический dispatch (`--dispatch dag`): `envelope → payload owner → message` с pinned GrokRevisions, immutable bundles и compatibility adapter для flat Registry. Semantic search возвращает не только совпадение, но и structural neighborhood — parents, descendants, siblings, variants и связанные bundles. `NodeDiagnosis` и `diagnose_grok` показывают failed node, parent context, matched prefix/residual и подтверждённые GrokRevision failures. Подробности и эксперименты: [R041](research/041-hierarchical-parser-dag-research.md).

Исследование выполняет **один связный ReAct-цикл**: модель получает наблюдение, использует инструменты, проверяет гипотезы и исправляет собственный результат в том же диалоге. Его не следует разделять на независимые LLM-этапы interpretation, research, construction и repair.

Дополнительные production-гарантии развиваются **снаружи исследовательского цикла**. Уже реализованы save-time validation Grok examples, обязательная проверка evidence/baseline перед сохранением Family, двусторонние cross-family negative checks, проверка единственности dispatch, независимый аудит всего Grok Registry и запрет acceptance с open blocking feedback.

Следующие механизмы из [R038](research/038-separated-agent-retrospective.md) остаются в плане: extraction-quality для broad captures, capture provenance, content-addressed revisions и independent review. Они не считаются уже реализованными.

## Что заархивировано

Полный стек сохранён в ветке **`archive/full-stack`**. В `main` больше не развиваются:

- WebUI и его запускатели;
- MP SIEM-specific parsing, normalization, mapping и taxonomy;
- `mp_text`, MP export, profiles и native-валидация;
- Rust data plane и Family Bundle export;
- связанные fixtures, output-артефакты и тесты.

Универсальные `pipeline.py`, CEF/KV/CSV codecs и `probe_format` **не заархивированы**: они нужны ReAct-агенту для вложенного structured parsing. Отчёты в `research/` сохранены, включая исследования архивированных контуров.

## Состав проекта

| Путь | Назначение |
|---|---|
| `agent.py` | Единый ReAct-агент для одиночных и пакетных исследований |
| `grok.py`, `pipeline.py`, `runtime.py` | Исполнение Grok и structured pipeline |
| `dag_*.py` | Versioned Grok DAG, composition runner, compatibility adapter и structural neighborhood |
| `storage.py`, `semantic.py` | Parser/Grok Registry и семантический поиск |
| `validation.py`, `tools.py`, `prompts.py` | Research tools, независимое исполнение и проверки Response |
| `corpus.py`, `batch_corpus.py`, `log_batching*.py` | Построчное и пакетное покрытие RAW corpus |
| `feedback.py` | Журнал ограничений и проблем исследования |
| `fixtures/` | Реальные входные примеры и synthetic DAG lifecycle fixtures |
| `data/` | Входные corpus-файлы, включая Cisco |
| `research/` | Индекс и материалы исследований R001–R042 |
| `tests/` | Pytest-набор parser core, batching и feedback |

## Связь с другими репозиториями

| Репозиторий | Ветки и содержимое | Роль для этого проекта |
|---|---|---|
| [**react-open-agent**](https://github.com/antonbezkrovnyy/react-open-agent) | `main` — текущая разработка; `baseline` — исходная контрольная точка; `archive/full-stack` — полный стек до сокращения контура | **Основной репозиторий единого ReAct-агента** |
| [**telemetry-parser-agent**](https://github.com/antonbezkrovnyy/telemetry-parser-agent) | `master` — разделённый parser-агент с Temporal, typed contracts и независимыми проверками | Источник production-гарантий для переноса снаружи ReAct-цикла; источник текущей лицензии |
| [**agent**](https://github.com/antonbezkrovnyy/agent) | `baseline` — исходный parser/MP SIEM-проект; `main` — отдельный LogiCore Investigator | `baseline` — исторический источник этого репозитория. `main` к parser-агенту не относится |
| [**log-research-agent**](https://github.com/antonbezkrovnyy/log-research-agent) | `main` — карта исследований; `hypothesis/*` — реализации и отчёты; `legacy/*` — ранние прототипы | Архив гипотез, экспериментов и отрицательных результатов |

Основной исследовательский код в `log-research-agent` сохранён в `hypothesis/agentic-parser-registry`. Отчёты являются первичным источником условий и выводов экспериментов: наследование ветки не доказывает, что сохранённый код является точной исторической ревизией каждого старого прогона.

## Ветки

- **`main`** — рабочая ветка единого ReAct parser-агента.
- **`baseline`** — исходная контрольная точка для сравнений.
- **`archive/full-stack`** — полный снимок WebUI, MP SIEM и Rust до их вывода из активной разработки.

Локальная `main` настроена на `origin/main`, где `origin` указывает на `react-open-agent`. Старый репозиторий `agent` подключён как `agent-legacy` для просмотра истории.

## Запуск

Требуются Python 3.14 и [uv](https://docs.astral.sh/uv/). Для обращения к модели используются переменные окружения `PARSER_AI_API_KEY`, `PARSER_AI_BASE_URL` и `PARSER_AI_MODEL`; их можно задать через локальный `.env`.

```bash
uv sync
uv run python agent.py --help
uv run python agent.py "<RAW-строка лога>"
```

Без RAW-аргумента `agent.py` запускает диалог, в котором каждая введённая строка обрабатывается как независимое наблюдение. Команда `/exit` завершает диалог.

Построчное покрытие corpus с сохранением Registry и summary:

```bash
RESEARCH_DB=research/local-corpus.db uv run python corpus.py fixtures/axelnac/raw.log
RESEARCH_DB=research/local-corpus.db uv run python corpus.py fixtures/axelnac/raw.log
```

Второй запуск проверяет повторное покрытие сохранёнными parser Families без новых исследований. Для другого corpus замените входной файл и путь к БД. На Windows `RESEARCH_DB=...` задаётся через окружение текущей shell-сессии.

## Проверки и исследования

```bash
uv run pytest
```

Индекс экспериментов находится в [research/README.md](research/README.md). Ближайший ориентир развития — [R038](research/038-separated-agent-retrospective.md): сохранить единый ReAct-цикл, подключать независимые проверки снаружи и после каждого этапа повторять реальные корпусные прогоны. Фактический parser-only baseline после архивирования зафиксирован в [R039](research/039-react-core-baseline.md), save-time и acceptance gates — в [R040](research/040-parser-quality-gates.md). Реализация и эксперименты иерархических Parser DAG и versioned Grok DAG — [R041](research/041-hierarchical-parser-dag-research.md). Фактический lifecycle ReAct на конкретных строках и extraction-quality — [R042](research/042-agent-lifecycle-validation.md).

## Лицензия

Используется проприетарная лицензия из [LICENSE](LICENSE). Просмотр исходного кода не предоставляет прав на его использование, копирование, модификацию или распространение без отдельного письменного соглашения с правообладателем.
