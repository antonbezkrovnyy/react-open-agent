# AGENTS.md — parser_agent

Инструкции для агентов и разработчиков, работающих с этим репозиторием.
Читай этот файл первым. README.md — что это и зачем; этот файл — как здесь работать.

## Стек

- **Python 3.14+**, пакетный менеджер — **uv** (не pip; зависимости только через
  `pyproject.toml` + `uv sync` / `uv add`);
- **pydantic v2** — все доменные модели; валидаторы `@model_validator(mode="after")`;
- **SQLAlchemy 2.0** (Mapped-стиль) + **Alembic** — слой хранения; **PostgreSQL 16**
  (JSONB-вариант JSON для portable-кода);
- **LangChain / LangGraph + langchain-deepseek** — LLM-цикл; модель DeepSeek
  (OpenAI-совместимый API), эмбеддинги — отдельный endpoint;
- **regex** (НЕ стандартный `re`) — все паттерны: именованные группы, ресурсные лимиты;
- **httpx** — HTTP-клиенты (SearXNG, LLM API);
- Инфраструктура: `docker compose` в `src/deploy/compose.yaml` (Postgres 16 на
  127.0.0.1:55432, SearXNG на 127.0.0.1:58080); ключи LLM/embeddings (`PARSER_AI_API_KEY`,
  `EMBED_API_KEY`) — в `.env`, выдаёт владелец проекта;
- Качество: **ruff** (line-length 120, target py314), **pyright**, **import-linter**
  (контракты слоёв — см. ниже), **pre-commit**.

## Слои: жёсткое правило

Код построен по луковичной архитектуре; **зависимость наружу запрещена**:

```
agent/entrypoints → services → {engine, storage} → domain
```

| Слой | Каталог | Может импортировать |
|---|---|---|
| Домен | `domain/` | только pydantic (внутри проекта — ничего) |
| Исполнение | `engine/` | domain, config |
| Персистенция | `storage/` | domain, config |
| Оркестрация | `services/` | domain, engine, storage, config |
| Внешний контур | `agent/`, `entrypoints/` | всё выше |

Правила форсируются **import-linter** (4 контракта в `[tool.importlinter]`
pyproject.toml: «Domain is independent», «Engine does not depend on outer layers»,
«Storage does not depend on application layers», «Services do not depend on adapters
above them»). Нарушение контракта — падение линтера, не обсуждается.

Принцип разделения ответственности: **домен гарантирует форму и идентичность
(структурные инварианты, хэши), engine — смысл (семантика правил), storage —
персистентность, services — оркестрацию, agent — решение LLM.** Новые структурные
правила — в валидаторы моделей; новые семантические — в движок; не наоборот.

Правила правки слоя — в `AGENTS.md` внутри слоя (сейчас: `domain/AGENTS.md`,
`engine/AGENTS.md`, `services/AGENTS.md`, `storage/AGENTS.md`); этот файл — про
весь пакет.

## Как проверять изменения

Прогоны собраны в **just** (`src/parser_agent/justfile`). Shell для рецептов —
PowerShell (работает на Windows; под Linux/macOS при необходимости поменяй
`set shell` в начале justfile).

**Важно**: полный прогон (`just test`) требует поднятой инфраструктуры (Postgres,
SearXNG). Тесты автоматически устанавливают `PARSER_DATABASE_URL` на локальную тестовую БД
(`parser_test`), если переменная не задана через окружение. Для быстрой проверки без
внешних зависимостей используй `just check` или `just lint`.

- **Быстрая проверка** (разработка, без БД):

  ```powershell
  just check      # ruff + один тест (test_registry.py)
  just lint       # только ruff
  just contract   # только import-linter (контракт слоёв)
  ```

- **Полный прогон** (обязателен после любой правки, требует `just up` и `.env`):

  ```powershell
  just up         # поднять Postgres + SearXNG
  just test       # ruff + import-linter + pytest -x
  ```

  Полный `pytest` обязателен: в проекте много characterization/golden-тестов
  (`tests/test_characterization.py` + фикстуры) — они ловят «случайное» изменение
  поведения, которое иначе unnoticed пройдёт.

- **Docker-инфраструктура**: `just up` / `just down` / `just status` /
  `just logs` / `just up-check` (поднять + дождаться готовности Postgres).

- **Контракт кодов ошибок**: `just error-codes` — сверяет каталог
  (`domain/models/errors.py`, `ERROR_CATALOG`; KNOWN_ERROR_CODES скрипта
  генерируется из него) с тестами и golden-фикстурами; непокрытый код —
  предупреждение (не блокирует, но указывает на незакрытый контракт).
  llm-код без `recovery` — блокирует.

- **БД-тесты**: интеграционные тесты помечены `@pytest.mark.db` и сбрасывают
  изолированную БД `parser_test` (`just db`). Без поднятого Postgres не работают —
  сначала `just up`; не отключай маркер «чтобы прошло».

## Контракт кодов ошибок (принцип)

Коды ошибок валидаторов и движка (`contract_source_mismatch:…`, `layer_dependency_cycle`,
`ambiguous_remainder_consumers` и т.п.) — **публичный контракт**: они сериализуются,
сохраняются в БД и доходят до LLM как recoverable-подсказки. Меняешь код/формат —
обязательно проверь consumers (поиск по строке кода) и зафиксированные golden-файлы.
То же касается форматов статусов (`covered/ambiguous/unknown`, `parsed/rejected`).

Детерминированная проверка: `just error-codes` — скрипт `scripts/check_error_codes.py`
сверяет каталог `ERROR_CATALOG` (`domain/models/errors.py` — единый источник правды,
список скрипта генерируется из него) с тестами и golden-фикстурами. Непокрытый код —
предупреждение (не блокирует прогон, но указывает на незакрытый контракт). llm-код
(доходит до модели) без `recovery` — блокирует. Новый код ошибки: добавь запись в
`ERROR_CATALOG` и bare-литерал в тесты/golden-фикстуры.

## Известные долги (зафиксировано, не делать молча)

- **Compaction истории наблюдения** — не реализована, отложена владельцем осознанно.
  `agent/loop.py` на каждом model-call пересылает модели всю историю прогона
  (каждый tool-результат дословно). Замер боев case-form на чистой БД
  (`tmp/smoke_clean_db*.trace.jsonl`, 2026-12): тяжёлое наблюдение — 38–40 вызовов,
  ~1.6–1.8M input-токенов при пике 87K из окна 138K; дробление `save_draft` под
  лимит 16K output этот расход увеличило втрое. Рычаг: детерминированная свёртка
  старых tool-результатов при сборке `messages` (ответы инструментов типизированы —
  «что выбросить» решается кодом, не LLM; ожидаемо ×2–3 экономии input). Осторожно:
  меняет текст, который видит модель, — characterization-пины цикла перепишутся;
  не путать с `compact_snapshot` (сжатие реестра, другое).