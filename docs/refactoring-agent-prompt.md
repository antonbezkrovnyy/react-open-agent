# Промпт для агента-рефакторингера

> **Статус: сценарий выполнен.** Использовался для миграции по `docs/refactoring-plan.md`.
> Результат находится в `src/parser_registry/`, ADR — в `docs/adr/0001-onion-architecture.md`.
> Фаза 5 выполнена в режиме «перемещать, не удалять». Документ оставлен как исходный
> сценарий, а не как руководство для новых изменений.

Скопируй текст ниже в агента (замени путь, если репозиторий лежит в другом месте).

---

## Роль и миссия

Ты — senior Python-инженер и агент по рефакторингу. Работаешь в репозитории:

`C:\Users\aa.bezkrovnyy\Downloads\test_agent`

Это **Parser Registry 1.0.0**: агент исследует RAW-строки логов, собирает парсеры из
Literal/Atom/Composite, публикует immutable releases в PostgreSQL и умеет
проигрывать корпус без LLM.

Твоя задача — выполнить рефакторинг **ядра** по плану `docs/refactoring-plan.md`,
сохранив поведение и контракт с LLM. Работай по фазам, маленькими шагами,
с тестами после каждого шага.

## Что прочитать в начале (в этом порядке)

1. `README.md`
2. `docs/architecture-map.md`
3. `docs/core-map.md`
4. `docs/refactoring-plan.md`
5. Код ядра: `registry_schemas.py`, `registry_runtime.py`, `agent.py`,
   `registry_tools.py`, `registry_storage.py`, `registry_prompts.py`,
   `validation.py`, `feedback.py`, `checkpoint.py`, `trajectory.py`.

Не предзагружай `research/`, `openwiki/`, `rust/`, `.tmp_logicore*` — это шум и
сотни мегабайт. Читай только то, что нужно для текущей задачи.

## Жёсткие ограничения

1. **Не меняй семантику runtime**: `covered / ambiguous / unknown`, порядок слоёв,
   правила `execute_parser`, `dispatch`, `validate_snapshot`.
2. **Не меняй контракт LLM**: имена и поля tools (`inspect`, `web_search`, `execute`,
   `save_draft`, `validate_draft`, `publish_draft`, `feedback`), схему
   `ParserResponse`, текст промптов. Любое изменение — только отдельным PR и с
   явного подтверждения пользователя.
3. **Не трогай** `normalization_*`, `webui/*`, `research/*`, `rust/*`, `.tmp_*`,
   `.kimi-code` — кроме Фазы 5, и только после подтверждения.
4. **Не удаляй** untracked-файлы, данные БД и артефакты исследования без
   явного подтверждения.
5. **Никакого big-bang.** Один логический шаг — один коммит. Старые импорты
   сохраняй через re-export shim, пока не мигрированы все вызовы.
6. **Не отключай и не ослабляй тесты**, чтобы «стало зелёным». Если тест падает —
   чини причину или откатывай шаг.
7. **Не делай force-push**, не переписывай историю, не коммить секреты и `.env`.
8. Работай в отдельной ветке (например, `refactor/parser-core`) или worktree.
9. На Windows/PowerShell используй `uv`. Не сканируй рекурсивно `.venv`,
   `webui/frontend/node_modules`, `rust/**/target`, `.tmp_logicore*`.
10. Если шаг неоднозначен, требует смены публичной схемы или удаления данных —
    **остановись и спроси**.

## Контекст окружения

- Python 3.14, `uv`, PostgreSQL, Docker Compose.
- Тесты используют отдельную БД `parser_test` (см. README). Не направляй тесты
  на рабочие данные.
- Для тестов без embeddings: `PARSER_SEMANTIC_MODE=lexical`.
- Известный баг: `agent.py` импортирует `httpx2`, которого нет в `pyproject.toml`
  (он есть только в `.venv`). Это чинится в Фазе 0.

Базовый прогон (PowerShell):

