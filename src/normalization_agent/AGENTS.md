# AGENTS.md — normalization_agent

Инструкции для агентов и разработчиков. Читай первым; README.md — что это и
зачем, этот файл — как здесь работать.

## Стек

- **Python 3.14+**, менеджер — **uv** (зависимости только через pyproject.toml);
- **pydantic v2** — доменные модели, валидаторы `@model_validator(mode="after")`;
- **SQLAlchemy 2.0** + **Alembic** (собственная схема и `alembic_version`),
  **PostgreSQL 16** (standalone `src/parser_agent/compose.yaml`, 127.0.0.1:55433;
  shared/legacy `src/deploy/compose.yaml` на 55432 — только через явный database URL);
- **LangChain / LangGraph + langchain-deepseek** — LLM-цикл (сборка модели,
  метрики, JSON-фенс, SearXNG-гарды и эмбеддинги — общее ядро `agent_core`;
  у пакета только тонкая env-обвязка `agent/model.py`);
- **httpx** — SearXNG и embedding-endpoint (сетап ключей общий с парсером:
  `src/parser_agent/.env`);
- Качество: **ruff** (line-length 120, target py314), **import-linter**.

## Слои: жёсткое правило

```
agent/entrypoints → services → {engine, storage} → domain
```

Пятый контракт — «Only seams reach into parser-agent internals»: заглядывать
в чужой пакет можно только через `ignore_imports`-allowlist в pyproject.
TODO(shared-kernel) из него закрыты в 2026-12 (переезд механизмов в
`agent_core`); оставшиеся 4 имени — осознанные межпакетные интерфейсы
(runtime-фасад парсера, feedback-мост, component_items), каждое с комментарием.
Нарушение контракта — падение линтера, не обсуждается.

Принцип ответственности: **домен — форма и идентичность (content-id,
инварианты), engine — смысл правил (детерминизм, lineage), storage —
персистентность, services — оркестрация и деривации, agent — решение LLM.**

Правила правки слоя — `AGENTS.md` внутри слоя; домен/движок/хранилище/сервисы
описаны, агентский контур — `agent/README.md`.

## Как проверять изменения

Прогоны собраны в **just** (`justfile`, как у парсера). Из `src/normalization_agent`:

```powershell
just test             # ruff + lint-imports + коды ошибок + домен-доки + pytest -x (нужен Postgres)
just test-fast        # pytest -m "not db" -n auto — без поднятого Postgres
just types            # pyright (в гейте Check-Fast; долга из 43 ошибок больше нет)
just contract         # 5 контрактов import-linter (слои + швы к парсеру)
just error-codes      # warning-only; llm-код без recovery — блок
just domain-docs      # полнота описаний домена
just characterization # golden движка и собранных промптов
just db / just db-fast  # -m db одним прогоном / -m db -n 2 (воркеры в parser_test_gwN)
```

Полный прогон требует Postgres (`just up`); env-дефолт тестовой БД наводит
`tests/conftest.py` (схемы обоих контуров создаются на сессию воркера, между
тестами — TRUNCATE со сбросом alembic-версий). Явный env, если нужен:
`$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test"`
(миграции CLI: `uv run alembic -c alembic.ini upgrade head`).

Правки цикла/промптов — **обязателен боевой smoke на живой LLM**:
`uv run python tmp/smoke_agent.py` (чистая БД, кейс-форма до submitted,
JSONL-трасса в `tmp/`). Golden-промпты после правки схем/инструкций
перезаписываются осознанно: `$env:NORMALIZATION_WRITE_PROMPT_GOLDENS="1"`.

## Ключевые контракты (ломать нельзя без перевёрстки тестов)

- **Вердикты доменные**: `reuse`/`extend`/`new_profile`/`blocked`; выводит код
  (`services.cases.build_result`), модель их не объявляет — в `CaseForm` слота
  verdict нет. Failed registry validation имеет приоритет над changed-candidate ветками и выводит `blocked`.
- **`$raw` запрещён контрактом**: нормализатор читает captures; parser metadata
  закрыт списком `parser_id`/`family`/`parser_release`.
- **`publish_draft` — единственный путь в релиз**; переиндексация семантики —
  в той же транзакции публикации.
- **Модель не сохраняет и не публикует**: `save_draft`/`publish_draft` ей не
  передаются; публикация — контроллер после независимой валидации. В ingestion
  exact saved draft проходит expected/golden replay **до** publish.
- **Compound captures декомпозируются по смыслу**: каждый самостоятельно значимый компонент с потребителем
  испускается через registered transform; passthrough полной строки не доказывает покрытие компонентов.
  У каждой implementation явный `source_coverage=full|partial`. Для `partial` полное исходное значение обязательно
  сохраняется отдельным direct-capture правилом как downstream event data; это не заменяет отдельные компоненты.
  Иначе движок возвращает `normalization_partial_capture_unpreserved`, а валидация/публикация отклоняют profile.
