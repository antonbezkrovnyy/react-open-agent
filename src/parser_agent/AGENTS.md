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
- Standalone инфраструктура: `src/parser_agent/compose.yaml` + `Dockerfile` (собственные
  Postgres 16, SearXNG, API, CLI и opt-in workers/volumes). Ключи LLM/embeddings
  (`PARSER_AI_API_KEY`, `EMBED_API_KEY`) — в `.env`, выдаёт владелец проекта;
  `src/deploy/compose.yaml` остаётся shared/legacy инфраструктурой остальных пакетов;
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

- **БД-слой параллельно**: `uv run pytest -q -m db -n 2` — каждый xdist-воркер получает
  свой `parser_test_gwN` (создаёт conftest), тесты не толкаются из-за schema-drop на
  каждом тесте. На этой машине именно `-n 2`: 4 одновременных Postgres-воркера душат
  16-ГБ хост. Одиночный `-m db` и смоки живут в `parser_test` — с параллельным прогоном
  их не смешивать.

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

- **Контракт кодов ошибок**: `just error-codes` — двунаправленная проверка
  `ERROR_CATALOG ↔ тесты` и `AST emitters → ERROR_CATALOG`; отчёт —
  `tmp/error_coverage.json`. Неизвестный эмитент, duplicate `_spec` и llm-код
  без `recovery` блокируют; непокрытый тестом код каталога — предупреждение.

- **БД-тесты**: интеграционные тесты помечены `@pytest.mark.db` и сбрасывают
  изолированную БД `parser_test` (`just db`). Без поднятого Postgres не работают —
  сначала `just up`; не отключай маркер «чтобы прошло».
- **Полный Cisco acceptance**: тесты с `publish_cisco`/`build_cisco_snapshot` и cases,
  использующие full-corpus `cisco` fixture, маркированы `@pytest.mark.acceptance`.
  Routine `just test[-fast]`, `just db` и root fast/db их явно исключают для лимита
  10 минут; `just acceptance` или `checks/check-acceptance.ps1` запускает их отдельно.
  Не выдавай acceptance за выполненный после routine gate.

## Контракт кодов ошибок (принцип)

Коды ошибок валидаторов и движка (`contract_source_mismatch:…`, `layer_dependency_cycle`,
`ambiguous_remainder_consumers` и т.п.) — **публичный контракт**: они сериализуются,
сохраняются в БД и доходят до LLM как recoverable-подсказки. Меняешь код/формат —
обязательно проверь consumers (поиск по строке кода) и зафиксированные golden-файлы.
То же касается форматов статусов (`covered/ambiguous/unknown`, `parsed/rejected`).

Детерминированная проверка: `just error-codes` — `scripts/check_error_codes.py`
и `scripts/error_coverage.py` проверяют обе стороны контракта: каждый код каталога
покрыт тестом/golden, каждый AST-эмитент (`raise`, `error`-поле, error-return,
f-string prefix) есть в `ERROR_CATALOG`. Отчёт — `tmp/error_coverage.json`.
Неизвестный эмитент, duplicate `_spec`, llm-код без `recovery` — блокируют;
непокрытый тестом код каталога — предупреждение.

Правила добавления ошибки:

1. Выбери уровень: args schema → домен → engine → service → storage/external →
   runner. Не путай `Issue.kind`, `error` и статусы (`covered`, `parsed`, `open`).
2. Публичный код: запись в `ERROR_CATALOG` + recovery + bare-литерал в тесте,
   который вызывает реальный эмитент. Динамический суффикс = `dynamic=True` и
   тест полной строки, не только prefix.
   Closed model-facing arguments описываются typed Pydantic models; open-form maps перечислены в
   `checks/check-tool-schema-visibility.py`, который включён в root fast.
3. Неожиданные Python/DB exceptions не каталогизируй механически: middleware
   возвращает `tool_execution_failed` + `exception_type`. Ожидаемые отказы обязаны
   иметь собственный код, не общий `tool_execution_failed`.
4. `ToolMessage.status` и `payload.ok` — разные уровни: validation может завершиться
   `success` с `ok=false`. Модель получает короткую diagnostics, полная трасса —
   разработчику.
5. Ошибки параллелизма не чинятся prompt-ом: locks/upsert/row locks/optimistic
   guards обязательны. Разбор — по `tool_call_id`, side effects и следующему шагу
   модели в JSONL-трассе (см. `ERROR_HANDLING.md`).

