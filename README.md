# React Open Agent

Единый ReAct-агент для исследования сырых логов, построения Grok-парсеров и развития Parser Registry. Проект также содержит нормализацию и семантический маппинг событий MP SIEM, выпуск правил `mp_normalizer`, native-исполнение на Rust и WebUI.

Это исследовательский проект. Покрытие корпуса и успешное сохранение parser candidate не означают production-готовность или эталонную точность всех captures.

## Основной принцип

Исследование выполняет **один связный ReAct-цикл**: модель получает наблюдение, использует инструменты, проверяет гипотезы и исправляет собственный результат в том же диалоге. Его не следует разделять на независимые LLM-этапы interpretation, research, construction и repair.

Дополнительные production-гарантии развиваются **снаружи исследовательского цикла**:

- независимые verification и review;
- regression с учётом `extend_layer` и `new_variant`;
- capture provenance и source maps;
- content-addressed revisions и evidence ledger;
- cross-family negative checks;
- extraction-quality и payload anchor checks.

Это направление описано в [R038](research/038-separated-agent-retrospective.md). Перечисленные механизмы переносятся постепенно; их наличие в плане не означает, что все они уже реализованы в этом репозитории.

## Состав проекта

| Путь | Назначение |
|---|---|
| `agent.py` | Единый ReAct-агент для одиночных и пакетных исследований, включая режим `mp_text` |
| `pipeline.py`, `grok.py`, `storage.py`, `validation.py` | Исполнение парсеров, Grok, Parser Registry и проверки результатов |
| `batch_corpus.py`, `log_batching*.py` | Обработка корпусов и эксперименты с пакетированием |
| `normalization.py`, `mapping.py`, `taxonomy.py` | Нормализация и семантический маппинг событий |
| `mp_*.py`, `profiles/`, `native/` | Правила и профили MP SIEM, экспорт и native-валидация |
| `rust/log-data-plane/` | Native-исполнение versioned Family Bundles и dispatch |
| `webui/` | Web workbench для работы с проектом |
| `research/` | Индекс и материалы исследований R001–R038 |
| `tests/` | Pytest-набор проекта |

## Связь с другими репозиториями

| Репозиторий | Ветки и содержимое | Роль для этого проекта |
|---|---|---|
| [**react-open-agent**](https://github.com/antonbezkrovnyy/react-open-agent) | `main` — текущая разработка; `baseline` — контрольный снимок | **Основной репозиторий единого ReAct-агента** |
| [**telemetry-parser-agent**](https://github.com/antonbezkrovnyy/telemetry-parser-agent) | `master` — разделённый parser-агент с Temporal, typed contracts и независимыми проверками | Источник production-гарантий для переноса снаружи ReAct-цикла; источник текущей лицензии. Не является основой дальнейшей разработки |
| [**agent**](https://github.com/antonbezkrovnyy/agent) | `baseline` — исходный parser/MP SIEM-проект; `main` — отдельный LogiCore Investigator для многоагентных расследований | `baseline` — исторический источник этого репозитория. `main` к parser-агенту не относится |
| [**log-research-agent**](https://github.com/antonbezkrovnyy/log-research-agent) | `main` — нейтральная карта исследований; `hypothesis/*` — реализации и отчёты; `legacy/*` — ранние прототипы | Архив гипотез, экспериментов и отрицательных результатов. Не является текущим baseline |

Основной исследовательский код в `log-research-agent` сохранён в ветке `hypothesis/agentic-parser-registry`. Отчёты являются первичным источником условий и выводов экспериментов: наследование ветки не доказывает, что сохранённый код является точной исторической ревизией каждого старого прогона.

## Ветки

- **`main`** — рабочая ветка. Все новые изменения единого ReAct-агента выполняются здесь.
- **`baseline`** — зафиксированная отправная точка для сравнений и воспроизведения результатов. Не использовать для повседневной разработки.

Локальная `main` настроена на `origin/main`, где `origin` указывает на `react-open-agent`. Старый репозиторий `agent` может быть подключён как `agent-legacy` для просмотра истории.

## Запуск

Требуются Python 3.14 и [uv](https://docs.astral.sh/uv/). Для обращения к модели используются переменные окружения `PARSER_AI_API_KEY`, `PARSER_AI_BASE_URL` и `PARSER_AI_MODEL`; их можно задать через локальный `.env`.

```bash
uv sync
uv run python agent.py --help
uv run python agent.py "<RAW-строка лога>"
```

Без RAW-аргумента `agent.py` запускает диалог, в котором каждая введённая строка обрабатывается как независимое наблюдение. Команда `/exit` завершает диалог.

На Windows WebUI устанавливается и запускается через:

```bat
setup-webui.bat
start-webui.bat
```

WebUI открывается по адресу `http://127.0.0.1:8765`.

## Проверки и исследования

```bash
uv run pytest
```

Индекс экспериментов находится в [research/README.md](research/README.md). Ближайший ориентир развития — план из [R038](research/038-separated-agent-retrospective.md): сохранить единый ReAct-цикл, подключать независимые проверки снаружи и после каждого этапа повторять реальные корпусные прогоны.

## Лицензия

Используется проприетарная лицензия из [LICENSE](LICENSE). Просмотр исходного кода не предоставляет прав на его использование, копирование, модификацию или распространение без отдельного письменного соглашения с правообладателем.
