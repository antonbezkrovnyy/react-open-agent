# Parser Agent

Агент экосистемы автоматического исследования телеметрии. Отвечает за
**парсинг поступающих строк телеметрии** (log-сообщений сетевых устройств и сервисов):
превращает сырую строку в структурированную запись с именованными полями.

## Основная идея

Агент способен **написать полноценное регулярное выражение под конкретный тип строк** —
но не «одним куском», а собирая его из переиспользуемых проверенных кирпичиков:

| Модель | Что это | Пример |
|---|---|---|
| **Literal** | набор литеральных значений + негативные примеры | `SYSLOG-5`, `FW-THREAT` |
| **Atom** | простой именованный regex с примерами | `ipv4_addr`, `msg_id` |
| **Composite** | композиция кирпичиков через ссылки `%{имя}` | `cef_header`, `timestamp` |
| **ParserDefinition** | цепочка слоёв из literal/atom/composite/кодеков (CEF, JSON, CSV, KV) | парсер под конкретный тип строк |

Каждый кирпичик — это не просто regex: у него есть **позитивные и негативные примеры**,
которые прогоняются движком при сборке. Кирпичик с проверенными примерами переиспользуется
во многих парсерах — поэтому реестр со временем растёт как база знаний, а не как свалка
регулярок.

Парсеры сгруппированы в **семейства** (`family`) — по источнику или формату строк
(например, `cisco.*`, `juniper.*`). Внутри семейства парсеры переиспольжают одни и те же
кирпичики; у семейства может быть описание области и границ применимости (`family_descriptions`
в снапшоте). Имя парсера кодирует принадлежность семейству через dot-separated структуру
(`cisco.firewall.syslog`).

### Язык описания и target-режимы

Native grammar — **встроенная**: Literal/Atom/Composite и слои парсера определяются
pydantic-моделями домена (`domain/models/`: registry.py — реестр, research.py — ответы
агента), а исполняются движком (`engine/`, regex + собственный tree-matcher).

Standalone controller требует явный `target_mode=native|mp` через `--target-mode` или
`PARSER_TARGET_MODE`; неявного `native` нет. В режиме `mp` агент дополнительно работает с
`formula.xp` через независимый `mp_siem_sdk`: компиляция и replay выполняются только
официальными `rcc` и `normalizer-cli`. Собственного XP интерпретатора у parser_agent нет;
MP formula не заменяет Native Registry. Coordinated — отдельный integration workflow в
`src/coordinated_workflow`, а не третий standalone mode. Границы описаны в `AGENTS.md` и
`REFERENCE.md`.

## Что требуется для работы

- **LLM-провайдер** (DeepSeek / OpenAI-совместимый API) — ключи `PARSER_AI_API_KEY`
  и `EMBED_API_KEY` в `.env` (выдаёт владелец проекта). Используется
  для исследования незнакомых форматов и генерации описаний;
- **PostgreSQL** — хранение реестра (релизы, drafts, feedback, research, эмбеддинги).
  Поднимается через parser-local `compose.yaml`;
- **SearXNG** — внешний поиск документации форматов из того же standalone Compose.
  RAW-строки при поиске обезличиваются;
- **Python 3.14+** и **uv** — окружение и зависимости проекта.

Полный цикл исследования и публикации (LLM + БД) без этих сервисов не запустится:
БД обязательна. Детерминированная часть (dispatch, execute) от LLM не зависит,
но реестр хранится в БД — без неё агент не работает.

## Быстрый старт

Примеры ниже — для Windows (PowerShell). Под Linux/macOS команды те же,
замените `copy` на `cp` и пути на POSIX-вид.

