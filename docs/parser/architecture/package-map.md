# Карта пакета

## Зачем эта страница

Быстро найти нужный модуль в `src/parser_registry/` и понять его зону
ответственности, не читая весь код. Для каждой группы указано, что туда
класть и что оттуда брать.

## Слои

```text
entrypoints ──┐
agent ────────┤
services ─────┤
storage ──────┤
engine ───────┤
domain ◄──────┘
```

Зависимости идут только вниз: `domain` ни от кого не зависит, `engine` не
знает `storage`, `storage` не знает `services`, `services` не знает `agent`.
Подробнее: [луковичные слои](onion-layers.md).

## Дерево

```text
src/parser_registry/
  config.py
  domain/
  engine/
    matchers/
  storage/
    migrations/
      versions/
  services/
  agent/
    prompts/
  entrypoints/
```

## `config.py`

`Settings` на `pydantic-settings`: `PARSER_DATABASE_URL`,
`PARSER_SEMANTIC_MODE`, `PARSER_AI_MODEL`, `PARSER_AI_BASE_URL`,
`PARSER_AI_API_KEY`, `PARSER_AI_TIMEOUT_SECONDS`. Плюс хелперы
`Settings.from_env()`, `Settings.positive_int()` и `Settings.config_value()`.
Подробно: `parser/operations/config-and-storage.md`.

## `domain/`

Чистые Pydantic-модели и примитивы. Никаких импортов из других слоёв.

| Модуль | Ответственность |
|---|---|
| `primitives.py` | `NAME`, `PARSER_ID`, `canonical_hash`, `RegistryModel`. |
| `models.py` | Literal, Atom, Composite, Layer, SourceRef, ParserDefinition, FieldSpec, EvidenceCase, RegistrySnapshot, ParserResponse, ResearchReport. |
| `issues.py` | `IssueKind`, `Issue`, `ValidationReport` и TypedDict-контракты execution/dispatch. |
| `contracts.py` | Публичный output-контракт парсера для нормализации и webui. |
| `tool_results.py` | Базовый `ToolResult` и типы ответов инструментов агента. |
| `__init__.py` | Публичный реэкспорт моделей и примитивов. |

Подробно: [доменная модель](../concepts/data-model.md).

## `engine/`

Детерминированная обработка Registry. Без БД и без LLM.

| Модуль | Ответственность |
|---|---|
| `build.py` | Сборка snapshot, разрешение зависимостей, near-miss evidence, обогащение схем. |
| `compact.py` | Эквивалентная компактизация Literal/Atom/Composite, перенаправление ссылок и сравнение поведения Evidence. |
| `dispatch.py` | Выбор парсера (covered/ambiguous/unknown) и LRU-кэш результатов. |
| `execute.py` | Исполнение одного `ParserDefinition` по DAG слоёв. |
| `layers.py` | Топологический порядок слоёв, JSON Pointer между слоями, контроль probe-остатков. |
| `fields.py` | Проверки типов, условий и календарных timestamp. |
| `validate.py` | Полная валидация snapshot: архитектура, достижимость, контракты, Evidence, глобальный dispatch. |
| `pipeline.py` | Codec-значения: CEF, CSV, KV, JSON, regex. |
| `matchers/atoms.py` | Компиляция `%{NAME}`-паттернов в regex и базовые операции сопоставления. |
| `matchers/components.py` | Единая точка исполнения компонента и маршрутизация regex/tree. |
| `matchers/tree.py` | DSL `syntax="tree"`: AST, бэктрекинг-испол��итель, лимиты, диагностика. |
| `matchers/codecs.py` | Обёртка над pipeline и JSON-probe. |
| `__init__.py` | Стабильный API движка для верхних слоёв. |

## `storage/`

Только ORM, репозитории, транзакции и миграции.