- Запрет выдуманных constants не разрешает потерять capture-backed facts: даже постоянные в рамках parser vendor/product
  или другие доказанные значения сохраняются как normalized event data с lineage для Taxonomy.
- **Case-тулы только при явном `case_id`**: `set_case`/`case_status`/`submit` не
  предоставляются case-less batch и принимают только controller-bound case с его
  parser/RAW; reasons тогда идут в `NormalizationResponse`, id не угадывается. Durable runs/artifacts и outbox — `DREAM.md` и
  `entrypoints/{dream_runner,ingest}.py`; leases/CAS обязательны. Unknown/binding kwargs — recoverable
  `invalid_tool_arguments`, не `tool_execution_failed`; `missing_reasons` исправляется одним
  `unused_capture_reasons={capture: reason}` через `set_case`, не standalone kwargs и не capability-gap feedback.
- **PostgreSQL-only storage**: `NORMALIZATION_DATABASE_URL` обязателен и принимает `postgresql+psycopg`.
  DB tests используют shared guarded fixture либо unique disposable PostgreSQL DB; SQLite fallback удалён.
- **Коды ошибок — публичный контракт** (доходят до LLM): новый код = запись в
  `ERROR_CATALOG` + bare-литерал в тестах; инструментальные коды тулов —
  `TOOL_ERROR_CODES` (граница сверяет с каталогом).
- **Промпт модели — собранный текст** (`prompts/__init__.py`): правка схемы или
  инструкции меняет golden; `prompt_hash` в трассе идентифицирует промпт прогона.
- **Мутируемость инструмента — метаданные** (`RegistryTool.mutates`), kill-guard
  убивает прогон только на повторяющейся мутации.
- **Closed tool arguments — typed Pydantic**, включая atomic/profile/extraction edits, evidence и context.
  Наружная OpenAI-facing schema проверяется тестом; plain `dict` только для задокументированного open-form.
  Registered transforms отдают executable positive/negative examples и точные error codes; metadata/prompt examples
  обязаны проходить execution regression, чтобы модель не угадывала golden contract.

## Deterministic HTTP runtime и Docker

- `Dockerfile` собирает `normalization-api` с `--extra api`; root `compose.yaml` публикует порт 8801
  на loopback и разделяет PostgreSQL с Parser. `NORMALIZATION_API_HOST/PORT/BEARER_TOKEN` и
  `NORMALIZATION_TRACE_DIR` (default `tmp/normalization-api`; Docker `/var/lib/normalization-agent/traces`)
  типизированы в `config.ApiSettings`; database URLs остаются у storage.
- `POST /v1/normalize` принимает RAW, parser_id/context, parser release и опциональные captures/trace.
  Engine независимо повторяет parser и сверяет переданные доказательства; LLM/case/outbox не создаются.
- `POST /v1/maintenance/refresh-parser-pins` — owning HTTP seam для обязательного Dream refresh перед
  downstream research; без stale profiles возвращает `unchanged`, при failed gates не запускает downstream case.
- Отдельный `POST /v1/research` — явный authoring через `AuthoringNormalization`: fixed generic task, case, живой agent loop,
  `allow_save=True + allow_publish=True` и replay исходной RAW после публикации. Gateway вызывает его
  только при `normalization_profile_not_found`; blocked/replay failure не выдаются за normalized result.
  Capture evidence + `start_research` идут до LLM; `finish_research`/`fail_research` фиксируют исход и реальный ID
  попадает в trajectory/result. Exception наружу sanitized `exception_type`, без provider secret/raw message.
  Перед research при stale `profile.parser_release` обязателен существующий `agent.dream.run_dream`:
  refresh_parser_pins + regression/equivalence + publish. При failure — `normalization_maintenance_failed`,
  case не создаётся и старый profile молча не ослабляется.
- API создаёт свежий `RuntimeNormalization` на запрос: active parser/normalization releases могут быть
  изменены другим контейнером после старта. Не добавляй бессрочный process-local snapshot cache.
- `X-Runtime-Run-Id` коррелирует внешний Gateway run с trace/case/research/analysis IDs. Migration 0008
  добавляет durable `normalization_traces` и analysis tables; reads идут из owning DB, без host paths.
  `durable_trajectory` записывает `running` row после каждого event/model/tool call, финал лишь обновляет status/IDs.
  `NORMALIZATION_TRACE_RETENTION` (default 5) ограничивает artifacts per status.
- `POST /v1/analysis/run` — детерминированный tool-less анализ traces/open feedback с typed findings и
  baseline только после `succeeded`; auto-apply запрещён. `NORMALIZATION_MODE=native|mp` выбирается на
  процесс и передаётся в research вместо hardcoded target; default native не меняет старое поведение.
