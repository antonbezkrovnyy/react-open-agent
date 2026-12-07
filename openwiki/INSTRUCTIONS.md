# Инструкции для документации Parser Registry

## Аудитория и цель

Разработчик, который впервые открыл репозиторий и хочет понять систему: что
это, зачем нужно, что делает, как устроено и зачем нужна каждая часть вплоть
до конкретных функций.

Документация строится по принципу progressive disclosure: сначала общая
картина, затем всё более глубокие уровни. Читатель должен иметь возможность
остановиться на любом уровне и уже иметь связное понимание, а не набор
обрывков. Каждый следующий уровень ссылается на предыдущий и уточняет его, а
не повторяет.

Документация должна быть на русском языке. Технические имена, API, код и
значения ошибок оставляй без перевода.

## Область и источники

Документируй только `src/parser_registry/`. `.openwikiignore` исключает весь
остальной репозиторий, включая тесты, `docs/`, `legacy/`, `webui/`, `rust/`,
Normalization и research.

Вне скоупа также dream-режим (`registry_dream.py`, `normalization_dream.py`):
он не входит в `src/parser_registry`. Не описывай его как часть системы и не
ссылайся на него.

Фактическая структура пакета:

- `domain/` — `models.py`, `primitives.py`, `issues.py`, `tool_results.py`,
  `legacy.py`;
- `engine/` — `build.py`, `dispatch.py`, `execute.py`, `fields.py`,
  `layers.py`, `validate.py` и `matchers/{grok,tree,codecs}.py`;
- `storage/` — `db.py`, `models.py`, `releases.py`, `drafts.py`,
  `feedback.py`, `research.py`, `semantic_index.py`, `migrations.py`,
  `migrations/versions/*`;
- `services/` — `publication.py`, `research.py`, `semantic.py`,
  `websearch.py`, `workbench*.py`;
- `agent/` — `loop.py`, `tools.py`, `prompts/registry_system.md`,
  `prompts/registry_research.md`, `checkpoint.py`, `limits.py`, `metrics.py`,
  `middleware.py`, `model.py`, `observation.py`, `trajectory.py`, `cli.py`;
- `entrypoints/` — `cli.py`, `corpus.py`;
- `config.py`.

Источник истины — только код `src/parser_registry/`.

## Уровни раскрытия

Обязательный порядок страниц. Уровень 0 читается за минуту, каждый следующий
уровень добавляет детали, не пересказывая предыдущий.

### Уровень 0. `quickstart.md` — что это и зачем

- Один абзац: что такое Parser Registry, какую задачу решает, кому и зачем
  нужен.
- 5–10 ключевых понятий, каждое в одну строку, со ссылкой на подробную
  страницу.
- Карта вики: какие разделы есть и что читать в зависимости от вопроса.
- Одна общая Mermaid-диаграмма жизненного цикла.
- Без кода, моделей и деталей хранения.

### Уровень 1. Архитектура — как устроена в целом

- `parser-lifecycle.md`: единый Parser lifecycle на одной странице и одной
  общей Mermaid-диаграмме:
  `Observation → dispatch → ParserDefinition → Layer DAG → captures →
  covered/unknown/ambiguous → agent research → draft → validation → publish →
  deterministic replay`.
- Отдельная sequence-диаграмма взаимодействия agent, tools, engine,
  publication service, PostgreSQL и semantic index.
- `onion-layers.md`: луковичная архитектура и направление зависимостей.
  `domain` независим, `engine` не знает `storage`, `storage` содержит только
  repositories, `services` — оркестрация, `agent`/`entrypoints` — внешние
  адаптеры. Для каждого слоя: зачем он нужен и что было бы, если бы его
  ответственность размазалась по другим.

### Уровень 2. Концепции — из чего состоит

- Модель данных: `RegistrySnapshot`, Literal, Atom, Composite, `Layer`,
  `SourceRef`, `ParserDefinition`, `FieldSpec`, Evidence, `ParserResponse`
  (по `domain/models.py`, `primitives.py`, `tool_results.py`).
