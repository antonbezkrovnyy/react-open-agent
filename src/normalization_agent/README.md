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
| `FieldDefinition` | Поле normalized-контракта (тип, описание, aliases, ValueSet) |
| `ValueSet` / `LookupDefinition` | Словари значений и конечные отображения наблюдаемого → каноническое |
| `TransformDefinition` | Детерминированная операция над capture с golden positive/negative; реализация — только код движка |
| `NormalizationComponent` + `ComponentBinding` | Переиспользуемая группа правил с абстрактными inputs; привязка к профилю |
| `NormalizationDefinition` | Профиль ровно одного `parser_id`: правила + Evidence |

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
  (`docker compose -f src/deploy/compose.yaml up -d`);
- **SearXNG** (опционально) — web_search тул с гардами обезличивания;
- **Python 3.14+** и **uv**.

## Быстрый старт

```powershell
# 1. Инфраструктура + ключи (как у парсера)
docker compose -f src/deploy/compose.yaml up -d

# 2. Окружение
cd src/normalization_agent
uv sync

# 3. Инициализация схемы и статус
uv run normalization-agent init
uv run normalization-agent status
```

Прогоны требуют БД; тесты берут `parser_test`, если `NORMALIZATION_DATABASE_URL`
(или настройка conftest через `PARSER_DATABASE_URL`) не задана:

```powershell
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
$env:PARSER_SEMANTIC_MODE="lexical"
uv run pytest -q
```

## Проверки

```powershell
uv run ruff check .                 # линтер
uv run lint-imports                 # 5 контрактов слоёв
uv run python scripts\check_error_codes.py   # закрытость каталога кодов (warning-only)
uv run python scripts\check_domain_docs.py   # полнота описаний домена
uv run pytest -q                    # полный прогон (нужен Postgres)
```

Боевой smoke на живой LLM (ритуал приёмки правок цикла/промптов):
`uv run python tmp/smoke_agent.py` — чистая БД, case-форма, JSONL-трасса.

## Слои

```
agent/entrypoints → services → {engine, storage} → domain
```

Правила форсирует import-linter (5 контрактов в pyproject, включая «Only seams
reach into parser-agent internals»: каждый шов к парсеру — greppable долг
shared-kernel). Правила правки каждого слоя — `AGENTS.md` внутри слоя
(`domain/`, `engine/`, `storage/`, `services/`), обзор — `README.md` рядом.

## CLI

`uv run normalization-agent <команда>`: `init`, `status`, `coverage`, `search`,
`inspect`, `ingest`, `normalize`, `evidence`/`evidence-list`, `research`
(+`research-search`/`research-list`/`research-show`), `batch`, `draft-save`/
`draft-publish`/`draft-list`, `release-list`, `requirement-list`/`requirement-show`/
`requirement-action`, `feedback-list`/`feedback-resolve`, `dream`/`dream-list`.

## План паритета

`src/normalization_agent/DESIGN_agent-parity.md` — чеклист приведения структуры
агента к изоморфной с parser_agent (фазы 1, 1б, 2 выполнены; остаток — в файле).
