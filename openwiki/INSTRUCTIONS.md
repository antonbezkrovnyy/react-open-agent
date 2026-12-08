# Инструкции для OpenWiki: Parser Registry

## Аудитория и цель

Разработчик, который открыл репозиторий и должен понять, как устроены два
самостоятельных агента, как их расширять и поддерживать:

1. **parser agent** (`src/parser_registry/`) — исследует RAW-логи, собирает
   кирпичики, публикует Registry и исполняет парсеры;
2. **normalization agent** (`normalization/src/normalization/`) — отдельная подсистема
   поверх результата парсера: нормализует извлечённые поля, ведёт требования
   к extraction, готовит draft-ы и публикует нормализацию.

Документация должна отвечать на три вопроса для каждого агента:

- **что это и как работает** — от общей картины до конкретной функции;
- **как расширять** — куда добавлять код и какие контракты соблюдать;
- **как поддерживать** — что нельзя ломать, как проверять, что смотреть при сбое.

## Язык и терминология

Язык — русский. Технические имена, API, код и значения ошибок не переводить.

- Кирпичики: **Literal**, **Atom**, **Composite**.
- Слово «grok» не использовать нигде: это legacy-термин. Говорить «pattern»,
  «regex», «Atom pattern», «Composite pattern».
- `Composite.syntax` принимает `regex` или `tree`.
- `Layer.kind` принимает `pattern` или `codec`.
- «Нормализатор» и «normalization agent» — одно и то же, первый раз расшифровать.

## Область и источники

Документируй только `src/parser_registry/` и `normalization/src/normalization/`.
`.openwikiignore` исключает остальное: `webui/`, `rust/`, `native/`,
`tests/`, `fixtures/`, `research/`, `deploy/`.

Источник истины:

- для части I — только код `src/parser_registry/`;
- для части II — код `normalization/src/normalization/`; интерфейсы парсера можно называть,
  но не переописывать.

Не документируй `webui/`, Rust-PoC, тесты и фикстуры, даже если они есть в
репозитории.

## Порядок: две части, строго последовательно

Вики состоит из двух частей. **Сначала полностью part I (parser agent),
только потом part II (normalization agent).** Не смешивай страницы частей и не
создавай общих страниц, кроме корневых `quickstart.md` и `index.md`.

Нормализатор стоит **над** output парсера: он импортирует
`parser_registry.domain`, `parser_registry.engine` и
`parser_registry.services.runtime`. Поэтому часть II начинается с объяснения
этой зависимости и ссылается на часть I вместо повторения понятий.

## Фронт и навигация

- `quickstart.md` — главная страница (вход). Один абзац на каждый агент,
  5–10 ключевых понятий по одной строке со ссылками, карта «что читать, если
  интересует X», одна общая Mermaid-диаграмма, показывающая оба агента и их
  связь. Явно указать порядок чтения: **сначала parser, потом normalization**.
- `index.md` генерируется как навигационный хаб. Не дублируй quickstart.
- В конце каждой страницы: куда идти дальше (вверх к обзору или вниз к деталям).

## Манифест страниц

Генерируй страницы в этом порядке. Путь — обязательный.

```text
quickstart.md
parser/architecture/parser-lifecycle.md
parser/architecture/onion-layers.md
parser/architecture/package-map.md
parser/concepts/data-model.md
parser/concepts/issues.md
parser/concepts/tool-results.md
parser/workflows/cold-corpus-research.md
parser/workflows/replay-without-model.md
parser/workflows/dispatch-execute.md
parser/workflows/build-snapshot.md
parser/workflows/validate.md
parser/workflows/publication-replay.md
parser/workflows/agent-research.md
parser/workflows/pattern-vs-tree.md
parser/workflows/codec-layers.md
parser/workflows/feedback-loop.md
parser/integrations/publication.md
parser/integrations/semantic.md
parser/integrations/websearch.md
parser/integrations/workbench.md
parser/integrations/dream.md
parser/integrations/pack.md
parser/integrations/visualize.md
parser/integrations/runtime.md
parser/operations/config.md
parser/operations/storage.md
parser/operations/entrypoints.md
parser/operations/troubleshooting.md
parser/guides/extend.md
parser/guides/maintain.md
normalization/architecture/overview.md
normalization/architecture/package-map.md
normalization/concepts/data-model.md
normalization/concepts/runtime-semantics.md
normalization/workflows/normalize-one-parser.md
normalization/workflows/validate-normalization.md
normalization/workflows/workbench-preview.md
normalization/workflows/extraction-requirements.md
normalization/workflows/agent-suggest.md
normalization/workflows/batch-dream.md
normalization/workflows/publish-normalization.md
normalization/integrations/storage.md
normalization/integrations/parser-runtime.md
normalization/operations/config.md
normalization/operations/troubleshooting.md
normalization/guides/extend.md
normalization/guides/maintain.md
```