- Migration 0010 добавляет `normalization_transformation_requirements`. Taxonomy передаёт только semantic
  capability/type/evidence; для одного события допустим `capabilities[]` bundle. Normalization сам выбирает
  parser fields и actual normalized identities. Exact-доказанный существующий `source_capture` идёт напрямую в
  Normalization research без Parser escalation; Parser `/v1/requirements` нужен только при недостающем capture.
  Затем один раз запускается bundled research после closing всех dependencies и обязательного Dream refresh_parser_pins,
  а закрывается только replay всех capabilities. Перед `publish_draft` контроллер строит candidate из `result["work"]`
  и доказывает каждую capability candidate replay с `allow_publish=False`; после publication повторяется active
  read-back. Finalizer сохраняет исходные `draft/case/work`, а field identity выводит из value + expected type +
  exact `source_capture` lineage: одинаковые значения разных captures не переставляются и publish не становится
  ложным `normalization_draft_not_created`. `SemanticExample.source_value` отделяет исходный capture от canonical
  `value`: resolver и Parser golden tests используют source, а normalized replay — canonical output.
  Частичный release без required capability запрещён. `waiting_parser` — resumable статус, existing release допустим
  без новой публикации. Capture evidence + `start_research` идут до LLM; реальный ID попадает в trajectory/result,
  каждый исход завершается `finish_research`, исключения — `fail_research`, submitted case получает attach. Failed transitions сохраняют stage/capability/exception/upstream evidence в durable
  checkpoint; structured stdout events содержат `runtime_run_id`, но не RAW. HTTP lifecycle events пишутся только
  для валидного 32-hex `X-Runtime-Run-Id`, healthchecks без run ID не логируются этим контуром.

## Controller target modes

- Модули MP-контура: `services/mp/{runtime,cases,snapshot,parser_formulas}.py`,
  `agent/mp_tools.py`; shared-сервисы (`cases`, `workbench`, `publication`,
  `maintenance`, `dream`) mode-neutral — режимный executor (`formula_executor`)
  и профиль из env приходят через `services.mp.cases` и runtime-класс, а общий
  фасад `services.runtime` держит единственный селектор `runtime_class_for_mode`
  поверх нейтральной базы `services.runtime_base`.
- `suggest`/`run_suggest` принимают только `target_mode=native|mp` (default `native`).
  Native не получает MP SDK tools, formula/task arguments или MP prompt instructions и не запускает SDK;
  `mp_formula`/`mp_capture_map` отсутствуют также в фактических Native upsert JSON Schemas.
  `mp` добавляет reference/validation tools и разрешает `mp_formula`/`mp_task`; coordinated mode удалён.
  Для дополнительного capture Normalization читает exact Parser formula через `get_mp_parser_formula`,
  сохраняет Parser-owned TEXT/msgid/time, добавляет только свои transport assignments и объявляет их в
  profile `mp_formula + mp_capture_map`. Official replay на каждом Evidence обязан сохранить исходное
  Parser observation; canonical field/type/Rule/lineage остаются Normalization-owned. Publication и runtime
  используют тот же official executor, поэтому сохранённая formula не заменяется одним preview.
  `services.mp.snapshot` дополнительно собирает для Taxonomy exact formula bytes, Parser description,
  negative evidence и observations всех active profiles через owning Parser HTTP, без Native Registry.
  Bounded LRU кэширует только immutable formula metadata и exact observations по formula hash + RAW;
  active Normalization/Taxonomy snapshots и release checks кэшем не подменяются.
  `submit` выводит verdict/normalized из фактического session candidate даже при `allow_save=False`;
  отсутствие разрешения на Native draft не подменяет candidate пустым active release.

## Операционные антипаттерны (не повторять)

- **Не подгонять общий промпт под конкретный vendor/format.** Примеры вида
  `timestamp → event_timestamp`, `acl_id → acl_name` в system prompt — это утечка
  частного случая в общий контракт. Промпт описывает правила, агент сам читает
  `parser.description` и `record_schema[].description`.
- **Не анализировать корпус/данные вместо агента.** Не смотреть паттерны RAW,
  не считать message ID, не предсказывать parser_id. Корпус подаётся агенту
  целиком; он сам решает, что новый формат.
- **Не отключать embeddings, если они настроены.** `PARSER_SEMANTIC_MODE=lexical`
  только для изолированных unit-тестов. Боевые прогоны используют реальный
  embedding-endpoint.
- **Таймаут batch-прогона — под объём работы.** Корпус в тысячи строк требует
  часов, не минут. Проверяй `timeout` shell-вызова перед запуском.
