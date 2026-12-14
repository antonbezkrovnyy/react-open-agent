# DESIGN: нормализатор по подходам parser-agent (паритет структур)

Записано 2026-12-12 по итогам аудита parser-agent (см. `parser_agent/agent/AUDIT.md`,
`DESIGN_case-form.md`). Цель — **два агента читаются одинаково**: один протокол,
одни имена, одна документация. Не «общий код любой ценой», а изоморфизм
структуры и имён; дублирование агентской семантики допустимо, дублирование
механизмов — нет (см. «Что общее»).

Текущее состояние нормализатора: плоский пакет ~5k строк (`schemas.py`,
`service.py`, `runtime.py`, `storage.py`, `agent/…` в одном каталоге). Домен уже
зрелый (реестр полей/value sets/lookups/transforms/components/profiles,
`RegistryModel`, content-hash, evidence с негативными примерами, lineage).
Агентский контур — ровно parser-agent **до case-form**: `NormalizationResponse`
диктуется моделью, включая `decision` и `state_hash`, который модель «обязуется
взять из validate_draft» на слово.

## Задача (проговорена 2026-12-12 с владельцем)

**Вход** — разбор конкретного парсера: `parser_id` + captures + raw + контекст
(reference_time, timezone). **Выход** — семантически насыщенная запись этого
парсера: типизированные поля из собственного словаря `FieldDefinition`, значения
из контролируемых `ValueSet`, доопределённые `LookupDefinition`/
`TransformDefinition` (event_time с rollover, severity-коды → смысл), с
происхождением каждого поля (`lineage`). **Парсер превращает текст в поля,
нормализатор — поля в смысл этого парсера.**

Границы, зафиксированы владельцем:

1. **Канонической модели экосистемы нет и здесь её не строят** — сведение
   семейств к общей таксономии есть задача слоя-маппера (третий слой, его ещё
   нет). Нормализатор нормализует **относительно своего парсера**; словарь
   полей — собственный реестр, растёт эволюционно через draft→validate→publish,
   меж-семейственное согласование — только предложениями (parser-у —
   `DreamProposal`, мапперу — позже, тем же каналом).
2. **Режим отказа — явный, не деградация** (так уже делает `service.py`):
   провальная запись — `ok:false` + `errors` кодами; частичный `normalized`
   допускается как диагностика, но не как успех; в release без полного прогона
   evidence гейт не пускает ничего. Тихой подмены значений «чтобы прошло» нет:
   недоопределённое значение — либо честно `blocked` с blocking feedback, либо
   явная ошибка в errors.
3. **Профиль жёстко привязан к парсеру**: `parser_id` + `parser_release` —
   часть идентичности профиля (с этим и приходит `stale_draft`/`stale_evidence`
   логика: новый релиз парсера делает профиль черновиком-к-пересмотру, а не
   «вроде совместим»).

Детерминированное ядро (применение профиля) — код, LLM в нём не участвует.
LLM нужен ровно там, где смысл не выводится: неизвестное значение вне lookup /
value set; новый парсер без профиля; согласование словарей как предложения.

**Единица задачи — парсер, не «надо ли».** Профиль нужен каждому парсеру
активного релиза — это требование покрытия, а не решение агента; вопрос «надо
ли нормализовать этот парсер» в протоколе не выражаем. Вердикты описывают
состояние покрытия: `reuse` = «уже построено» (констатация, не отказ от
работы), `extend` / `new_profile` = покрытие достроено и опубликовано,
`blocked` = «не могу достроить сейчас» с обязательным конкретным требованием
(нет образцов разбора для evidence → прошу корпус; смысл значения не
документирован → прошу источник; релиз парсера не стыкуется с captures →
предложение парсер-агенту). «Не надо» — невалидный вывод; «не смог без X» —
валиден только с названным X через blocking feedback.