## Технический reference

- `REFERENCE.md` — codec params, field contracts, ToolResult, trajectory provenance,
  corpus/Dream/ingestion runbook, migrations и resource notes. Не подменяй его
  одноразовым prompt под конкретную RAW.

## Standalone target modes

- Модули MP-контура: `services/mp/{runtime,cases,authoring}.py` (replay, reuse,
  authoring), `agent/mp_tools.py` (XP-тулы), `agent/mp_observation.py`,
  `domain/mp/response.py`; Native-модули этих имён не импортируют, api/CLI
  импортируют MP лениво внутри `target_mode == "mp"` веток.
- Standalone `make_agent`/`run_raw`/`run_observation` принимают только `native|mp`; неявного
  `default=native` нет. CLI и Docker требуют `--target-mode` или `PARSER_TARGET_MODE`.
  Режим валидируется до dispatch, case creation и других side effects.
- `native` использует существующие ParserDefinition/Registry releases и не получает MP SDK
  tools/formula/task. `mp` — отдельный XP-only контур: parsing-only `formula.xp`, XP case metadata и official
  `rcc/normalizer-cli`, без Native literals/atoms/composites, ParserDefinition drafts/releases и
  Native research/replay. Parser владеет только `TEXT`, captures, `msgid` и проекцию `time` из захваченного
  timestamp без timezone conversion; остальные assignments принадлежат Normalization/Taxonomy.
  Успешный non-unknown submit требует exact validated formula SHA-256.
- `mp_runtime.execute_observation` использует только validated formulas из submitted XP cases и
  newest accepted revision для каждого parser_id; разные parser IDs, нормализовавшие одну RAW,
  дают `ambiguous`. `mp_cases` — authoring history, а не Native Registry.
- `AuthoringParser` обслуживает только Native. MP использует отдельный `AuthoringMpParser` и
  `mp_runtime` для replay. `mp_task` передаёт target-specific XP задачу без Native Dream guidance.
  Coordinated/controller integration удалён вместе с archived packages; compatibility mode не поддерживается.

## Standalone HTTP и конфигурация

- `parser-api` — FastAPI: synchronous `POST /v1/parse` без case/LLM/outbox — Native через active release,
  MP через validated XP formulas и `mp_runtime`. Persistent authoring `POST /v1/observations`,
  `GET /v1/observations/{id}`, registry summary, readiness и sanitized `/v1/config`.
  `GET /v1/formulas/{formula_sha256}?parser_id=...` — MP-only read-only exact validated formula и
  Parser-owned description/negative evidence для downstream Normalization/Taxonomy composition;
  Native Registry и неподтверждённые case candidates не выдаются.
  `POST /v1/research` — отдельный явный LLM-authoring вход для unknown RAW: bounded loop, case/tools,
  gated submit и обязательный replay. Полный трёхагентский runtime + `authoring=auto|never` —
  `docs/refactoring/RUNTIME.md`.
  `RuntimeParser` — stateless Native runtime с общим инстансом `runtime`; `AuthoringParser` — Native
  research-контроллер. MP использует `AuthoringMpParser`, а extraction requirements остаются Native-only.
- `X-Runtime-Run-Id` коррелирует Gateway run с observation traces и Code Evolution runs. Migration 0010
  добавляет `runtime_run_id` в `parser_observation_traces` и `parser_analysis_runs`; read APIs возвращают
  traces/feedback/analysis без host paths, фильтруются по точному external ID.
  Режим фиксирован при старте процесса; native/mp не смешиваются внутри agent instance.
- Migration 0011 добавляет Parser-owned `parser_extraction_requirements`: typed contract, parent/causation,
  revisions и partial case/draft/release checkpoints. `POST /v1/requirements` создаёт только pending,
  `/execute` использует обычный research и закрывается только exact golden replay на новом release;
  `pending/running/failed/blocked` возобновляются по exact revision, legacy resolve не закрывает их.
- Ingestion identity включает target mode; workers выбирают только свой target и используют
  target-scoped advisory lock. Миграция `0009` backfill-ит старые записи как native.
- Полный каталог env, defaults, caller-controlled и code-owned constants — `SETTINGS.md`;
  `.env.example` и документ проверяются тестом на полноту по `Settings.model_fields`.