```powershell
cd src/parser_agent
copy .env.example .env
# В .env обязательно выберите PARSER_TARGET_MODE=native или mp и заполните ключи.

# Полный standalone stack: PostgreSQL + SearXNG + HTTP API + ingestion worker
docker compose --env-file .env -f compose.yaml build api
docker compose --env-file .env -f compose.yaml up -d

# Синхронно исполнить active release без LLM/case/outbox (parser_id опционален)
$parse = @{ raw = "<RAW-строка>"; parser_id = $null } | ConvertTo-Json
Invoke-RestMethod -Uri http://127.0.0.1:8800/v1/parse -Method Post -Body $parse -ContentType "application/json"

# Или принять RAW через persistent authoring ingestion (ответ содержит ingestion_id)
$body = @{ raw = "<RAW-строка>" } | ConvertTo-Json
Invoke-RestMethod -Uri http://127.0.0.1:8800/v1/observations -Method Post -Body $body -ContentType "application/json"
Invoke-RestMethod -Uri http://127.0.0.1:8800/v1/observations/<ingestion_id>

# Разовый CLI в том же образе
docker compose --env-file .env -f compose.yaml run --rm cli --target-mode native "<RAW-строка>"
```

Локальный вариант без контейнерного образа:

```powershell
uv sync
uv run parser-agent --target-mode native "<RAW-строка>"
uv run parser-api
```

CLI-точки входа: `parser-agent` (агент), `parser-corpus` (пакетный прогон по корпусу),
`parser-dream` (запуск Dream), `parser-ingest` (persistent ingestion outbox), `parser-api`
(HTTP API + persistent worker, отключаемый настройкой), `parser-analyze` (read-only trace/feedback analysis),
`parser-visualize` (HTML-визуализация реестра). Подробный формат аргументов —
`uv run <command> --help`. Все настройки и hardcoded defaults собраны в `SETTINGS.md`.

## Как это работает

```mermaid
flowchart TD
    RAW[RAW-строка телеметрии] --> DISPATCH{Dispatch<br/>движок + кэш}
    DISPATCH -->|covered| FIELDS[Структурированные поля<br/>без LLM]
    DISPATCH -->|ambiguous| DIAG[Диагностика:<br/>какие парсеры подошли]
    DISPATCH -->|unknown| AGENT[LLM-агент]

    subgraph Агентный цикл
        AGENT --> CASE[case-форма:<br/>серверная форма наблюдения<br/>case_id в начале задания]
        CASE --> INSPECT[inspect:<br/>реестр и причины непокрытия]
        INSPECT --> SEARCH[web_search:<br/>документация формата<br/>SearXNG, RAW обезличен]
        SEARCH --> EXEC[execute:<br/>пробные кирпичики на строке]
        EXEC --> DRAFT[save_draft → validate_draft]
        DRAFT --> PUBLISH[publish_draft]
        PUBLISH --> FILL[set_case:<br/>описание, обоснование,<br/>research-отчёт в форму]
        FILL --> SUBMIT[submit:<br/>гейт + итог собирает система]
    end

    SUBMIT -->|submitted| RELEASE[Новый релиз реестра]
    PUBLISH --> RELEASE
    RELEASE --> DISPATCH
    FIELDS --> FEEDBACK[feedback: если не хватило<br/>инструмента/понимания]
```

То есть LLM работает только на **изучении незнакомых форматов**. Всё, что реестр уже умеет,
обрабатывается обычным кодом без LLM-вызовов.

## Что на выходе

- **Registry release** — версионированный снимок реестра: парсеры со слоями, схемами полей
  и evidence. Публикуется атомарно (draft → validate → publish), хранится в Postgres.
- **Структурированная запись** по каждой разобранной строке: именованные поля по record_schema
  (типы string/ip/timestamp/json/…), applicability-условия, diagnosis при неуспехе.
- **Research-отчёты** — что агент узнал о незнакомом формате: структура, стратегия,
  pitfalls, uncertainties с уровнем уверенности.
- **Case-формы** — на сервере остаётся форма наблюдения (слоты модели, пришённый
  research, собранный submit-ом ответ, выведенный вердикт) — аудит «что знала модель
  и что вывела система».