**Профиль может уже существовать — и это штатная ветка, а не исключение**
(проверка первична, как `inspect` у парсера): активный профиль на этот
`parser_id`+`parser_release` → запись нормализуется кодом без агента вообще.
Новый релиз парсера при неизменном `record_schema` → прежний профиль корректен
по построению, **перепривязка (`rebind`) — детерминированная рутина, не
агентная задача**; агент вызывается, только когда schema/захваты сдвинулись,
профиля нет или evidence на новых образцах не сходится.

## Инварианты (те же, что у парсера)

1. Каждый байт ответа, который можно вывести кодом, выводит код; LLM отдаёт
   только непредсказуемое (обоснование, исследования, смысл полей).
2. Домен гарантирует форму и идентичность, engine — смысл, storage —
   персистентность, services — оркестрацию, agent — решение LLM.
3. Коды ошибок — публичный контракт границы LLM: единый каталог, recovery у
   каждого llm-кода, машинная проверка покрытости.
4. Зависимость наружу запрещена (import-linter), «на всякий случай» запрещено.

## Фаза 0 — статические швы

1. **Слои**: `schemas.py` → `domain/`; чистое применение profile к captures
   (сегменты из `transforms.py`/`extraction.py` без I/O) → `engine/`;
   SQLAlchemy → `storage/`; оркестрация → `services/`; цикл остаётся `agent/`.
   Четыре контракта import-linter, как у парсера. Особый контракт: импорт
   parser_agent разрешён только на `parser_agent.domain.models.*` (общие
   primitives) и на `parser_agent.engine` как библиотеку (уже так в тестах).
2. **`ERROR_CATALOG` нормализатора**: свести raise-строки валидаторов и
   `NormalizationResult.errors` в каталог `domain/models/errors.py` со
   spec-записями (meaning/recovery/llm). Свой `scripts/check_error_codes.py`
   (выводится из каталога; llm-код без recovery — блокировка).
3. **Типизированные ответы инструментов**: envelope `ToolResult`
   (`schema_version`, `ok`, `error`, `recovery`, `details`), коды вместо прозы;
   middleware — кодовый passthrough + `invalid_tool_arguments`, как у парсера.

## Фаза 1 — case-form (сердце переноса)

- `run_observation(record)` заводит форму (`normalization_cases`, миграция,
  `storage/cases.py`, `services/cases.py` — имена дословно как у парсера).
- Модель заполняет слоты (`reason`, `limitations`, research-отчёт), работает
  инструментами (`inspect`, `execute`, `save_draft`, `validate_draft`,
  `publish_draft`, `feedback`, `explain`, `set_case`, `case_status`, `submit`).
- **`decision` выводит система** (`derive_verdict`), словарь доменный (см.
  «Решения», п.1): profile на этот `parser_id`+release есть в active release и
  не менялся с base_release → `reuse`; появился за время кейса → `new_profile`;
  изменён → `extend`; нормализация невозможна (не покрыто / неизвестное
  значение без документированного смысла / релиз парсера не стыкуется) →
  `blocked` с обязательным открытым blocking feedback.
- **`state_hash` берётся из валидированного черновика в БД**, не из слов модели.
- **Submit-гейт** (runner-проверки внутри submit): правила ссылаются на
  объявленные inputs (уже есть в валидаторах), evidence прогнаны движком,
  lineage покрывает `required_fields`, `negative_evidence` не матчится,
  `blocked` — только с открытым blocking feedback. Отказ гейта несёт `details` с
  точным расхождением и recovery с точечным починочным вызовом (урок боев
  3–4 парсера: не переотправлять отчёт, чинить секцию).
- **Derive evidence**: пустой `NormalizationEvidence.expected` дописывается
  прогоном profile по `raw+context` на сборке; непустые never rewritten (пин
  поведения). Неразобранная строка остаётся пустой — validate честно ругается.

## Фаза 1б — lifecycle и защитные контуры (то, что часто забывают)

- **stale-draft**: черновик протухает при новом active release (`stale_draft`
  код, проверка на validate/publish) — profile привязан к parser_release.
