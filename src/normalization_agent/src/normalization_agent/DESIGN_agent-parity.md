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
   evidence гейт не пускает ничего. Тихой подмены unknown-значениями «чтобы
   прошло» нет — unknown наружу идёт только как unknown+blocking feedback.
3. **Профиль жёстко привязан к парсеру**: `parser_id` + `parser_release` —
   часть идентичности профиля (с этим и приходит `stale_draft`/`stale_evidence`
   логика: новый релиз парсера делает профиль черновиком-к-пересмотру, а не
   «вроде совместим»).

Детерминированное ядро (применение профиля) — код, LLM в нём не участвует.
LLM нужен ровно там, где смысл не выводится: неизвестное значение вне lookup /
value set; новый парсер без профиля; согласование словарей как предложения.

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
- **`decision` выводит система** (`derive_verdict`): profile на этот
  `parser_id`+release есть в active release и не менялся с base_release →
  `reuse`; появился → `new_branch`; изменён → `extend`; dispatch (подбор
  profile) не покрыл → `unknown` и обязателен открытый blocking feedback.
- **`state_hash` берётся из валидированного черновика в БД**, не из слов модели.
- **Submit-гейт** (runner-проверки внутри submit): правила ссылаются на
  объявленные inputs (уже есть в валидаторах), evidence прогнаны движком,
  lineage покрывает `required_fields`, `negative_evidence` не матчится,
  `unknown` — только с blocking feedback. Отказ гейта несёт `details` с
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
- Compaction истории — **не делать молча**; у парсера отложена владельцем
  (см. AGENTS.md парсера, «Известные долги»). Данные трасс обоих агентов —
  копить в одном формате, решение общее.

## Что общее (факторизуем сразу), что нет (правило трёх)

Общее ядро механизмов (без агентской семантики) — вынести в общий пакет
(`agent_core` или `shared_kernel`) при фазе 0–1, синхронно в обоих агентах:
`primitives`/`RegistryModel` (уже общие), `TrajectoryRecorder`, скрипт
`check_error_codes.py` (параметризуется путём каталога), web-search гарды,
сборщик промптов (`prompts/__init__`-каркас: версия/хэш/escape), envelope
`ToolResult`.

**Не** выносить: loop/limits/cases/validation/проверки гейта — это смысловое
ядро агента, факторизуется при третьем агенте или явном дрейфе; сейчас —
изоморфное копирование имён и структуры.

## Решения до старта (зафиксировать в коде вместе с фазой 1)

1. **Вердикты**: `reuse / extend / new_branch / unknown` вместо
   `reuse / extend / new_profile / blocked` (blocked → unknown с blocking
   feedback; new_profile → new_branch). Миграция фикстур и тестов.
2. Unknown без открытой blocking feedback — невалиден и не сабмитится (гейт,
   не опция).
3. Тестовая БД — изолированная `normalization_test` по образцу `parser_test`;
   conftest-сброс; БД-тесты под маркером.

## Порядок работ

Фаза 0 → фаза 1 (+1б вместе) → фаза 2, приёмка каждого этапа: линтеры,
контракты, полный pytest с БД, затем боевой smoke с реальным LLM на чистой
БД (сравнительная таблица метрик, как у парсера: peak input/output на вызов,
всего токенов, попытки submit, форма ретрая, derived-вердикт).