- **Feedback-записи** — о чём агенту не хватило (см. «Киллер-фичи»).
- **Typed findings** — отдельный read-only анализ последних observation traces и open
  feedback после каждых 5 новых parser ID; runs и findings хранятся в PostgreSQL.

## Киллер-фичи

### 1. Реестр с проверенными кирпичиками
Регулярки не пишутся «одним куском» — они собираются из Literal/Atom/Composite с
позитивными и негативными примерами, которые прогоняются движком при сборке. Один
проверенный кирпичик переиспользуется в нескольких парсерах. Реестр — база знаний, а не свалка regex.

### 2. LLM только там, где детерминизма нет
Всё, что реестр уже умеет, обрабатывает обычный код без LLM-вызовов (dispatch + кэш).
Модель включается лишь на незнакомом формате и заполняет **case-форму** (описание
строки, обоснование, research-отчёт); итоговый `ParserResponse` собирает `submit` —
`decision` и `parser_id` **выводятся из фактов** (dispatch active release + сравнение
выбранного parser с base release), а не диктуются моделью. Каждый шаг — через
валидируемые инструменты с кодами ошибок из доменного каталога.

### 3. Feedback — агент сообщает разработчику о своих трудностях
Это канал **«агент → разработчик»** (не обмен между агентами): агент фиксирует, где ему
сложно, чего не хватает и что непонятно — не хватило инструмента, инструмент слишком
широкий, непонятен контракт инструмента, не хватает контекста или данных, зацикливание
на валидации. Записи могут быть блокирующими (`blocking`), агент может предложить
контракт инструмента (`proposed_contract`); после фактического исправления проблема
закрывается через `resolve`. Полный список категорий — в `services/feedback.py`.

### 4. Dream — активный режим «сна» над реестром

Полный автономный контракт scheduler, triggers, retention и траекторий — в
[`DREAM.md`](DREAM.md). Watch без corpus: `parser-dream --target-mode native --watch --apply`.
Активный фоновый режим (`services/dream.py`): агент-исследователь **проводит review
собственной базы знаний**, ничего не применяя автоматически. Ищет дубли и мёртвые
кирпичики, пустые описания, конфликты типов полей, кандидаты на локализацию и
изменения captures; учитывает и внешние предложения (пункт 5). Запускается по
триггерам `manual / normalization / automatic`.

Принцип (зафиксирован в коде): **«Это объективные сигналы для review, не доказательство
дефекта и не разрешение на изменение Registry»**. Dream — рефлексия агента над собой:
находит проблемы и предлагает план, но любое изменение проходит через тот же контроль
(draft → validate → publish). Полный список сигналов — в `services/dream.py`.

### 5. Предложения от других агентов
Отдельный канал входящих предложений — **от других агентов экосистемы** (сейчас
только от `normalization_agent`). Это **не то же самое, что feedback** (пункт 3):
feedback — внутренний канал «агент → разработчик» о трудностях инструментария,
а предложение — внешний канал «агент → агент» с конкретной правкой (например:
«в семействе `cisco.*` поле `msg_id` то integer, то string — согласовать тип»).
Предложение не выполняется автоматически — попадает в отчёт Dream как **кандидат**
и требует подтверждения через обычный цикл правок. Механизм готов к подключению
других агентов экосистемы. Формат предложения (`DreamProposal`) — в `services/dream.py`.

### 6. Входной поток: откуда берутся RAW-строки
Вход для агента — RAW-строка телеметрии. Источники:
- **CLI**: разовый прогон (`parser-agent --target-mode native "<raw>"`) или интерактивный диалог;
- **Корпус**: пакетный прогон по лог-файлу (`parser-corpus`), например из тестовых
  фикстур (`tests/fixtures/`) или реальных логов устройств;
- **Dream**: агенты могут предлагать RAW как evidence для review;
- **Synchronous HTTP runtime**: `POST /v1/parse` принимает `raw` и опциональный `parser_id`,
  возвращает captures/residual/trace/`parser_release`; не создаёт case/outbox и не вызывает LLM;