- API по умолчанию loopback-only; optional Bearer token не является заявлением production
  authn/authz. Для сетевого exposure нужен отдельный security контур.

## Dream: автономное обслуживание реестра

- `DREAM.md` — обязательный контракт triggers, statuses, retention и траекторий.
- `entrypoints/dream_runner.py` — scheduler: review/apply раздельные, baselines
  продвигаются только после `succeeded`; Dream не изменяет код/тулы агента.
- `parser_dream_runs` — manifest всех прогонов; `parser_dream_artifacts` — полные
  gzip JSONL последних 5 succeeded + 5 failed/dead_letter/interrupted, pinned не
  удаляются. Новая таблица/миграция обязательна для любого нового run-контура.
- `parser-dream --target-mode native --watch --apply` — автономный режим без corpus; apply не должен
  запускать grammar rewrite по одному candidate, только typed operations через
  обычные гейты. `dead_letter` после исчерпания attempts — честный статус, не `ok`.
- Trace run-specific: `tmp/dream_runs/<id>/` + recovery observations + localization;
  второй агент читает artifacts только read-only через `runtime`.

## Code Evolution / Trace Analysis (read-only)

- `CODE_EVOLUTION.md` — действующий контракт tool-less анализатора. Автоматический
  apply/auto-merge не реализован и не разрешён этим контуром.
- Каждый finding содержит хотя бы один существующий trace_id/feedback_id, фактические
  evidence, minimal_change, required_tests и confidence (`confirmed/reproduced/
  suspected/interpretation`). Неизвестные ссылки отклоняют весь run без baseline advance.
- `parser_observation_traces` хранит gzip JSONL последних 5 succeeded + 5 failed;
  `durable_trajectory` дополнительно обновляет `running` row после каждого event и фильтрует shared append-only JSONL
  по `trace_id`; финал обновляет status без потери событий.
  `parser_analysis_runs` — runs/evidence snapshots; `parser_analysis_findings` — каждый
  validated finding отдельно. Анализатор читает traces только из СУБД.
- Автозапуск после 5 новых parser ID подключён к CLI/corpus/ingestion/watch;
  `parser-analyze --force` — ручной запуск. Модель получает `invoke` без tools;
  записи результатов выполняет контроллер через storage.
- Исторические примеры в документации не описывай как вывод текущего анализатора,
  если они не прочитаны из сохранённого analysis run.

## Известные долги (зафиксировано, не делать молча)

- **Закрытие почты в сне раньше гейтов (закрыто 2026-12-14)** — инвариант сна
  переформулирован честно: работа → детерминированная компактификация ПОСЛЕ работы
  под equivalence-гейтом → верификация/публикация при всём зелёном → закрытие
  почты последним шагом. Фактический порядок «почта до компактизации» в
  `apply_dream` был верен по существу (компактизация подчищает результат recovery);
  ошибочным был резолв: recovery/`process_extraction_feedback` закрывали feedback
  до гейтов, и при падении компактизации письма оставались закрытыми при
  непрошедшем сне. Теперь закрытие — финальный шаг: `_resolve_mail` + резолв
  verified-extraction только при зелёных verification/compaction/localization
  (`entrypoints/dream.py`); пин — `test_apply_dream_keeps_mail_open_when_gate_fails`.

- **`inspect_unknown_component_crash` (закрыто 2026-12-16)** — `inspect` с
  несуществующим `component_name` возвращает `component_not_found` в
  `agent/tools.py:inspect`. Другие внутренние исключения содержат `exception_type`;
  ожидаемые ошибки имеют отдельные коды вместо общего `tool_execution_failed`.

- **Триаж «id=1» из прогонов smoke_clean_db (закрыт 2026-12-12)** — это не
  жалоба модели, а runner-фидбек `invalid_response` (blocking=true, agent=parser):
  в f052 модель feedback не вызывала вовсе («id=1» в трассе — ещё и `research_id`
  в `case_submitted`), в перезапуске 19:13Z запись видна как событие
  `runner_feedback` + строка ящика `status=resolved` — цикл сам отверг/вернул
  ответ и модель починила его до submit. Два `Error invoking tool 'set_case'` в
  f052 — recoverable-ошибки валидации (`parsers.0.required_fields: Field required`,
  `contract_source_mismatch:pri:$raw.pri`), самовылечены за секунды. Открытых
  фидбеков в ящике нет. Шум, не долг.