---

# Часть I. Parser agent

## Сценарии (`parser/workflows/`)

Каждая страница сценария обязана содержать:

- **Когда**: ситуация, которая запускает сценарий;
- **Что происходит**: пошагово, простыми словами;
- **Кто участвует**: функции/модули/таблицы/сервисы;
- **Что видит пользователь или агент**: результат, поля, ошибки;
- **Как проверить**: наблюдаемая проверка, подтверждающая поведение;
- **Mermaid** flowchart или sequence.

Обязательные сценарии:

- `cold-corpus-research.md` — новая непокрытая RAW: diagnosis, исследование
  агентом, создание кирпичиков, draft, publication.
- `replay-without-model.md` — replay корпуса без LLM: `execute_observation`,
  progress, summary, покрытие.
- `dispatch-execute.md` — covered / unknown / ambiguous и результат:
  captures, residual, diagnosis, trace.
- `build-snapshot.md` — сборка snapshot: dependency resolution, циклы,
  неизвестные ссылки, near-miss evidence.
- `validate.md` — quality gates: examples, Evidence, required captures,
  replay, near-miss, ambiguity.
- `publication-replay.md` — stale → validate → immutable release →
  semantic index → unchanged/content hash → replay.
- `agent-research.md` — цикл агента: сообщение → ответ модели → tool calls →
  observation → checkpoint/limits → ответ.
- `pattern-vs-tree.md` — Composite `syntax=regex` против `syntax=tree`: как
  исполняется каждый, чем отличается diagnosis, когда выбирать tree.
- `codec-layers.md` — codec-слои cef/csv/kv/json, probe JSON, source paths
  между слоями, pipeline-стадии.
- `feedback-loop.md` — блокирующий Feedback: report → inbox → recovery →
  resolve.

## Архитектура (`parser/architecture/`)

- `parser-lifecycle.md` — единый lifecycle на одной странице и одной
  Mermaid-диаграмме:
  `Observation → dispatch → ParserDefinition → Layer DAG → captures →
  covered/unknown/ambiguous → agent research → draft → validation → publish →
  deterministic replay`.
  Отдельная sequence-диаграмма: agent, tools, engine, publication service,
  PostgreSQL, semantic index.
- `onion-layers.md` — луковичная архитектура и направление зависимостей:
  `domain` ни от кого не зависит; `engine` не знает `storage`; `storage` —
  только ORM/repositories/транзакции/миграции; `services` — оркестрация;
  `agent` и `entrypoints` — внешние адаптеры. Для каждого слоя: зачем он нужен
  и что сломалось бы, если бы его ответственность размазалась.
- `package-map.md` — карта пакета по каталогам и файлам: что где искать.
  Для каждого модуля одна строка «зона ответственности» и ссылка на страницу
  с деталями.

## Концепции (`parser/concepts/`)

- `data-model.md` — `RegistrySnapshot`, Literal, Atom, Composite, `Layer`,
  `SourceRef`, `ParserDefinition`, `FieldSpec`, Evidence, `ParserResponse`,
  output contract (по `domain/models.py`, `primitives.py`, `contracts.py`,
  `tool_results.py`). Для каждого понятия: зачем существует, какие проблемы
  решает, как связано с соседними. ER-диаграмма.