- **Authoring HTTP API**: `POST /v1/research` синхронно исследует unknown RAW через живой agent loop,
  обычные save/publish tools и replay; `POST /v1/observations` вместо этого использует persistent outbox,
  а статус/результат отдаёт по `ingestion_id` без исходного RAW или host trace path;
- **Persistent ingestion**: `parser-ingest` и `parser_ingestion_outbox` принимают RAW с
  target-scoped dedup, retry/dead_letter, advisory lock и per-record traces; runbook — `REFERENCE.md`.

## Глоссарий

| Термин | Что значит |
|---|---|
| **RAW** | исходная строка телеметрии до разбора |
| **Evidence** | примеры строк (позитивные/негативные), подтверждающие или опровергающие кирпичик/парсер |
| **Applicability** | условия применимости парсера: какие captures должны быть, чтобы парсер сработал |
| **Record schema** | схема выходных полей парсера: имя, тип, обязательность |
| **Family** | семейство парсеров: группа парсеров одного источника/формата (например, `cisco.*`) |
| **Слой (Layer)** | звено конвейера парсера: pattern-слой (применяет composite-паттерн) или codec-слой (разбирает CEF/JSON/CSV/KV и передаёт результат следующему слою) |
| **Кодеки** | форматы структурированных сообщений, которые движок разбирает без regex: CEF, JSON, CSV, KV (`engine/pipeline.py`) |
| **Tree-matcher** | собственный мини-язык паттернов (Ref/Seq/Alt/Opt/Repeat) с защитой от backtracking |
| **Workbench** | интерактивный интерфейс управления реестром для UI (поиск, компоненты, suggestions); часть операторского веб-интерфейса (`web`) |
| **Semantic** | эмбеддинги снапшота для «похожих парсеров» (Postgres + lexical fallback — поиск по подстрокам при недоступности эмбеддингов) |
| **ParserResponse** | структурированный итог наблюдения: решение (reuse/extend/new_branch/unknown) + parser_id + research-отчёт; собирается submit-ом из case-формы, decision выводит система |
| **Case (форма наблюдения)** | серверная форма одного наблюдения (`parser_cases`): слоты модели + производный вердикт; завершается submit-гейтом |
| **Системный промпт** | базовая инструкция LLM-агента (`agent/prompts/`): правила работы + JSON-схема ожидаемого ответа |
| **Dream** | активный review-режим: собирает сигналы и предлагает улучшения, ничего не применяя |
| **Draft → validate → publish** | цикл изменений реестра: черновик → проверка → атомарная публикация |

## Экосистема

Монорепозиторий содержит смежные проекты:

- `parser_agent` (этот) — разбор строк телеметрии в структурированные поля;
- `normalization_agent` — нормализация и семантика полей, отправитель предложений;
- `coordinated_workflow` — опциональная точка входа combined authoring; использует агентов
  через публичные API и `rule_orchestration`, standalone parser от неё не зависит;
- `rule_orchestration` — детерминированная библиотека `SemanticRuleSpec`/`RuleBundle`,
  не runtime и не агент;
- `web` — операторский UI для реестров (parser registry, normalization registry);
- `rust_log_data_plane` — Rust-реализация парсинга/нормализации логов (высокопроизводительный контур).

## Архитектура: луковичная (onion / hexagonal)

Код построен по слоям, где **зависимости направлены только внутрь** — к чистому домену.
Внешние слои (БД, LLM, HTTP) — сменные детали, домен о них ничего не знает:

```mermaid
flowchart TD
    subgraph внешний["Внешний контур"]
        EP["entrypoints / agent<br/>CLI, LLM-цикл, тулы"]
    end
    subgraph оркестрация["Оркестрация"]
        SVC["services<br/>runtime, publication, semantic, cases, dream, workbench"]
    end
    subgraph базовые["Базовые слои"]
        ENG["engine<br/>детерминированное исполнение"]
        STG["storage<br/>Postgres-слой"]
    end
    subgraph домен["Домен (ядро)"]
        DOM["domain<br/>модели реестра, хэши, инварианты<br/>без внешних зависимостей"]
    end

    EP --> SVC
    SVC --> ENG
    SVC --> STG
    ENG --> DOM
    STG --> DOM
```