- Для каждого понятия: зачем оно существует, какие проблемы решает, как
  связано с соседними.
- ER-диаграмма доменной модели.
- ENUM-ы и issue-коды (`issues.py`): что означает каждый и когда возникает.

### Уровень 3. Алгоритмы — что происходит при обработке

Отдельная страница на каждый этап: build, dispatch, execute, validate,
publication, replay, near-miss compute/apply, dispatch/execution caches
(`engine/*`).

На каждой странице:

- вход и выход этапа, простыми словами;
- пошаговое описание алгоритма;
- Mermaid flowchart или state-диаграмма;
- какие функции за это отвечают;
- типичные ошибки и как они проявляются (`failed_stage`, `failed_layer`,
  residual, trace).

### Уровень 4. Агент — как система исследует и пишет

- Цикл агента (`agent/loop.py`): зачем нужен, как принимает решения.
- Инструменты (`agent/tools.py`): каждый инструмент, зачем нужен, что
  возвращает. Опиши формат tool responses, включая `schema_version`.
- Промпты (`agent/prompts/*.md`): роль system и research промптов.
- Лимиты, checkpoint, trajectory, validation и recovery.
- Mermaid sequence-диаграмма одного шага агента.

### Уровень 5. Интеграции и операции

- Publication: stale/evidence/validation/content hash/`with_for_update`/
  immutable release/semantic index/rollback/unchanged
  (`services/publication.py`, `storage/releases.py`).
- Storage: `Settings`, `SessionFactory`, repositories и Alembic migrations,
  включая partial unique index и `timestamptz` (`storage/*`,
  `migrations/`).
- Semantic: provider protocol, batch embeddings, incremental index state и
  lexical fallback (`services/semantic.py`, `storage/semantic_index.py`).
  Semantic score не является acceptance criterion.
- Web search (`services/websearch.py`).
- Конфигурация (`config.py`, `entrypoints/cli.py`): какие настройки есть,
  зачем каждая нужна и что меняется при её изменении.

## Правила раскрытия

- Каждая страница начинается с короткого раздела «Зачем эта страница» на
  2–4 предложения, затем идут детали.
- Обзорные страницы не показывают внутренности нижних уровней: вместо этого
  ссылка.
- Не дублируй между страницами. Одна тема — одна страница, остальные
  ссылаются на неё.
- Заголовки должны быть навигабельными: по ним должно быть понятно, что
  внутри, без чтения текста.
- В конце каждой страницы: куда идти дальше (вверх к обзору или вниз к
  деталям).

## Описание функций

Читатель должен понимать не только «что делает функция», но и «зачем она
нужна». Для каждой значимой функции, метода или класса:

- зачем существует: какую проблему решает, что сломалось бы без неё;
- кто её вызывает и в каком сценарии;
- входы и выходы: типы и смысл параметров и полей;
- ошибки: что выбрасывает, когда, как это видно снаружи;
- побочные эффекты: БД, кэш, файлы, сеть.

Группируй по модулям. Не описывай тривиальные геттеры и обёртки. Внутренние
хелперы описывай кратко и только если на них держится логика. Не превращай
страницу в построчный пересказ кода.

## Примеры

Несколько минимальных обезличенных примеров RAW → Layers → captures и
failure diagnosis с `failed_stage`, `failed_layer`, residual и trace.
Только короткие синтетические примеры, необходимые для объяснения.

## Требования к доказательности

Источник истины — только код `src/parser_registry/`. Ссылайся на конкретные
файлы, классы, функции и Pydantic-модели. Явно разделяй текущее поведение и
целевые намерения, если они следуют из кода. Не заявляй фактов, которых нет в
коде, и не ссылайся на тесты или внешние документы: их нет в скоупе.

Не включай RAW-логи из `data/`, credentials, traces, большие fixtures,
`research/`, Normalization и Web UI.
