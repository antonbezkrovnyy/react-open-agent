# AGENTS.md — normalization_agent

Инструкции для агентов и разработчиков. Читай первым; README.md — что это и
зачем, этот файл — как здесь работать.

## Стек

- **Python 3.14+**, менеджер — **uv** (зависимости только через pyproject.toml);
- **pydantic v2** — доменные модели, валидаторы `@model_validator(mode="after")`;
- **SQLAlchemy 2.0** + **Alembic** (собственная схема и `alembic_version`),
  **PostgreSQL 16** (`src/deploy/compose.yaml`, 127.0.0.1:55432);
- **LangChain / LangGraph + langchain-deepseek** — LLM-цикл (механизмы модели/
  метрик переиспользуются от parser_agent через seams);
- **httpx** — SearXNG и embedding-endpoint (сетап ключей общий с парсером:
  `src/parser_agent/.env`);
- Качество: **ruff** (line-length 120, target py314), **import-linter**.

## Слои: жёсткое правило

```
agent/entrypoints → services → {engine, storage} → domain
```

Пятый контракт — «Only seams reach into parser-agent internals»: заглядывать
в чужой пакет можно только через `ignore_imports`-allowlist в pyproject,
каждый шов помечен `TODO(shared-kernel)`. Нарушение контракта — падение
линтера, не обсуждается.

Принцип ответственности: **домен — форма и идентичность (content-id,
инварианты), engine — смысл правил (детерминизм, lineage), storage —
персистентность, services — оркестрация и деривации, agent — решение LLM.**

Правила правки слоя — `AGENTS.md` внутри слоя; домен/движок/хранилище/сервисы
описаны, агентский контур — `agent/README.md`.

## Как проверять изменения

Из `src/normalization_agent` (полный прогон требует Postgres):

```powershell
$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
$env:PARSER_SEMANTIC_MODE="lexical"
uv run ruff check .
uv run lint-imports
uv run pytest -q
uv run python scripts\check_error_codes.py    # warning-only, llm-код без recovery — блок
uv run python scripts\check_domain_docs.py
```

Правки цикла/промптов — **обязателен боевой smoke на живой LLM**:
`uv run python tmp/smoke_agent.py` (чистая БД, кейс-форма до submitted,
JSONL-трасса в `tmp/`). Golden-промпты после правки схем/инструкций
перезаписываются осознанно: `$env:NORMALIZATION_WRITE_PROMPT_GOLDENS="1"`.

## Ключевые контракты (ломать нельзя без перевёрстки тестов)

- **Вердикты доменные**: `reuse`/`extend`/`new_profile`/`blocked`; выводит код
  (`services.cases.build_result`), модель их не объявляет — в `CaseForm` слота
  verdict нет.
- **`$raw` запрещён контрактом**: нормализатор читает captures; parser metadata
  закрыт списком `parser_id`/`family`/`parser_release`.
- **`publish_draft` — единственный путь в релиз**; переиндексация семантики —
  в той же транзакции публикации.
- **Модель не сохраняет и не публикует**: `save_draft`/`publish_draft` ей не
  передаются; публикация — контроллер после независимой валидации.
- **Коды ошибок — публичный контракт** (доходят до LLM): новый код = запись в
  `ERROR_CATALOG` + bare-литерал в тестах; инструментальные коды тулов —
  `TOOL_ERROR_CODES` (граница сверяет с каталогом).
- **Промпт модели — собранный текст** (`prompts/__init__.py`): правка схемы или
  инструкции меняет golden; `prompt_hash` в трассе идентифицирует промпт прогона.
- **Мутируемость инструмента — метаданные** (`RegistryTool.mutates`), kill-guard
  убивает прогон только на повторяющейся мутации.

## Известные долги (зафиксировано, не делать молча)

- **Seams к parser_agent** (`model`, `metrics`, `websearch`, `semantic`,
  `runtime`, `workbench`, primitives) — greppable долг общего ядра
  (`TODO(shared-kernel)` в pyproject), вынесение в общий пакет — общее решение.
  **Уже вынесено в `src/agent_core`** (trajectory, механизмы промптов, движки
  чекеров, compaction): общее ядро механизмов — общий пакет, а не шов в чужой пакет.
- **Compaction истории наблюдения — реализована обоими агентами (2026-12).**
  Механика — `agent_core.compaction` (fold только в model-запросе, история и
  трасса полные), конфиг — env-таблица каждого агента
  (`NORMALIZATION_AGENT_COMPACT_KEEP_ROUNDS` default 6 / `..._PREVIEW` default
  160; выключить — значение больше раундов прогона). Факт свёртки — событие
  `compaction` в трассе. Ждёт боевого замера экономии на равных прогонах.
- **`check_error_codes` показывает непокрытые коды (warning)** — новые коды
  пинать bare-литералом сразу, старый долг не наращивать.
- **Фидбеки модели после живых прогонов** — смотреть ящик
  (`feedback-list`/`list_feedback`) после каждого smoke, иначе жалобы теряются
  вместе с пересозданной тестовой БД; вечная память — трассы.