- **Attach**: `save_draft(case_id=…)` привязывает черновик к case; research —
  к case; GC — чистилка stale-draft по base_release и политика забытых
  open-case (риск зафиксирован в DESIGN парсера §6 — решать на фазе 1, не «на
  потом»).
- **Runner-feedback контур**: провал runner-проверок → `feedback.runner_problem`
  (детали+код), успех → `resolve_recovered`; не разовые жалобы, а замыкание.
- **Kill-guard только на мутациях** (`mutates` — метаданные инструмента);
  read-only провалы дают коррекцию, не убивают прогон; параллельные
  ToolMessage учитываются все.

## Фаза 2 — цикл, промпты, измерение (дословный перенос)

- `limits.py` env-таблицей (model calls / tool calls / deadline) + `metrics.py`
  с честным `token_usage_status` из `usage_metadata`.
- `checkpoint.py`: каждые N tool-вызовов MEMORY-блок («что уже пробовано» +
  attempt ledger) и чекпойнт в трассу.
- `trajectory.py`: JSONL-трасса (trace_start с case_id, промпт+хэши,
  tool_call с аргументами, дедуп по sha256) + **боевые smoke на чистой БД с
  реальным LLM** как ритуал приёмки; трассы — источник решений (урок фазы 4
  парсера: сначала данные, потом декомпозиция).
- `prompts/__init__.py`: единая точка сборки (`system_prompt()`,
  `observation_prompt(record, case_id)`), `PROMPT_VERSION`, хэш в трассу,
  **untrusted-граница `<log>` с экранированием** — вход нормализатора чужие
  captures/RAW, вектор инъекций даже важнее, чем у парсера; golden на
  собранные тексты + тест на подделку границы.
- Web-search (словари значений, семантика полей вендора) — только обезличенные
  идентификаторы, те же гарды (без RAW/IP/наблюдаемых значений, ≤300).
- Semantic index: атомарная пересборка с publish, честный `mode` в каждом
  ответе (`semantic` / `lexical` / `lexical_fallback:<диагноз>`).
- Characterization-тесты движка (детерминизм, тики, goldens), `check_domain_docs`
  на полноту описаний домена, README+AGENTS каждого слоя.
- Compaction истории — **сделана обоими агентами (2026-12, разблокировано
  владельцем)**: механика в `agent_core.compaction`, конфиг — env-таблица каждого
  цикла (`*_AGENT_COMPACT_KEEP_ROUNDS`/`..._PREVIEW`), фолд только в
  model-запросе, в трассе — событие `compaction`. Боевые замеры сняты (2026-12-12):
  нормализатор — smoke со свёрткой, пик input 31.8K→22K; парсер — равный smoke на
  чистой БД: пик 57.6–87.0K→52.3–59.4K, суммарный input тяжёлого прогона
  1.78M→0.96–1.18M (≈1.5–2×, не ×2–3 из исходного долга), submit/трасса целы.

## Что общее (факторизуем сразу), что нет (правило трёх)

Общее ядро механизмов (без агентской семантики) — вынести в общий пакет
(`agent_core` или `shared_kernel`) при фазе 0–1, синхронно в обоих агентах:
`primitives`/`RegistryModel` (уже общие), `TrajectoryRecorder`, скрипт
`check_error_codes.py` (параметризуется путём каталога), web-search гарды,
сборщик промптов (`prompts/__init__`-каркас: версия/хэш/escape), envelope
`ToolResult`.

**Реализовано (2026-12):** `src/agent_core` — отдельный editable-пакет
(потребители: оба агента и web). Переехали без изменения поведения:
`trajectory.py` (шов нормализатора на `parser_agent.agent.trajectory` удалён),
`prompting.py` (`prompt_hash`/`escape_log_markers`, копии были идентичны),
`checks.py` (движки `main_error_codes`/`main_domain_docs`; скрипты агентов —
тонкие конфиг-обёртки). Добавлено как общий механизм: `compaction.py`
(детерминированная свёртка старых tool-результатов в model-запросе — рычаг из
долга «Compaction»; подключена к обоим циклам: нормализатор — middleware в
`run_suggest`, парсер — в `make_agent`, факт свёртки — событие `compaction`
в трассе обоих). Не вынесено
сознательно: primitives/ToolResult — доменная форма агентов (идентичность, не
механика).

