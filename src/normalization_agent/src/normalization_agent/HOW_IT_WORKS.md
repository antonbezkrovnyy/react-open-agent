# Как работает normalization_agent

> Подробный обзор архитектуры, слоёв, потоков данных и ключевых контрактов.
> Для понимания предполагается знакомство с `README.md` пакета и `AGENTS.md`.

---

## 1. Что делает агент

**Normalization agent** превращает результат работы parser agent — **captures** — в **normalized-запись**: поля с типами, каноническими значениями и полным lineage.

Ключевые ограничения:

- Вход — только `captures` + `parser metadata`. **RAW недоступен** (`$raw` отбракован валидатором домена).
- Вердикт наблюдения (`reuse` / `extend` / `new_profile` / `blocked`) **выводит код**, не модель.
- Движок — **детерминированная чистая функция** от snapshots + raw.
- LLM только принимает решения через инструменты над рабочей копией; сохранение и публикация — контроллер.

---

## 2. Архитектура слоёв

```
entrypoints/cli.py          # CLI-адаптер
        │
        ▼
agent/                      # LLM-контур: ReAct-цикл, инструменты, промпты
        │
        ▼
services/                   # Оркестрация: workbench, cases, publication, runtime
        │
        ├──────────────┐
        ▼              ▼
    engine/         storage/      # Движок: нормализация, валидация    # Персистентность
        │              │
        ▼              ▼
    domain/         parser_agent   # Доменные модели + primitives     # Active release парсеров
```

Жёсткое правило слоёв (форсирует `import-linter`):

```
agent/entrypoints → services → {engine, storage} → domain
```

Домен ничего не знает про БД/LLM/сеть. Storage не знает про engine/agent. Engine не делает I/O.

---

## 3. Домен (`domain/`)

### 3.1. Кирпичи реестра (`domain/models/registry.py`)

| Сущность | Роль |
|---|---|
| `FieldDefinition` | Схема одного normalized-поля: имя, тип, описание, aliases, inline `allowed_values`. |
| `LookupDefinition` | Отображение наблюдаемого → каноническое с политикой `on_unknown`. |
| `TransformDefinition` | Контракт на детерминированную операцию; реализация только в `engine/transforms.py`. |
| `NormalizationComponent` | Переиспользуемая группа `Rule` с абстрактными `inputs` (список имён). |
| `ComponentBinding` | Привязка компонента к профилю: `logical_name` → capture JSON Pointer. |
| `Rule` | Правило mapping: expression `source` вида `capture:$.x`, `const:x`, `lookup:name:$.x`, `transform:name:$.x`, `meta:family`; `sources` для multi-source computed. |
| `Condition` | Условие применимости правила (`equals`/`one_of`/`present` по capture JSON Pointer). |
| `EvidenceCase` | Golden-тест профиля: raw + expected normalized. |
| `NormalizationDefinition` | Профиль ровно одного `parser_id`: rules + evidence + контракт выхода. |
| `NormalizationSnapshot` | Снимок всего реестра нормализации одной версии. |
| `Provenance` / `NormalizationResult` | Lineage каждого значения и результат движка. |

Идентичность кирпичей — content-hash (`identified()`), порядок в коллекциях не значим.

### 3.2. Форма наблюдения (`domain/models/case.py`)

- `ObservationCase` — живой объект наблюдения за одной строкой.
- `CaseForm` — слоты, заполняемые моделью: `draft_id`, `reason`, `limitations`, `submitted_result`.
- `CaseResult` — итог с вердиктом, который выводит код (`services.cases.build_result`).

В `CaseForm` **нет слота `verdict`** — это ключевой контракт.

### 3.3. Остальные модели

- `models/transformations.py` — `TransformationRequirement`: typed semantic capability, evidence и durable replay/read-back.
- `models/response.py` — `NormalizationResponse`: финальный ответ модели; обязан нести `state_hash` последнего `validate_draft`.
- `models/dream.py` — `DreamDiscoveryResponse`: находки discovery-прогона.
- `models/tool_results.py` — `ToolResult`: маркерная обёртка ответов инструментов.
- `models/errors.py` — `ERROR_CATALOG`: единый источник правды кодов ошибок (публичный контракт для LLM и web).

---

## 4. Движок (`engine/`)

### 4.1. `engine/normalize.py`

Функция `normalize(parser_snapshot, normalization_snapshot, parser_id, raw, context)`:

1. Находит парсер в `parser_snapshot`.
2. Выполняет `execute_parser(...)` — получает captures + trace.
3. Проверяет, что присланные `captures`/`trace` совпадают с фактическим прогоном.
4. Находит профиль для `parser_id`.
5. Проверяет `parser_release` и `parser_schema_version`.
6. Разворачивает `ComponentBinding` в `Rule` (`expand_profile_rules`).
7. Применяет правила с учётом `conditions`, `priority`, `conflict_policy`.
8. Для каждого значения строит `Provenance`.
9. Проверяет `required_fields`.
10. Возвращает `NormalizationResult`.

