# AGENTS.md — normalization_agent

Инструкции для агентов и разработчиков. Читай первым; README.md — что это и
зачем, этот файл — как здесь работать.

## Стек

- **Python 3.14+**, менеджер — **uv** (зависимости только через pyproject.toml);
- **pydantic v2** — доменные модели, валидаторы `@model_validator(mode="after")`;
- **SQLAlchemy 2.0** + **Alembic** (собственная схема и `alembic_version`),
  **PostgreSQL 16** (`src/deploy/compose.yaml`, 127.0.0.1:55432);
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
`$env:PARSER_DATABASE_URL="postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"`
(миграции CLI: `uv run alembic -c alembic.ini upgrade head`).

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
  передаются; публикация — контроллер после независимой валидации. В ingestion
  exact saved draft проходит expected/golden replay **до** publish.
- **Case-тулы только при явном `case_id`**: `set_case`/`case_status`/`submit` не
  предоставляются case-less batch и принимают только controller-bound case с его
  parser/RAW; reasons тогда идут в `NormalizationResponse`, id не угадывается. Durable runs/artifacts и outbox — `DREAM.md` и
  `entrypoints/{dream_runner,ingest}.py`; leases/CAS обязательны.
- **Явный storage DSN**: `NORMALIZATION_DATABASE_URL` обязателен, implicit `normalization_agent.db` удалён.
  До завершения S5 isolated tests могут явно выбирать per-test SQLite; production fallback не возвращается.
- **Коды ошибок — публичный контракт** (доходят до LLM): новый код = запись в
  `ERROR_CATALOG` + bare-литерал в тестах; инструментальные коды тулов —
  `TOOL_ERROR_CODES` (граница сверяет с каталогом).
- **Промпт модели — собранный текст** (`prompts/__init__.py`): правка схемы или
  инструкции меняет golden; `prompt_hash` в трассе идентифицирует промпт прогона.
- **Мутируемость инструмента — метаданные** (`RegistryTool.mutates`), kill-guard
  убивает прогон только на повторяющейся мутации.

## Deterministic HTTP runtime и Docker

- `Dockerfile` собирает `normalization-api` с `--extra api`; root `compose.yaml` публикует порт 8801
  на loopback и разделяет PostgreSQL с Parser. `NORMALIZATION_API_HOST/PORT/BEARER_TOKEN` и
  `NORMALIZATION_TRACE_DIR` (default `tmp/normalization-api`; Docker `/var/lib/normalization-agent/traces`)
  типизированы в `config.ApiSettings`; database URLs остаются у storage.
- `POST /v1/normalize` принимает RAW, parser_id/context, parser release и опциональные captures/trace.
  Engine независимо повторяет parser и сверяет переданные доказательства; LLM/case/outbox не создаются.
- `POST /v1/maintenance/refresh-parser-pins` — owning HTTP seam для обязательного Dream refresh перед
  downstream research; без stale profiles возвращает `unchanged`, при failed gates не запускает downstream case.
- Отдельный `POST /v1/research` — явный authoring: fixed generic task, case, живой agent loop,
  `allow_save=True + allow_publish=True` и replay исходной RAW после публикации. Gateway вызывает его
  только при `normalization_profile_not_found`; blocked/replay failure не выдаются за normalized result.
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
  parser fields и actual normalized identities, при необходимости вызывает Parser `/v1/requirements`, один раз
  запускает bundled research после closing всех dependencies и обязательного Dream refresh_parser_pins,
  а закрывается только replay всех capabilities. `waiting_parser` — resumable статус, existing release допустим
  без новой публикации.

## Controller target modes и coordinated WP5a

- `suggest`/`run_suggest` принимают `target_mode=native|mp|coordinated` (default `native`).
  Native не получает MP SDK tools, formula/task arguments или MP/coordinated prompt instructions и
  не запускает SDK. `mp` добавляет reference/validation tools и разрешает `mp_formula`/`mp_task`;
  `coordinated` помечает case контроллером и требует Native profile + closed payload + formula.
  `submit` выводит verdict/normalized из фактического session candidate даже при `allow_save=False`;
  отсутствие разрешения на Native draft не подменяет candidate пустым active release.
- `domain/models/coordinated.py` — closed string/split_and_index/ip/iso_datetime operations
  с capture/value refs. Payload не является registry Rule/TransformDefinition и не импортирует
  `rule_orchestration`.
- `CaseForm.coordinated_payload` обязателен в coordinated case; `set_case`, outstanding и
  submit проверяют наличие и parser scope. Namespace `cef.*` разрешён только CEF header fields;
  extension captures используют `kv.*`, probe — `envelope.*`. Обычные cases получают
  non-coordinated defaults без миграции; существующие verdict derivation и save/publish gates не меняются.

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