**Закрыты швы общего ядра (2026-12-14, по решению владельца — «доделывай»):**
из парсера в `agent_core` переехали без изменения поведения `agent/model.py` →
`llm.py` (только конструирование ChatDeepSeek; env-обвязка `make_model()` —
тонкая копия у каждого агента), `agent/metrics.py` → `metrics.py` (у парсера —
ре-экспорт), `unwrap_json_fence` → `prompting.py`, гарды+HTTP из
`services/websearch.py` → `websearch.py` (сервисы обоих агентов — ENV-обвязки:
парсерный сохраняет патч-точки `registry_web.httpx`/`registry_web.config_value`,
тул нормализатора — свою точку `tools.searxng_search`), механизм эмбеддингов из
`services/semantic.py` → `embedding.py` (конфиг, OpenAI-клиент и `model_name()`
— у агентов). Seam-контракт нормализатора: 16 `ignore_imports` → 4 (runtime-фасад
×2, feedback-мост, component_items — осознанные интерфейсы, не долг). Ядро не
читает конфигурацию: `config_value`/клиенты приходят параметрами.

**Добавлено как общий механизм (2026-12-12, по решению владельца):**
`exchange.py` — контракт обмена требованиями (`ExchangeRequest` /
`ExchangeResponse`, идемпотентный `signature()`, открытый `payload`, без
закрытого списка агентов) и `dream_trigger.py` — триггер сна по времени или
объёму входа. Инвариант сна (переформулирован 2026-12-14): **работа
(recovery/кандидаты) → детерминированная компактификация после работы под
equivalence-гейтом → верификация/публикация только при всём зелёном →
закрытие почты последним шагом** — так устроены `run_dream` нормализатора
и `apply_dream` парсера. Агенты ещё не
переподключены: существующие ящики (feedback-контракт парсера, собственный
ящик нормализатора) живут как жили; adoption — вместе с третьим агентом
(mapper), когда closed-наборы `parser|normalization` в guard-кодах будут
расширяться осознанно.

**Не** выносить: loop/limits/cases/validation/проверки гейта — это смысловое
ядро агента, факторизуется при третьем агенте или явном дрейфе; сейчас —
изоморфное копирование имён и структуры.

## Решения до старта (зафиксировать в коде вместе с фазой 1)

1. **Вердикты — доменные, унифицируется механизм, не словарь** (решение
   владельца 2026-12-12): `reuse / extend / new_profile / blocked`.
   Не мигрируем на терминологию парсера — `branch` здесь не про что, а
   `blocked` («не могу вывести смысл, пока не случится X») точнее `unknown`
   («не могу разобрать строку»): парсинг — механика, нормализация — семантика.
   Униформа в том, что вердикт **выводится системой** (dispatch профиля +
   diff с base_release), а не диктуется моделью, и что `blocked` симметричен
   unknown-гейту парсера.
2. `blocked` без открытой blocking feedback — невалиден и не сабмитится
   (гейт, не опция) — зеркало unknown-правила парсера.
3. Тестовая БД — изолированная `normalization_test` по образцу `parser_test`;
   conftest-сброс; БД-тесты под маркером.

## Порядок работ

Фаза 0 → фаза 1 (+1б вместе) → фаза 2, приёмка каждого этапа: линтеры,
контракты, полный pytest с БД, затем боевой smoke с реальным LLM на чистой
БД (сравнительная таблица метрик, как у парсера: peak input/output на вызов,
всего токенов, попытки submit, форма ретрая, derived-вердикт).

## Статус (2026-12, аудит по коммитам)