### 4.2. `engine/transforms.py`

```python
TRANSFORM_IMPLEMENTATIONS = {
    "lowercase_v1": lowercase_v1,
    "to_integer_v1": to_integer_v1,
    "bsd_timestamp_no_year_v1": bsd_timestamp_no_year_v1,
    "bsd_timestamp_with_year_v1": bsd_timestamp_with_year_v1,
    "timestamp_parts_v1": timestamp_parts_v1,
}
```

Реализации добавляет **только код-владелец**. Модель может только ссылаться на существующие `implementation`. Нехватка операции → `unsupported_transform` / Capability Feedback.

### 4.3. `engine/validate.py`

`validate_normalization(parser_snapshot, normalization_snapshot)` — валидация релиза:

- уникальность кирпичей и профилей;
- корректность content-id;
- разрешение ссылок (field/lookup/transform/component);
- типовая совместимость;
- воспроизводимость positive/negative evidence;
- наличие lineage.

Возвращает список issues; пустой список = OK.

---

## 5. Сервисы (`services/`)

### 5.1. `services/workbench.py`

- `build_normalization_snapshot` — сборка snapshot из base + updates.
- `normalization_work` — рабочая копия под scoped `parser_id`.
- `inspect_parser` — информация о парсере + его компонентах + текущем профиле.
- `search_*` / `inspect_definition` — семантический/лексический поиск по кирпичам.
- `preview` — детерминированный прогон локальной work на строке.
- `validate_work` / `save_work` / `publish_work` — жизненный цикл черновика.

### 5.2. `services/cases.py`

Оркестрация формы наблюдения:

- `start_case` — создать наблюдение.
- `fill_form` / `attach_draft` — заполнить слоты.
- `derive_verdict` / `build_result` — **деривация вердикта кодом**:
  - active release даёт ожидаемый выход → `reuse`;
  - есть pending черновик → `extend` (если профиль был) / `new_profile` (если не был);
  - не доказано → `blocked`.
- `case_status` — заполненность формы, следующий шаг и `workspace` с
  parser/release/base/state hash, code-derived verdict, outstanding и
  working/published draft; источник — только persisted active release и
  приложенный draft, не несохранённая session work.
- `mark_submitted` — финализировать case.
- `cleanup_stale_cases` — GC устаревших open-кейсов.

### 5.3. `services/publication.py`

`publish_draft(draft_id)` — **единственный путь снапшота в релиз**:

1. stale-проверки (`base_release`, `parser_release`).
2. Валидация active release парсеров (`validate_snapshot`).
3. Валидация normalization snapshot (`validate_normalization`).
4. Атомарная транзакция:
   - создание `NormalizationReleaseRecord`;
   - обновление `active_release` metadata;
   - переиндексация семантического индекса;
   - пометка черновика `published`.
5. При падении индекса — rollback, черновик остаётся unpublished.

### 5.4. `services/runtime.py`

`RuntimeNormalization` — фасад для entrypoints/web:

- `status` — состояние релизов, профилей, feedback.
- `ingest` / `evidence` / `evidence_list` — работа с evidence.
- `search` / `inspect` / `research_search` — поиск.
- `coverage` — покрытие профилей и очередь.
- `normalize` / `normalize_evidence` — прогон движка.
- `dream_trigger` — проверка, не пора ли запускать Dream.

### 5.5. `services/authoring.py`

`AuthoringNormalization.research` — запуск исследования (researcher внедряется сверху,
services не знает про LLM), durable case/research и save/publish gates.

### 5.6. Остальные сервисы

- `services/research.py` — сбор evidence; без успешного `execute_parser` research не стартует.
- `services/transformations.py` — единый controller semantic requirements, Parser escalation и bundled replay.
- `services/semantic.py` — индекс и hybrid-поиск; честный `mode` в каждом ответе.
- `services/batch.py` — детерминированная очередь покрытия.
- `services/dream.py` — read-only dream-отчёты и компакты.
- `services/maintenance.py` — обслуживание реестра.
- `services/parser_registry.py` — единый шов чтения active release парсеров.

---

## 6. Агент (`agent/`)

### 6.1. Цикл (`agent/loop.py`)

`run_suggest(message, raw, parser_id, ...)` запускает ReAct-цикл LangChain/LangGraph:

- **Бюджеты**: лимиты на model/tool вызовы и время (`agent/limits.py`).
- **Compaction**: свёртка старых tool-результатов и больших arguments AI tool
  calls (`fold_calls=True`) только в model-запросе (`agent_core.compaction`);
  история и трасса остаются полными.