- `issues.md` — ENUM-ы и issue-коды (`issues.py`): что означает каждый и
  когда возникает.
- `tool-results.md` — типы результатов tool calls и их поля.

## Интеграции (`parser/integrations/`)

- `publication.md` — stale/evidence/validation/content hash/
  `with_for_update`/immutable release/semantic index/rollback/unchanged.
- `semantic.md` — provider protocol, batch embeddings, incremental index
  state, lexical fallback. Semantic score не является acceptance criterion.
- `websearch.md` — SearXNG adapter и безопасные запросы.
- `workbench.md` — preview/next/probe/analyze/search.
- `dream.md` — read-only consolidation report: что ищет, почему ничего не
  меняет.
- `pack.md` — YAML export parser/Family с dependency closure и Evidence.
- `visualize.md` — offline HTML/SVG.
- `runtime.md` — пакетный фасад `services/runtime.py`, `SessionFactory`,
  `engine()` и зачем он существует.

## Операции (`parser/operations/`)

- `config.md` — `Settings`/`config.py`, переменные окружения: что каждая
  меняет, дефолты, что будет без неё.
- `storage.md` — `SessionFactory`, repositories, Alembic migrations,
  partial unique index, `timestamptz`, `parser_test`.
- `entrypoints.md` — `parser_registry.entrypoints.cli`, `.corpus`,
  `.visualize`: как запускать и что делают.
- `troubleshooting.md` — типовые ошибки: `failed_stage`, `failed_layer`,
  residual, `ambiguous_parser`, `no_parser_matched`, `stale_draft`,
  `parser_not_found`, `missing_required_fields`, resource limits,
  semantic fallback.

## Гайды (`parser/guides/`)

- `extend.md` — как расширять. Для каждого типа расширения: куда класть код,
  какие контракты соблюдать, что обновить, как проверить. Минимум: новый
  Literal/Atom/Composite и ветка parser; новый matcher или codec; новый tool
  агента (schema, side effects, error contract); новый service; новый storage
  repository или migration; новый prompt или entrypoint; изменение
  LLM-контракта (`ParserResponse`, имена tools, prompt text) только отдельным
  согласованным шагом.
- `maintain.md` — как поддерживать: быстрые тесты без БД и DB-тесты на
  `parser_test`; characterization/golden contracts; import-linter контракты;
  pyright и ruff; миграции (`upgrade()`/`downgrade()`, проверка на
  `parser_test`, никогда на рабочих данных); чек-лист перед коммитом и
  публикацией; обновление OpenWiki.

---

# Часть II. Normalization agent

Часть II описывает `normalization/src/normalization/`: `agent.py`, `batch.py`, `dream.py`,
`extraction.py`, `runtime.py`, `schemas.py`, `storage.py`, `text.py`,
`transforms.py`, `workbench.py`.

Она стоит над парсером: использует доменные модели, execution и
publication/runtime парсера. Не пересказывай parser-понятия — дай ссылку на
часть I.

## Архитектура (`normalization/architecture/`)

- `overview.md` — зачем нужна нормализация, где она в общей картине, единый
  lifecycle:
  `parser output → normalization profile → mapping rules → transforms →
  normalized fields → validation → draft → publish → replay`.
  Mermaid-диаграмма и sequence с участием parser runtime, PostgreSQL и
  workbench.
- `package-map.md` — карта `normalization/src/normalization/` по файлам: зона
  ответственности каждого и ссылка на детали.

## Концепции (`normalization/concepts/`)

- `data-model.md` — `NormalizationSnapshot`, `NormalizationProfile`,
  `NormalizationComponent`, `FieldDefinition`, `MappingRule`,
  `BoundMappingRule`, `LookupDefinition`, `TransformDefinition`, `ValueSet`,
  `ComponentBinding`, `NormalizationCondition`, `NormalizationContext`,
  `NormalizationEvidence`, `SemanticValue` (по `schemas.py`). ER-диаграмма.
  Явно: чем нормализационная модель отличается от parser-модели.