**Фаза 1 — выполнена.** Кирпичи `id`/`identified()` + гейт `brick_id_mismatch`
(`433acee`); case-form models/storage/services (`9479d4c`); case-инструменты
`set_case/case_status/submit` с code-деривацией вердикта (`e75e281`); post-loop
code-ритуал (`150c92e`); submit-гейт цикла + order-insensitive `content_hash`
(`24ec25f`).

**Фаза 1б — выполнена** (`cc4f716`): runner-контур (`runner_problem`/
`resolve_recovered`), kill-guard только на мутациях (`RegistryTool.mutates`),
GC забытых open-кейсов в `stale` (без миграции — plain String статус).

**Фаза 2 — выполнена:**
- 2а prompts-пакет: `system_prompt()`/`observation_prompt()`, `<log>`-граница
  с экранированием, `PROMPT_VERSION=v3`, goldens + тест подделки границы
  (`d9c4e39`);
- 2б `limits.py` env-таблицей в цикле, коды бюджета в каталоге (`5c4ea10`);
- 2в `checkpoint.py` + JSONL-трасса (`TrajectoryRecorder`, prompt-хэш в
  `trace_start`, `trajectory_path` в `suggest`, смок пишет трассу) (`4890458`);
- 2г research заводит observation-case, runtime-фасад case-имён (`ceb2f55`);
- 2д `web_search` через общий SearXNG-сервис с гардами обезличивания, коды в
  каталоге (`bb1559e`);
- remainder: `check_domain_docs.py` + полная документированность домена
  (`46fba54`); README+AGENTS всех слоёв + characterization golden движка
  (`tests/fixtures/engine/normalize_result.json`) — финальный чанк фазы;
- честный `mode`/атомарная переиндексация семантики и `token_usage_status`
  оказались на месте раньше плана (seam `metrics`/`semantic` парсера);
- compaction — сознательно **не** сделана (решение общее с парсером, владелец
  отложил).

**Отклонение от решения 3 (зафиксировано):** тесты используют общую
`parser_test` БД, а не отдельную `normalization_test`. Причина: runtime-факт —
нормализатор читает релизы парсера из той же БД (`services.parser_registry`),
и фикстуры сеют оба контура вместе; изоляция достигнута раздельными таблицами
(`normalization_*`) и раздельными alembic-версиями, conftest отказывается
сбрасывать любую не-test БД. Отдельная БД добавила бы кросс-БД сидение,
которого в runtime нет.

**Приёмка:** каждый чанк — ruff + 5 контрактов + полный pytest (151) + web
suite; после 2а–2д — боевой smoke на живой LLM. Финальный smoke-приёмка
(чистая БД, solaris evidence, таблица метрик из трассы):

| Метрика | Значение |
|---|---|
| ok / decision / derived verdict | true / `extend` / `extend` (case `submitted`) |
| model calls / peak input / peak output | 20 / 36 637 / 1 601 |
| total tokens / status | 497 333 / `available` (метрики цикла == трассе) |
| submit attempts / completion attempts | 1 / 1 (`budget_exceeded=false`) |
| trace | 73 события, 13 инструментов, duplicates=3 (read-only re-check перед submit, kill-guard корректно молчит) |
| feedback-ящик после прогона | пуст |
| время | ~55 с |

Пик input 36.6K при ~25K на вызов в среднем — аргумент в пользу compaction,
но решение общее с парсером и отложено владельцем (см. «Известные долги»).

**Сверх плана (2026-12, по боевым smoke):**
- `new_profile` на вендорном корпусе Cisco (пустой реестр): decision/вердикт
  `new_profile`, 4 правила + Evidence, submitted с первой попытки — граница
  вердиктной деривации подтверждена на живом профиле;
- cross-agent pipeline (parser-agent -> нормализатор на живых моделях): шаг
  парсера дал новый `openssh.accepted_publickey` + captures, нормализатор на
  captures построил профиль; первый прогон B вскрыл слепой kill (см. ниже) и
  корректную работу обратной связи (`unsupported_transform:to_int` +
  recursion stop ушли в ящик, structured stop без зависания) — ловушка была в
  формулировке теста (transform при пустом реестре), не в продукте;