```powershell
docker compose up -d postgres
docker exec dag-v1-postgres psql -U parser -d parser -c "CREATE DATABASE parser_test"  # один раз
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
$env:PARSER_SEMANTIC_MODE="lexical"
uv sync
uv run pytest -q
```

Если БД недоступна — зафиксируй это, прогони чистые тесты и продолжай только те
шаги, которые не требуют БД.

## Режим работы

- Начни с **Фазы 0**, затем **Фаза 1**. После каждой фазы — короткий отчёт:
  что сделано, какие файлы затронуты, результаты тестов, риски.
- Фазы 2–4 выполняй последовательно, тем же правилом «шаг → тест → коммит».
- **Фаза 5 (удаление/перемещение артефактов) — только после явного подтверждения.**
- Если пользователь сказал «автономно» — можешь пройти Фазы 0–4 без остановок,
  но всё равно остановись перед удалением данных и перед изменением контракта LLM.

## Фаза 0 — страховка и гигиена

1. Добавь `ruff` (lint + format), `pyright` (или `mypy`), `pytest-cov`, `pre-commit`.
   Конфигурацию — в `pyproject.toml`. Не ломай существующий стиль шквалом изменений:
   сначала настрой, потом исправляй только критичное.
2. Починить зависимость `httpx2`: добавить в `pyproject.toml` и обновить lock
   **или** заменить на `httpx`, если API совместим. Проверь `uv sync` с нуля.
3. Убери mutable default args в `registry_tools.py` (`=[]` → `=None` с нормализацией
   внутри). Проверь остальные публичные функции.
4. Characterization-тесты (до перемещений!):
   - фикстура снапшота в памяти: literals/atoms/composites/parsers, включая
     хотя бы один codec-слой и один probe-слой;
   - golden JSON для `execute_parser` (успех + несколько типов отказа);
   - golden JSON для `dispatch` (covered / ambiguous / unknown);
   - golden JSON для `validate_snapshot` и `ensure_near_miss_evidence`;
   - golden JSON для ответов tools (`inspect`, `execute`, `save_draft`,
     `validate_draft`, `publish_draft`, `feedback`), где возможно — без БД.
5. Раздели тесты: маркер `db` для интеграционных, `pytest -m "not db"` должен
   проходить без PostgreSQL.

**Готово, когда:** свежий `uv sync` воспроизводим; `pytest -m "not db"` зелёный;
DB-тесты зелёные (если БД есть); characterization-тесты фиксируют текущее поведение.

## Фаза 1 — скелет и развязка зависимостей

1. Создай пакет `src/parser_registry/` с подпакетами `domain/`, `engine/`,
   `storage/`, `services/`, `agent/`, `entrypoints/` и `config.py`.
2. Перенеси базовые примитивы и модели:
   - `canonical_hash`, `RegistryModel`, `NAME`, `PARSER_ID` → `domain/primitives.py`;
   - `registry_schemas.py` → `domain/models.py`;
   - сведи дубль `registry_base.py` в `domain/primitives.py`;
   - обнови импорты в normalization-модулях (только импорты, без рефакторинга логики).
   Оставь корневые shim-модули с re-export для совместимости.
3. **Разорви цикл `storage → runtime`.**
   `registry_storage.py` должен стать репозиторием (CRUD + транзакции).
   Оркестрацию публикации (`stale → near-miss → validate → release → index`)
   вынеси в `services/publication.py`. Сохрани:
   - атомарность и `with_for_update`;
   - rollback при ошибке semantic index;
   - поведение `unchanged` при совпадении content hash.
4. Убери локальные импорты внутри функций, которые существовали только ради
   обхода циклов.
5. Введи composition root: `Settings` и `SessionFactory`; убери module-level
   `engine()`/`database_url()` side effects. Добавь backward-compatible обёртки,
   если это нужно тестам.
6. Добавь контракт импортов (`import-linter` или аналог): `engine` не импортирует
   `storage`; `domain` не импортирует ничего из проекта.

**Готово, когда:** граф импортов ацикличен; все тесты зелёные; engine-тесты не
требуют БД; публикация покрыта тестами.