- **Kill-guard**: убийство прогона при повторяющейся **мутирующей** операции (`RegistryTool.mutates`).
- **Submit-гейт**: финальный ответ не принимается, пока case `open`; модель обязана вызвать `submit(case_id)`.
- **Runner-feedback контур**: провал runner-проверок → blocking feedback.
- **Checkpoint**: периодические MEMORY не более 8 строк с attempt ledger и
  workspace. Персистентный статус дополняется текущей `session.candidate()` со
  статусом `unsaved`, если её hash отличается; событие `trajectory_checkpoint`
  пишется callback-ом и при `invoke` без custom stream.
- **Трасса**: JSONL через `TrajectoryRecorder`.

### 6.2. Инструменты (`agent/tools.py`)

26 инструментов, включая:

- `inspect_parser`, `execute_parser` — информация о парсере и прогон строки.
- `search_*` — поиск кирпичей реестра.
- `upsert_*` — изменение локальной work-копии.
- `preview_normalization`, `validate_draft` — прогон и валидация.
- `request_extraction` — запрос к парсеру.
- `report_capability_feedback` — structured capability feedback.
- `set_case`, `case_status`, `submit` — работа с формой наблюдения.

Мутируемость инструмента — метаданные (`mutates`), не множество имён.

### 6.3. Сессия (`agent/session.py`)

`NormalizationSession` — локальная рабочая копия для одного прогона:

- `work` — локальные изменения кирпичей.
- `candidate()` — сборка `NormalizationSnapshot` из active + work.
- `upsert_*` — валидация и merge в `work`.
- `save` / `validate` / `preview` — делегаты в `services/workbench`.
- `report` / `failed` — контур feedback и защита от валидационных петель.

### 6.4. Промпты (`agent/prompts/`)

- `system_prompt()` — стабильная инструкция, vendor-neutral
  `registry_examples.md` (capture mapping, transforms, parser FieldSpec
  conditions, state_hash/verdicts/metadata) + JSON-схема `NormalizationResponse`.
- `observation_prompt(...)` — короткие dynamic facts и untrusted строка в
  `<log>` с литералом `case_id=<id>`; общий протокол остаётся в system.
- `prompt_hash` — идентифицирует промпт прогона в трассе.

### 6.5. Прочее

- `agent/validation.py` — разбор и сверка финального ответа.
- `agent/middleware.py` — метрики модели.
- `agent/discovery.py` / `agent/dream.py` / `agent/localization.py` — Dream-оркестрация.
- `agent/batch.py` — прогон очереди покрытия.

---

## 7. Хранилище (`storage/`)

Слой персистентности. Ключевые таблицы (Alembic-миграции в `migrations/`):

- `NormalizationReleaseRecord` — опубликованные релизы.
- `NormalizationDraftRecord` — черновики.
- `NormalizationMetadataRecord` — active release pointer.
- `NormalizationCaseRecord` — формы наблюдения.
- `NormalizationResearchRecord` — исследования.
- `NormalizationEvidenceRecord` — собранные evidence.
- `TransformationRequirementRecord` — typed transformation requirements и durable checkpoints.
- `NormalizationFeedbackRecord` — feedback (capability, runner, blocking).
- `NormalizationDreamRunRecord` — прогоны Dream.

Storage не зависит от engine/agent/services; репозитории — чистая персистенция.

---

## 8. Точки входа (`entrypoints/cli.py`)

CLI-команды (`normalization-agent <команда>`):

- `init`, `status`, `coverage`
- `search`, `inspect`
- `ingest`, `normalize`
- `evidence`, `evidence-list`
- `research`, `research-search`, `research-list`, `research-show`
- `batch`
- `draft-save`, `draft-publish`, `draft-list`
- `release-list`
- `requirement-list`, `requirement-show`
- `feedback-list`, `feedback-resolve`
- `dream`, `dream-list`

---

## 9. End-to-end потоки

### 9.1. Одиночный case (LLM-прогон)

```text
1. Контроллер: start_case(parser_id, raw, context)
   → создаёт ObservationCase в БД.

2. Контроллер: run_suggest(message, raw, parser_id, case_id)
   → создаёт NormalizationSession с work=active snapshot.

3. LLM-цикл:
   - execute_parser(raw) → captures.
   - inspect_parser / search_* → изучает реестр.
   - upsert_* → правит локальную work.
   - preview_normalization(raw) → проверяет результат.
   - validate_draft() → проверяет весь snapshot.
   - set_case(case_id, reason=..., draft_id=...) → заполняет форму.
   - submit(case_id) → build_result + mark_submitted.

4. Контроллер: если есть draft и allow_save — save_work → draft_id.
   Если allow_publish — publish_draft(draft_id).
```