- **SQLAlchemy объекты не выносятся за `session_scope`.** `get_draft(session, ...)`
  и любые lazy-атрибуты вызываются внутри `with session_scope() as session:`.
- **Новые поля результата — через CaseForm, а не только через NormalizationResponse.**
  Модель вызывает `submit` до финального JSON; всё, что должно попасть в
  `CaseResult`, заполняется через `set_case`.

## Известные долги (зафиксировано, не делать молча)

- **Seams к parser_agent — долг закрыт в 2026-12-14.** Механизмы модели,
  метрик, JSON-фенса, websearch-гардов и эмбеддингов переехали в
  `src/agent_core` (`llm`/`metrics`/`prompting`/`websearch`/`embedding`);
  `TODO(shared-kernel)` в pyproject нет, в allowlist остались 4 осознанных
  межпакетных интерфейса: общий stateless-инстанс `RuntimeParser` из
  `parser_agent.services.runtime` (публичный контракт парсера), feedback-мост
  (`services.feedback`) и `component_items`
  workbench (рантайм-форма компонентов парсера; кандидат на пересмотр с третьим
  агентом). `parser_agent.config`/`domain`/`engine` — публичная библиотечная
  поверхность, швами не считаются.
- **Compaction истории наблюдения — реализована обоими агентами (2026-12).**
  Механика — `agent_core.compaction` (fold только в model-запросе, история и
  трасса полные); после живого baseline у нормализатора включён `fold_calls=True`
  для больших старых AI tool arguments. Конфиг — env-таблица каждого агента
  (`NORMALIZATION_AGENT_COMPACT_KEEP_ROUNDS` default 6 / `..._PREVIEW` default
  160; выключить — значение больше раундов прогона). Факт свёртки — событие
  `compaction` в трассе. Ждёт боевого замера экономии на равных прогонах.
- **`check_error_codes` показывает непокрытые коды (warning)** — новые коды
  пинать bare-литералом сразу, старый долг не наращивать.
- **Фидбеки модели после живых прогонов — ритуал автоматизирован в smoke-скриптах.**
  `tmp/smoke_agent.py` после прогона проверяет `open_feedback` обоих ящиков
  (нормализатора и парсера) и assert'ит пустоту; `tmp/smoke_clean_db.py` парсера
  печатает `open_feedback` в отчёт. Если smoke запускался вне этих скриптов —
  ручная сверка (`feedback-list`/`list_feedback`) всё ещё обязательна; иначе
  жалобы теряются вместе с пересозданной тестовой БД. Вечная память — трассы.
- **`pyright` в гейте** (`checks/check-fast.ps1`, `just types`; 2026-12 закрыт долг
  из 43 ошибок). Паттерн был: `session.get(...)` без проверки на `None` — crash-пути
  разобраны guard-кодами с кодами каталога (`normalization_draft_not_found`,
  `normalization_research_not_found`, `requirement_not_found`,
  `normalization_active_release_metadata_missing` — новый) и пинами в тестах; в
  движке — `invalid_rule_source` (домен такое не пропускает, но движок на порче
  данных отвечает кодом, не падает). В loop найден и починен живой баг: вызов
  `completion_recovery(..., error=...)` давал TypeError на ветке `invalid_work`.
  Правила на будущее: guard как contract-правка (код + тест), «глушение» в pyright
  config не допускается; `agent_factory`/`model_factory` цикла — обязательные
  keyword-параметры.
- **Остаток паритета структуры с парсером**: швы закрыты (было 16
  `ignore_imports`, осталось 4 осознанных интерфейса); `agent_core.exchange`
  и `agent_core.dream_trigger` приняты к использованию (2026-12): обмен
  требованиями между агентами хранится в `parser_exchange_messages` через общий
  конверт `ExchangeRequest`/`ExchangeResponse`, dream нормализатора проверяет
  `DreamTrigger.due()` перед запуском. Живут как отложенные решения
  разукрупнение `services/workbench.py` и `entrypoints/cli.py` (вместе с третьим
  агентом) — это общие решения владельца, не молча. Чеклист
  `DESIGN_agent-parity.md` выполнен целиком и удалён (2026-12): фазы, измерения
  и решения прохода — в git-истории.
- **Cross-registry publication guard**: parser release перечитывается перед
  публикацией и в её транзакции через публичный runtime seam; отдельного row lock
  на parser metadata у нормализатора нет. Полный cross-registry TOCTOU lock —
  осознанный общий контракт владельца, не импорт чужого storage.
- **Legacy extraction/Dream cleanup (2026-12-24)**: старые domain/service/gates/
  repository, `requirement-action` и второй Runtime trigger удалены. Physical
  `ExtractionRequirementRecord` и его migrations остаются только до destructive S13
  после P0; runtime/readers их больше не используют.