- общий ядро `src/agent_core` (см. «Что общее» выше) + кат-овер обоих агентов;
- видимость kill: `recursion_partial_recovered` из prod-checkpointer — тест
  `test_recursion_kill_recovers_partial_trace`.

## Остаток паритета (2026-12)

Инструментарий и ритуалы приведены к виду парсера: `justfile` (`test`/`test-fast`/
`check`/`contract`/`error-codes`/`domain-docs`/`characterization`/`db`/`db-fast`/
`lint`/`types` + docker-рецепты), `alembic.ini` (тот же CLI-путь миграций, что в
`checks/check-db.ps1`; `alembic` теперь объявлена прямой зависимостью, а не
транзитивной парсера), `pytest-xdist` в dev-группе и `db-fast` (`-m db -n 2`, воркеры
в своих `parser_test_gwN` — conftest). `tests/conftest.py` изоморфен парсерному:
env-дефолт `parser_test`, CREATE DATABASE лениво (быстрый гейт не требует Postgres),
схема — один раз на сессию воркера, между тестами TRUNCATE со сбросом обеих
alembic-версий (было: drop/create дважды на тест). Быстрый гейт монорепо проверяет
пакету контракты слоёв (`checks/check-fast.ps1` + `lint-imports`).

Тестовый контур цикла разложен по парсерным именам: `test_agent_limits.py`
(бюджет, kill, compaction-wiring), `test_checkpoint.py`, `test_web_search.py`,
помощники цикла — `tests/agent_support.py`. Заодно честно помечен БД-тестом
`test_capture_research_publish_and_reload_through_service`: sqlite у него только
хранилище нормализатора, а `research` читает active release парсера
(`services.cases` → seam `parser_registry`) и раньше проходил только потому, что
оператор держал `PARSER_DATABASE_URL` в окружении.

Сознательные отличия (не «недоделано», а следует из формы задачи):

- **Тестовая БД — общая `parser_test`** (отклонение от решения 3, зафиксировано выше);
  conftest отказывается сбрасывать не-test БД.
- **pyright в гейте (закрыто в этом же проходе)**: долг из 43 ошибок типа разобран,
  не «глушением»: `session.get(...) → None` в `storage/`/`services/` получили
  guard-коды каталога (`normalization_draft_not_found`,
  `normalization_research_not_found`, `requirement_not_found`, новый
  `normalization_active_release_metadata_missing`), движок на порчу данных отвечает
  новым `invalid_rule_source` вместо падения, в `loop` починен живой баг
  (`completion_recovery(..., error=...)` — TypeError на ветке `invalid_work`).
  Фабрики цикла (`agent_factory`/`model_factory`) стали обязательными
  keyword-параметрами. Пины: `test_missing_rows_raise_catalog_codes_not_attribute_error`,
  `test_engine_reports_corrupted_rule_source_as_code`.
- **`entrypoints/` тоньше**: у нормализатора нет corpus/visualize-домена; dream
  живёт командой CLI, отдельного `entrypoints/dream.py` не требуется.
- **`services/workbench.py` не разбит** на components/preview/suggestions: у
  парсера разбиение вызвано размером grammar-workbench, здесь файл держит один
  контракт рабочей копии. Разбивать при следующем содержательном изменении.

Открытый долг паритета — швы к внутренностям `parser_agent` — закрыт 2026-12-14:
механизмы модели/метрик/фенса/веб-поиска/эмбеддингов вынесены в `agent_core`
(см. «Что общее»), `TODO(shared-kernel)` в pyproject больше нет. Из «Остатка
паритета» осознанно остаются жить как отложенные решения: разукрупнение
`services/workbench.py`/`entrypoints/cli.py` и adoption `agent_core.exchange`/
`dream_trigger` (вместе с третьим агентом) — общие решения владельца, не молча.