| Модуль | Ответственность |
|---|---|
| `db.py` | `SessionFactory`, Engine, `session_scope`, UTC-хелперы. |
| `models.py` | Таблицы `parser_metadata`, `parser_releases`, `parser_drafts`, `parser_feedback`, `parser_semantic_embeddings`, `parser_research`, `parser_localized_descriptions`. У Research также `response_ru`/`report_ru`. |
| `releases.py` | Чтение активного релиза, истории и поиск по content hash. |
| `drafts.py` | Сохранение и чтение черновиков; очистка только published drafts с подтверждённым release. |
| `feedback.py` | Дедуплицированный feedback-репозиторий. |
| `research.py` | Сохранение и чтение исследований, русские пользовательские копии. |
| `localization.py` | Английские описания компонентов и полей для model/semantic index. |
| `semantic_index.py` | Эмбеддинги и состояние индекса. |
| `migrations.py` | Программный запуск Alembic. |
| `migrations/versions/` | `0001_initial`, `0002_feedback_and_timestamps`, `0003_research_and_description_localization`. |

## `services/`

Оркестрация: соединяет engine, storage и внешние адаптеры.

| Модуль | Ответственность |
|---|---|
| `publication.py` | Публикация draft как immutable release: stale, validation, content hash, `FOR UPDATE`, semantic index. |
| `research.py` | Транзакционное сохранение research вместе с индексом. |
| `semantic.py` | Документы Registry, эмбеддинги, гибридный и лексический поиск. |
| `websearch.py` | SearXNG-адаптер с защитой от утечки наблюдаемых значений. |
| `workbench.py` | Поиск компонентов, probe и сводный анализ для UI. |
| `workbench_components.py` | Использование компонентов и их компактное представление. |
| `workbench_preview.py` | Предпросмотр изменений без сохранения. |
| `workbench_suggestions.py` | Подсказка следующих компонентов для продолжения разбора. |
| `runtime.py` | Прикладной фасад над storage для CLI, агента и webui. |
| `feedback.py` | Высокоуровневые сценарии feedback. |
| `dream.py` | Read-only консолидация, recovery-очередь, capture probes и bilingual Research/localization targets; применение через entrypoint и обычную публикацию. |
| `pack.py` | YAML-экспорт parser/Family. |

## `agent/`

Внешний адаптер: LLM, tools, лимиты, траектория.

| Модуль | Ответственность |
|---|---|
| `loop.py` | Один шаг исследования: стриминг, бюджет, разбор и проверка ответа, recovery. |
| `tools.py` | Семь инструментов и их JSON-контракты. |
| `observation.py` | Полный цикл одного observation. |
| `validation.py` | Смысловая проверка финального `ParserResponse`. |
| `checkpoint.py` | Периодический checkpoint памяти каждые 10 tool calls. |
| `limits.py` | Бюджеты одного observation. |
| `metrics.py` | Метрики вызовов модели и токенов. |
| `middleware.py` | Преобразование исключений инструментов в ToolMessage. |
| `model.py` | Создание chat-модели. |
| `trajectory.py` | JSONL-запись траектории. |
| `cli.py` | Сборка агента и интерактивный CLI. |
| `prompts/` | `registry_research.md`, `registry_system.md`, загрузчик промптов. |

## `entrypoints/`

Тонкие внешние интерфейсы.

| Модуль | Ответственность |
|---|---|
| `cli.py` | Запуск агента: `python -m parser_registry.entrypoints.cli`. |
| `corpus.py` | Пакетный research и replay корпуса. |
| `dream.py` | Read-only Dream, recovery, typed feedback, локализация описаний, безопасная компактизация и очистка published drafts через `--apply`. |
| `visualize.py` | Offline HTML/SVG-визуализация активного Registry. |
| `registry_visualize.html` | Шаблон отчёта. |

## Куда дальше

- Понять, как слои взаимодействуют: [луковичные слои](onion-layers.md).
- Увидеть сквозной сценарий: [жизненный цикл](parser-lifecycle.md).
- Найти конкретную структуру данных: [API reference](../../reference/parser-domain-engine.md).