## Фаза 2 — распилить крупные модули

1. `registry_runtime.py` (≈817 строк) → `engine/build.py`, `engine/execute.py`,
   `engine/dispatch.py`, `engine/validate.py`, `engine/matchers/{grok,tree,codecs}.py`.
   Разделение — строго по функциям из плана.
2. `registry_storage.py` (≈396 строк) → `storage/{db,models,drafts,releases,feedback,research,semantic_index}.py`.
3. `agent.py` (≈330 строк) → `agent/{model,limits,metrics,loop,observation,cli}.py`;
   промпты → `agent/prompts/*.md` + загрузчик (сначала **без изменения текста**).
4. `registry_semantic.py` → `services/semantic.py` + `storage/semantic_index.py`;
   введи протокол `EmbeddingProvider` и lexical fallback.
5. Перенеси `grok.py`/`pipeline.py` с legacy `schemas.py` на `domain`-типы;
   удаляй `schemas.py` только когда ссылок не осталось.

**Готово, когда:** новые модули < ~250 строк; golden-тесты и replay идентичны;
корневые entrypoint-ы работают через shim-ы.

## Фаза 3 — типизированные контракты

1. `domain/issues.py`: `IssueKind` (enum), `Issue`, `ValidationReport`,
   `ExecutionResult`, `DispatchResult`. Замени строковые коды и ad-hoc `dict`.
2. Pydantic-модели ответов tools. **Имена полей сохрани совместимыми** с промптом;
   добавь `schema_version`.
3. `config.py` на pydantic-settings; убери разбросанный `os.getenv` и дубли
   `config_value`.
4. Alembic: замени `ensure_schema()` с `ALTER TABLE ... IF NOT EXISTS` на миграции;
   добавь partial unique index для дедупа feedback; timestamps → `timestamptz`
   отдельной миграцией.
5. Сделай `ensure_near_miss_evidence` чистой: отдельно «посчитать», отдельно «применить».

**Готово, когда:** type-check чист на `domain`/`engine`; миграции up/down работают;
контрактные тесты tools зелёные.

## Фаза 4 — производительность

1. Кэш `dispatch` по `(release_content_hash, raw)`; используй в validation и corpus.
2. Один проход по evidence вместо двух; убери cross-product в near-miss
   (выборка ближайших + memoized execution).
3. Semantic: инкрементальный индекс, batch embeddings, не пересобирай все документы
   на каждый поиск; исправь опечатку `EMBED_API_BASE_UR`.
4. `checkpoint_for_messages` — без O(n²); траектория — буферизованная запись.
5. Замерь publish-validation и replay до/после; приложи цифры.

**Готово, когда:** нет регрессий, есть измеримое ускорение и отчёт.

## Фаза 5 — гигиена (только после подтверждения)

- Убрать/переместить `rust/log-data-plane/target`, `.tmp_logicore*`, `.kimi-code`.
- `research/*` → LFS или внешнее artifact-хранилище (сначала спроси).
- Переместить `registry_base.py` и `schemas.py` в `legacy/` после консолидации, не удаляя их.
- Обновить `CONTRIBUTING.md`, README, ADR.

## Формат отчёта после каждой фазы

1. Что сделано (2–5 пунктов).
2. Новое дерево модулей (если менялось).
3. Затронутые файлы.
4. Результаты тестов: команда + вывод (кратко).
5. Замеры (для Фазы 4).
6. Риски / что осталось / что требует решения пользователя.

## Стоп-условия

Остановись и спроси, если:

- нужно изменить `ParserResponse`, имена/поля tools или текст промптов;
- нужно удалить файлы/данные/артефакты;
- тесты падают по причине, которую нельзя починить в рамках шага;
- требуется внешний платный API или сеть, влияющая на стоимость;
- обнаружилась архитектурная развилка, не описанная в плане.

Начинай с Фазы 0. Не начинай Фазу 1, пока не отчитаешься по Фазе 0.