- `runtime-semantics.md` — `normalize`, `renormalize`,
  `validate_normalization`, `expand_profile_rules`, `coerce_type`,
  `TRANSFORM_IMPLEMENTATIONS`, `TransformError`: что происходит при
  нормализации, как считается provenance и где ошибки.

## Сценарии (`normalization/workflows/`)

Тот же формат, что в части I (Когда / Что происходит / Кто участвует / Что
видит / Как проверить / Mermaid).

- `normalize-one-parser.md` — одна RAW проходит parser и нормализуется по
  профилю.
- `validate-normalization.md` — какие проверки выполняет
  `validate_normalization`, что считается blocking.
- `workbench-preview.md` — workbench: preview, field search, component
  search, diff, save.
- `extraction-requirements.md` — жизненный цикл `ExtractionRequirement`:
  evidence_validated → accepted → implemented → regression_passed → active,
  а также revalidate/reject.
- `agent-suggest.md` — `agent.py`: как LLM предлагает изменения нормализации,
  какие tools доступны, где лимиты.
- `batch-dream.md` — `batch.py` (missing/stale queue, consolidated draft) и
  `dream.py` (read-only отчёт консолидации).
- `publish-normalization.md` — draft → validation → release → active
  snapshot, с rollback и unchanged.

## Интеграции (`normalization/integrations/`)

- `storage.py` → `normalization/integrations/storage.md`: ORM-модели,
  `SessionFactory`, repositories, требования и релизы.
- `parser-runtime.md` — как нормализатор использует
  `parser_registry.domain.contracts`, `engine.execute_parser`,
  `engine.validate_snapshot` и `services.runtime`. Какая зависимость
  допустима, какая была бы инверсией.

## Операции (`normalization/operations/`)

- `config.md` — конфигурация нормализатора и общих настроек, которые он
  читает.
- `troubleshooting.md` — типовые ошибки нормализации: несоответствие типа,
  transform error, отсутствующие поля, stale draft, blocking validation,
  конфликт parser/normalization snapshot.

## Гайды (`normalization/guides/`)

- `extend.md` — как добавить новый transform, lookup, value set, mapping
  rule, profile, требование или tool агента; что обновить и как проверить.
- `maintain.md` — тесты, golden-контракты, миграции, проверка на
  `parser_test`, import-границы с parser-пакетом, чек-лист перед публикацией.

---

## Правила раскрытия

- Каждая страница начинается с раздела «Зачем эта страница» на 2–4
  предложения, затем детали.
- Обзорные страницы не показывают внутренности нижних уровней: вместо этого
  ссылка.
- Не дублируй между страницами и между частями. Одна тема — одна страница.
- Заголовки должны быть навигабельными без чтения текста.
- Внутренние ссылки должны существовать: не ссылайся на удалённые страницы.

## Описание функций

Для каждой значимой функции, метода или класса:

- зачем существует: какую проблему решает, что сломалось бы без неё;
- кто вызывает и в каком сценарии (со ссылкой на workflow);
- входы и выходы: типы и смысл параметров и полей;
- ошибки: что выбрасывает, когда, как это видно снаружи;
- побочные эффекты: БД, кэш, файлы, сеть.

Группируй по модулям. Тривиальные геттеры и обёртки не описывай. Не
превращай страницу в построчный пересказ кода.

## Примеры

Несколько минимальных обезличенных примеров RAW → Layers → captures и
failure diagnosis с `failed_stage`, `failed_layer`, residual и trace.
Для нормализации: parser captures → mapping → normalized fields с одним
примером transform. Только короткие синтетические примеры.

## Требования к доказательности

- Ссылайся на конкретные файлы, классы, функции и Pydantic-модели.
- Явно разделяй текущее поведение и целевые намерения, если они следуют из
  кода.
- Не заявляй фактов, которых нет в коде.
- Не ссылайся на тесты, `webui/`, Rust или внешние документы: они вне скоупа.
- Не включай RAW-логи из `data/`, credentials, traces, большие fixtures,
  research-артефакты и секреты.
