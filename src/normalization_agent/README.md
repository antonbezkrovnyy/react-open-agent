# Normalization Agent

Агент экосистемы, следующий после парсера: превращает **captures** готового
parser-agent в **normalized**-запись — поля с типами, каноническими значениями
и полным lineage. Не трогает grammar и парсинг: вход — только результат
парсера (captures + trace), RAW доступен как доказательство Evidence, не как
источник значения (`$raw` отбракован контрактом).

## Основная идея

Нормализация — реестр таких же кирпичей, как у парсера, только другого вида:

| Модель | Что это |
|---|---|
| `FieldDefinition` | Поле normalized-контракта (тип, описание, aliases, inline `allowed_values`) |
| `LookupDefinition` | Конечное отображение наблюдаемого → каноническое |
| `TransformDefinition` | Детерминированная операция над capture с golden positive/negative; реализация — только код движка |
| `NormalizationComponent` + `ComponentBinding` | Переиспользуемая группа `Rule` с абстрактными `inputs` (имена); привязка к профилю |
| `Rule` | Правило mapping: expression `source` вида `capture:$.x`, `const:x`, `lookup:name:$.x`, `transform:name:$.x`, `meta:family`; `sources` для multi-source computed |
| `EvidenceCase` | Позитивное доказательство профиля: raw + expected normalized |
| `NormalizationDefinition` | Профиль ровно одного `parser_id`: rules + Evidence |

Кирпичи переиспользуются между профилями (search перед созданием обязателен
инструкциям модели); идентичность — content-hash, поэтому одинаковое решение
не дублируется.

Ключевые инварианты:

- **Lineage обязателен**: каждое normalized-значение имеет запись `Provenance`
  (правило, источник, transform/lookup). Значение может отсутствовать в RAW,
  но обязано быть доказано captures.
- **Вердикт выводит код, не модель**: наблюдение (case) собирается слотами,
  а вердикт (`reuse`/`extend`/`new_profile`/`blocked`) деривируется
  `services.cases.build_result` из фактов прогона.
- **Детерминизм**: движок (`engine/`) — чистая функция от снапшотов; LLM
  (`agent/`) только принимает решения через инструменты над рабочей копией.
- **Research-цикл**: наблюдение застроено на evidence парсера; публикация —
  единый гейт `services.publication` (обе валидации + атомарная переиндексация).

## Что требуется для работы

- **parser_agent** — соседний пакет (`src/parser_agent`): нормализатор читает
  его active release и исполняет парсеры через библиотечные seams;
- **LLM-провайдер** (DeepSeek/OpenAI-совместимый) — `PARSER_AI_API_KEY`/
  `EMBED_API_KEY` в `src/parser_agent/.env` (пакет общий с парсером);
- **PostgreSQL** — схема нормализатора в той же БД, свой `alembic_version`
  (`docker compose -f src/parser_agent/compose.yaml up -d`);
- **SearXNG** (опционально) — web_search тул с гардами обезличивания;
- **Python 3.14+** и **uv**.

## Быстрый старт

Для готового Parser → Normalization → Taxonomy HTTP-контура используйте корневой `compose.yaml` и
`docs/refactoring/RUNTIME.md`. Образ этого пакета запускает `normalization-api` (`POST /v1/normalize`, порт 8801).
API детерминированно исполняет active releases и читает parser snapshots заново на каждый запрос,
поэтому публикация release в другом контейнере не оставляет процесс навсегда на старой версии.
`POST /v1/research` — отдельный LLM-authoring вход с case, gated save/publish и replay; общий Gateway
вызывает его автоматически только при отсутствии normalization profile (см. `authoring="auto"`).

```powershell
# 1. Инфраструктура + ключи (как у парсера)
docker compose -f src/parser_agent/compose.yaml up -d

# 2. Окружение
cd src/normalization_agent
uv sync

# 3. Инициализация схемы и статус
uv run normalization-agent init
uv run normalization-agent status
```

Прогоны требуют БД. Тесты сами берут `parser_test` (`tests/conftest.py`), если
`PARSER_DATABASE_URL` не задан; под xdist каждый воркер получает клон
`parser_test_gwN`. Хранилище нормализатора — своя alembic-схема
(`normalization_alembic_version`) в той же БД:

```powershell
uv run alembic -c alembic.ini upgrade head    # CLI-путь миграций (тот же, что в checks/check-db.ps1)
```

## Проверки

Прогоны собраны в **just** (`justfile`, shell — PowerShell, как у парсера):