### 9.2. Публикация черновика

```text
1. publish_draft(draft_id)
2. Проверка stale (base_release, parser_release)
3. validate_snapshot(parser_snapshot)
4. validate_normalization(parser_snapshot, candidate_snapshot)
5. Транзакция:
   - INSERT NormalizationReleaseRecord
   - UPDATE active_release metadata
   - index_snapshot(session, snapshot)
   - UPDATE draft.status = published
6. Rollback при любом падении индекса
```

### 9.3. Capability feedback

```text
1. Модель пытается upsert_transform с несуществующим implementation.
2. session.upsert_transform проверяет TRANSFORM_IMPLEMENTATIONS.
3. Возвращает {"ok": false, "error": "unsupported_transform", "stop_required": true}.
4. Автоматически вызывается capability_problem(...) → запись в NormalizationFeedbackRecord.
5. Прогон останавливается.
6. Оператор видит feedback через normalization-agent feedback-list.
7. Код-владелец добавляет implementation в engine/transforms.py.
```

### 9.4. Parser extraction requirement

```text
1. Модель видит, что парсер не извлекает нужный capture.
2. Вызывает request_extraction(requirement, summary, blocking=True).
3. Создаётся только Parser-owned ExtractionRequirement в статусе pending; evidence
   при необходимости выводится из golden tests.
4. Parser controller переводит pending → running → succeeded только после
   исследования, нового release и exact golden replay/read-back.
5. Dream закрывает Normalization feedback по Parser succeeded на текущем release.
6. Нормализатор строит правила на новом capture через transformation contour.
```

---

## 10. Ключевые контракты и инварианты

| Контракт | Почему важен |
|---|---|
| **RAW запрещён** | Нормализатор — не парсер; lineage требует capture-источников. |
| **Вердикт выводит код** | Модель не объявляет вердикт; решает факт прогона на active release + черновик. |
| **Lineage обязателен** | Каждое normalized-значение имеет `Provenance`. |
| **Детерминизм движка** | Тот же вход → тот же `normalized` + `lineage` + `errors`. |
| **Publish — единственный путь в релиз** | Атомарная транзакция с переиндексацией. |
| **Модель не публикует и не сохраняет** | `save_draft`/`publish_draft` ей не передаются; это контроллер. |
| **Коды ошибок — публичный контракт** | Каждый код в `ERROR_CATALOG` + bare-литерал в тестах. |
| **Transform-ы — capability движка** | Модель не выдумывает реализации; нехватка → feedback. |

---

## 11. Интеграция с parser_agent

Нормализатор зависит от парсера:

- `parser_registry.load_active()` — active release парсеров.
- `execute_parser(snapshot, parser, raw)` — исполнение парсера.
- `parser_output_contract(parser, version)` — схема captures.
- `pointer_value(captures, path)` — чтение capture по JSON Pointer.
- `component_items(...)` — рантайм-форма компонентов парсера.
- `validate_snapshot(...)` — валидация парсерного релиза.

Швы к парсеру осознанные и задокументированы в `pyproject.toml` (`ignore_imports`).

---

## 12. Глоссарий

| Термин | Значение |
|---|---|
| **Active release** | Текущий опубликованный релиз реестра (парсера или нормализатора). |
| **Draft** | Черновик релиза; проходит валидацию перед публикацией. |
| **Evidence** | Golden-тест: raw + expected normalized; доказательство профиля. |
| **Lineage** | `Provenance`: происхождение каждого normalized-значения. |
| **Profile** | `NormalizationDefinition`: профиль нормализации одного `parser_id`. |
| **Registry brick** | Любая из сущностей реестра: field, lookup, transform, component, profile. |
| **Snapshot** | `NormalizationSnapshot`: полный снимок реестра одной версии. |
| **Verdict** | `reuse`/`extend`/`new_profile`/`blocked`; выводится кодом. |
| **Work** | Локальная рабочая копия реестра внутри LLM-прогона. |

---

## 13. Что дальше

Для практической работы:

1. Поднимите инфраструктуру: `docker compose -f src/parser_agent/compose.yaml up -d`.
2. Инициализируйте схему: `uv run normalization-agent init`.
3. Изучите активный релиз: `uv run normalization-agent status`.
4. Запустите боевой smoke: `uv run python tmp/smoke_agent.py`.

Для изменений помните ритуалы:
- правка домена → `check_domain_docs.py`, `test_prompt_golden.py`;
- правка движка → `test_normalization.py`, smoke обоих потребителей;
- правка цикла/промптов → боевой smoke на живой LLM;
- новый код ошибки → `ERROR_CATALOG` + bare-литерал в тестах.