| Слой | Каталог | Знает о | Не знает о |
|---|---|---|---|
| Домен (ядро) | `domain/` | только pydantic | обо всём остальном |
| Исполнение | `engine/` | domain, config | о БД, LLM, HTTP |
| Персистенция | `storage/` | domain, config | о engine, LLM |
| Оркестрация | `services/` | domain, engine, storage, config | о LLM (LLM-цикл — в `agent/`) |
| Внешний контур | `agent/`, `entrypoints/` | всё выше + LLM-провайдер | — |

Что это даёт на практике:
- `engine` можно гонять без Postgres и без LLM (чистые функции + кэш) — отсюда
  characterization-тесты и быстрый детерминированный dispatch;
- смена LLM-провайдера или БД не затрагивает домен и движок;
- правило для правок: **зависимость наружу запрещена** — если `domain` или `engine`
  импортирует `storage`/`agent`, это ошибка архитектуры.

## Как устроен код

| Каталог | Роль |
|---|---|
| `src/parser_agent/domain/` | модели реестра (кирпичики, парсеры, снапшот) — контракт всего |
| `src/parser_agent/engine/` | детерминированное исполнение: dispatch, execute, matchers, валидация |
| `src/parser_agent/services/` | оркестрация: runtime, publication, semantic, dream, workbench, cases (форма наблюдения) |
| `src/parser_agent/storage/` | Postgres: релизы, drafts, feedback, research, cases, эмбеддинги |
| `src/parser_agent/agent/` | LLM-цикл: инструменты, лимиты, траектории, промпты (сборка в `prompts/`, пины в golden-тестах) |
| `src/parser_agent/entrypoints/` | CLI: разовый прогон, корпус, dream, визуализация |
| `tests/` | тесты, включая characterization-тесты (golden-фикстуры поведения: любое изменение «случайного» поведения роняет фикстуры — это осознанный контракт) |

Подробное описание сущностей, их полей и правил — в документации соответствующих слоёв
(например, `domain/README.md`) и в коде с докстрингами; по мере разбора слоёв
документация будет пополняться. Правила для агентов и разработчиков — корневой
`AGENTS.md` (в каталоге `src/parser_agent/`). Утверждения о поведении можно проверить
по коду и тестам; конкретные строки кода не цитируются, т.к. меняются при рефакторинге.

## Ошибки, диагностика и траектории

- `ERROR_HANDLING.md` — уровни ошибок, переходы `ok/error/status/exception` и
  пошаговый разбор JSONL-трассы.
- `LESSONS.md` — краткий журнал найденных проблем и исправлений.
- `CODE_EVOLUTION.md` — действующий read-only контур анализа трасс/feedback и
  доказанное происхождение typed findings; автоматический apply не реализован.
- `REFERENCE.md` — codec params, fields, ToolResult, provenance, corpus/Dream/
  ingestion runbook, migrations и acceptance-ограничения.
- `domain/models/errors.py:ERROR_CATALOG` — единый источник кодов и recovery.
- `just error-codes` — проверяет catalog → tests и AST emitters → catalog,
  пишет матрицу `tmp/error_coverage.json`. Неизвестный эмитент и llm-код без
  recovery блокируют проверку.
- Ошибки аргументов приходят модели как `invalid_tool_arguments`; детерминированные
  engine/service failures — как `ok=false` с кодом; неожиданные исключения — как
  `tool_execution_failed` с `exception_type`.
- `ToolMessage.status="success"` не означает `ok=true`: validation может успешно
  выполниться и вернуть issues. Подробности — в `ERROR_HANDLING.md`.