```powershell
just test             # ruff + lint-imports + коды ошибок + домен-доки + pytest -x (нужен Postgres)
just test-fast        # pytest -m "not db" -n auto (без внешних зависимостей)
just types            # pyright (в гейте Check-Fast наравне с парсером)
just contract         # import-linter: 5 контрактов слоёв и швов
just error-codes      # закрытость каталога кодов (warning-only)
just domain-docs      # полнота описаний домена
just characterization # golden движка и собранных промптов
just db               # pytest -m db (нужен just up); одним прогоном
just db-fast          # pytest -m db -n 2 (воркеры в parser_test_gwN)
just up / down / status / logs   # compose-стек (Postgres + SearXNG)
```

Ручные команды эквивалентны рецептам; тестовое окружение, если нужно явное:

```powershell
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test"
$env:PARSER_SEMANTIC_MODE="lexical"
```

Боевой smoke на живой LLM (ритуал приёмки правок цикла/промптов):
`uv run python tmp/smoke_agent.py` — чистая БД, case-форма, JSONL-трасса и
`smoke_agent.report.json` с checkpoint/final workspace, compaction и feedback.

Empty-DB acceptance на независимом replay-корпусе:

```powershell
uv run python tmp/acceptance_empty_db_replay.py --reset --run-name normalization-empty-db-cisco
```

Скрипт публикует parser fixture только с research Evidence, проверяет отсутствие
replay RAW во всех `inspect_parser` payloads, выполняет batch через общий prompt,
сохраняет/публикует только контроллером и затем в fresh process без LLM сравнивает
normalized+lineage на 1752 disjoint строках. Манифест, initial/replay summaries,
прогресс и run-specific трассы сохраняются в `tmp/`; это replay acceptance, не
доказательство unknown generalization.

## Слои

```
agent/entrypoints → services → {engine, storage} → domain
```

Правила форсирует import-linter (5 контрактов в pyproject, включая «Only seams
reach into parser-agent internals»: долг shared-kernel закрыт в 2026-12
переездом механизмов в `src/agent_core`, в allowlist остались осознанные
межпакетные интерфейсы — общий `RuntimeParser`-инстанс парсера, feedback-мост, component_items).
Правила правки каждого слоя — `AGENTS.md` внутри слоя
(`domain/`, `engine/`, `storage/`, `services/`), обзор — `README.md` рядом.

## CLI

`uv run normalization-agent <команда>`: `init`, `status`, `coverage`, `search`,
`inspect`, `ingest`, `normalize`, `evidence`/`evidence-list`, `research`
(+`research-search`/`research-list`/`research-show`), `batch`, `draft-save`/
`draft-publish`/`draft-list`, `release-list`, `requirement-list`/`requirement-show`/
`requirement-list`/`requirement-show`, `feedback-list`/`feedback-resolve`, `dream`/`dream-list`
(+`dream-show`/`dream-artifacts`/`dream-artifact`).

### Durable Dream и ingestion

- `normalization-dream [--apply] [--watch]` — durable review/apply с раздельными
  successful-only baselines, `DreamTrigger.due`, leases/retry, run-specific
  provenance и artifacts. Подробный контракт — [DREAM.md](DREAM.md).
- `normalization-ingest --parser-id ID "RAW"` — enqueue + одна обработка;
  `--enqueue-only` оставляет pending, `--watch` запускает persistent worker,
  `--list`/`--show` — read-only просмотр. Дедуп-ключ: parser_id + parser_release +
  exact RAW + validated NormalizationContext. Covered не вызывает LLM; researched
  требует exact expected/golden replay сохранённого draft до controller publish,
  submitted case и проверку exact active version/content hash после публикации.
- Синхронный `normalization-agent ingest` по-прежнему только capture evidence и
  не заменяется outbox. Модель не сохраняет/публикует напрямую: research идёт через
  существующий `AuthoringNormalization.research` controller.
- Runs/artifacts/ingestion доступны read-only через `RuntimeNormalization` и
  `services.runtime`: `get_dream_run`/`list_dream_runs`,
  `get_dream_artifact`/`list_dream_artifacts`, `get_ingestion`/`list_ingestion`.

Файловые трассы: `tmp/normalization_dream_runs/<id>/` и
`tmp/normalization_ingestion/<ingestion_id>/attempt-<attempt>-<owner>.trace.jsonl`. Они содержат видимые
messages/tool calls/results и usage metadata, но **не raw HTTP request и не
`reasoning_content`**. DB artifacts используют gzip+base64, SHA-256 и исходный
размер; retention 5 succeeded + 5 failed/dead_letter/interrupted (+pinned) удаляет
только DB payload, не metadata runs и не файлы.

Паритет структуры с parser_agent приведён к общему виду в 2026-12 (чеклист
`DESIGN_agent-parity.md` выполнен и удалён; отложенные решения — в `AGENTS.md`,
«Известные долги»).