- **Compaction истории наблюдения — реализована (2026-12).** Механика — общее
  ядро `agent_core.compaction` (`wrap_model_call` + `override`): tool-результаты
  и большие args AI tool calls старше `PARSER_AGENT_COMPACT_KEEP_ROUNDS` (default 6)
  сворачиваются в дайджест `PARSER_AGENT_COMPACT_PREVIEW` символов только в
  model-запросе; персистентная история, checkpoint-ledger и трасса остаются
  полными (не путать с
  `compact_snapshot` — сжатие реестра, другое). Факт свёртки — событие
  `compaction` в трассе (custom-канал stream, `kind=compaction`).
  Базовый замер до включения: тяжёлое наблюдение 38–40 вызовов, ~1.6–1.8M input
  при пике 87K из окна 138K. **Боевой замер снят (2026-12-12)**, один и тот же
  smoke на чистой БД (`tmp/smoke_clean_db*.trace.jsonl`, одинаковый RAW):
  до compaction — 0.70–1.78M input при пике 57.6–87.0K (разбег траекторий);
  после — 0.96M/пик 52.3K (32 вызова, 25 фолдов, submit OK) и 1.18M/пик 59.4K
  (31 вызов, 24 фолда, submit OK). Итог: пик input срезан до ~52–59K (был до
  87K из окна 138K), суммарный input равного тяжёлого прогона 1.78M→0.96–1.18M
  (≈1.5–2×), экономию ×2–3 из долга считать НЕ подтверждённой; цикл не сломан
  (submit + полная трасса в обоих прогонах со свёрткой).

- **Фидбеки модели после LLM-прогонов разбираются обязательно** — после каждого
  живого прогона смотри `list_feedback` + `feedback(report)` в трассе. Ящик живёт
  в пересоздаваемой `parser_test`, вечная память — JSONL-трассы. Инцидент
  `KeyError: 'script'` из боя 4 воспроизведён и закрыт schema lock; правила разбора
  остальных жалоб — `ERROR_HANDLING.md`.

- **Финализация case-form и Registry history (закрыто 2026-12-21).**
  - `draft_evidence_append_only`: позитивные RAW остаются append-only, но case на
    той же RAW заменяет прежний expected, а `negative_evidence` — replacement-set
    текущей версии. История релизов больше не воскрешает удалённые assertions;
    пины — `test_current_evidence_replaces_stale_expected_and_negative_assertions`
    и `test_corrected_negative_is_not_resurrected_by_release_history`.
  - `validate_release_evidence_typing`: derive пустого expected дополнен заменой
    stale expected текущей версии; изменённые/удалённые captures не смешиваются
    со старым словарём.
  - Текстовый ParserResponse без submit больше не принимается. Loop завершает
    наблюдение только submit текущего case; case-aware tools ограничены его
    ContextVar-scope до любых side effects. Пины —
    `test_valid_final_json_without_current_case_submit_is_not_accepted`,
    `test_case_tools_reject_other_case_before_any_side_effect`,
    `test_submit_from_another_case_is_not_accepted`.
  - Dream читает полный typed requirement из Exchange payload; обратного импорта
    `normalization_agent.storage` нет. ID-only legacy mail остаётся открытым с
    `typed_requirement_not_found`, malformed payload — `typed_requirement_invalid`.
  - Semantic search не использует `zip` при разной размерности vectors: результат
    честно деградирует в `lexical_fallback:embedding_provider_dimension_mismatch`.
  - MP SDK/reference коды проверяются в тестах фактического эмитента
    `mp_siem_sdk`; parser checker объединяет локальные и SDK test roots.

- **Граница этой финализации.** Открытый `ToolResult` остаётся документированным
  маркером, полная декомпозиция ResearchReport и Code Evolution auto-apply не являются
  долгом текущего контура. Общие находки `agent_core` закрыты 2026-12-21: vectors
  проверяются на numeric/finite/nonzero, websearch блокирует известные RAW/IPv4/IPv6
  до HTTP и честно документирует conservative, а не абсолютную гарантию. Прогоны всех
  потребителей и live-smoke выполнены в общем audit remediation.