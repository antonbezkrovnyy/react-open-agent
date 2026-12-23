# AGENTS.md — корень монорепо

Правила работы по экосистеме целиком. `README.md` рядом — что это; инструкции
внутри пакетов (`src/*/AGENTS.md`, `src/*/src/*/domain/AGENTS.md` и т.д.) —
верх над этим файлом в границах пакета. Я здесь решаю только то, что касается
нескольких пакетов сразу.

## Карта: где какие инструкции

| Область | Главный док |
|---|---|
| Парсер (извлечение грамматики) | `src/parser_agent/AGENTS.md` |
| Нормализатор (capture → record) | `src/normalization_agent/AGENTS.md` |
| Таксономия (normalized → MP SIEM) | `src/taxonomy_agent/AGENTS.md` (+ `AUDIT.md`) |
| Общее ядро механизмов | `src/agent_core/AGENTS.md` (расширения — обсуждать до кода) |
| Combined authoring workflow | `src/coordinated_workflow/AGENTS.md` (точка входа RAW/corpus; вызывает агентов и rule library) |
| Синхронный runtime для сообщений | `src/runtime_gateway/AGENTS.md` + корневые `RUNTIME.md`/`compose.yaml` (HTTP-only, без LLM/публикаций) |
| RuleSpec/RuleBundle и backends | `src/rule_orchestration/AGENTS.md` (детерминированная библиотека coordinated workflow; без LLM/runtime) |
| Официальный MP SDK adapter | `src/mp_siem_sdk/AGENTS.md` (rcc/normalizer-cli и reference search; без своего XP) |
| Logicore normalization export | `src/logicore_export/AGENTS.md` + `src/mpsiem_xp_converter/AGENTS.md` (HTTP-only source; без БД/LLM) |
| Веб-оператор | `src/web/` (README/pyproject пакета) |
| Инфраструктура | `src/parser_agent/compose.yaml` (standalone parser), `src/deploy/compose.yaml` (shared/legacy) |

## Непреодолимые правила (работают везде)

- **Слои форсируются import-linter** — нарушение контракта не обсуждается;
  правка чужого пакета ради своей удобства — сначала прочитай AGENTS чужого
  пакета.
- **Коды ошибок — публичный контракт** (доходят до LLM): новый код = запись в
  `ERROR_CATALOG` + bare-литерал в тестах; меняешь состав — синхронизируй
  всех агентов, у которых код используется.
- **Вердикты деривирует код, не модель**; вердикт/статус-машины — закрытые
  каталоги домена. «Починить» это промптом модели — сломать контракт.
- **Промпты агентов — единый контракт, а не кастом под задачу.** Если модель
  ведёт себя неправильно на конкретных входных данных, чини системный/инструментальный
  промпт агента или описания тулов, а не подгоняй одноразовый user prompt / task
  под эту строку. Кастомные промпты для отдельных строк скрывают баги и ломают
  повторяемость на других данных.
- **Домены ядро не импортируют, ядро агентов не знает.** Новый механизм в
  `agent_core` — только обкатанный/решённый владельцем; остальное живёт в
  агенте.
- Новые таблицы/модули/имена — вместе с потребителем; «на всякий случай»
  запрещено (см. AGENTS слоёв).

## Границы контуров

- Parser Dream (`src/parser_agent/DREAM.md`) обслуживает только Parser Registry:
  grammar, captures, evidence, compaction, localization и replay.
- Normalization самостоятельно решает типы, канонические поля и transforms; parser
  не назначает ему работу. Требуется только `extraction_requirement` при недостающем
  исполняемом capture.
- Taxonomy самостоятельно отображает normalized-поля в MP SIEM, используя полный
  taxonomy reference, обычный/semantic поиск и mapping lineage. RAW не является
  источником mapping. Runtime принимает typed observation; при недостающем semantic input
  Taxonomy RequirementClient запрашивает capabilities у Normalization через typed durable Exchange.
  `TAXONOMY_MODE` default `factory`, MP — только явный opt-in. Factory Core v2 стабилен из десяти полей;
  `event_type` — массив semantic dictionary values с `module_refs`, `event_modules` — точные имена фактически
  применённых modules. Обязательный `origin_v1` создаёт модель как обычную model-authored extension; отдельного
  `FactoryResult.origin`, code-owned Origin-схемы и origin-specific executor нет. `persist=none` — default;
  `persist=runtime` явно разрешает immutable archive + ten-column ClickHouse Core с read-back/retry gates.
  `materialize=never|auto` управляет отдельной lazy materialization typed modules через тот же
  `apply_factory`; готовность требует exact source-set identity и physical/logical read-back. Root Compose
  использует SeaweedFS + Iceberg + Polaris и pinned snapshots; local Parquet остаётся isolated-test fallback.
  `/v1/factory/events/search` возвращает только полное `core + applied_modules + lineage + releases`; partial
  coverage даёт `materialization_required|materialization_incomplete` без частичного event payload.
- MP SIEM SDK (`src/mp_siem_sdk`) — независимый adapter официальных `rcc` и
  `normalizer-cli` плюс поиск по документации. Доступен всем трёх агентам без reverse
  dependencies. Не является реализацией XP и не заменяет официальный runtime.
- Logicore Export (`src/logicore_export`) — независимый read-only HTTP-сервис последних
  MP XP normalization rules в общий Saturn YAML и development report. Источником является только
  MP-mode Taxonomy `/v1/mp-artifacts/latest-formulas`; БД/agents/Factory/Gateway он не импортирует.
  Vendored `src/mpsiem_xp_converter` используется только через публичный normalization facade;
  failed rules пропускаются без LLM/repair и не считаются Logicore runtime acceptance.
- Coordinated Workflow (`src/coordinated_workflow`) — опциональная точка входа новых
  RAW/corpus для combined authoring. Вызывает parser/normalization/taxonomy через их
  контракты и затем rule library; standalone parser его не импортирует. Текущий срез —
  RuBackup onboarding/reuse, не универсальный clean-slate generator и не production data plane.
- Runtime Gateway (`src/runtime_gateway`) — отдельный HTTP-only composition root: RAW → captures →
  normalized → event. Не импортирует агентов и сам не пишет cases/drafts/releases. В `authoring=auto`
  отсутствующие parser/profile/mapping/XP исследуются через owning `/v1/research` и их gates, затем replay;
  pure missing semantic input сначала доказывается Taxonomy `/v1/requirements/discover` по exact evidence,
  после чего один typed requirement исполняется в том же run; `never` запрещает LLM/cases/drafts/releases,
  но сохраняет operational audit runs. Gateway-owned
  `runtime_run_id` связывает stage/traces/feedback/analysis всех агентов; read-only анализ имеет
  собственные audit runs/findings и не меняет Registry. В Taxonomy `target_mode=mp` итогом является
  durable downloadable XP (formula/graph/report в общей БД), а не только MP event; Gateway проксирует
  downloads, MP import не заявляется. Reverse Exchange владеют Taxonomy RequirementClient и
  Normalization/Parser RequirementControllers: durable revisions/checkpoints, waiting upstream и closing
  только после replay/read-back; Gateway лишь проксирует `/v1/requirements` и отражает run status.
  Корневой Compose не включает Web/Rust и не заявляет production HA/TLS.
- Rule Orchestration (`src/rule_orchestration`) — детерминированная библиотека Semantic
  RuleSpec, RuleBundle и target backends, вызываемая coordinated workflow. Это не четвёртый
  LLM-агент, runtime или общее ядро: reverse imports запрещены, MP/KUMA-семантика в
  `agent_core` не переносится. Первый срез — Native и MP SIEM 28.0; заготовки без потребителя
  запрещены.
- Code Evolution (`src/parser_agent/CODE_EVOLUTION.md`) — отдельный работающий
  read-only контур анализа сохранённых observation traces и open feedback после
  каждых 5 новых parser ID. Typed findings хранятся в СУБД; кода/Registry он не
  изменяет и не должен смешиваться с Parser Dream или normalization.
- Parser ingestion (`src/parser_agent/entrypoints/ingest.py` + `api.py` + `SETTINGS.md`) —
  persistent RAW outbox и HTTP API: target-scoped dedup/locks, attempts, retry/dead_letter,
  per-record traces. Это authoring/research input, не production data plane и не задача Dream.

## Ритуалы проверки

- Быстрое — `checks/check-fast.ps1` для agent/parser + Logicore export; web и Rust пока исключены
  по решению владельца 2026-12-21 и проверяются отдельно только при работе с ними.
  С БД — `checks/check-db.ps1` (по умолчанию standalone Postgres из `src/parser_agent`
  на 55433; shared 55432 — через явный database URL). Routine fast/db исключают явно
  маркированный `acceptance`; полный Cisco corpus запускается только
  `checks/check-acceptance.ps1` и не считается выполненным без этого запуска.
  Внутри пакета — его `just`-команды (`just test` / `just db` у
  parser, normalization и taxonomy; у taxonomy `just db` требует заданный database URL).
- **После правок цикла/промптов/ядра обязателен live-smoke** на живой LLM
  (скрипты `tmp/smoke_*`); правки ядра — смоки ВСЕХ затронутых потребителей.
  Smoke-скрипты должны усекать свою трассу перед прогоном (recorder append-only).
- Фидбеки модели после живых прогонов разбираются сразу (`feedback-list` /
  `list_feedback`): ящик живёт в пересоздаваемой `parser_test`, вечная память —
  только трассы.
- **Не параллелить БД-голодные прогоны**: смоки и одиночные тест-прогоны дропают
  `parser_test` — «гонки» чаще всего собственные, а не настоящие. Исключение —
  `pytest -m db -n N` (конфесты пакетов с xdist дают воркерам клоны `parser_test_gwN`),
  но смоку на `parser_test` с параллельным прогоном всё равно не смешивай.
- Модель детерминирована по температуре, но прогон не детерминирован: сверяй
  трассы, а не хэши выводов.

## Ритуалы коммита

- Стиль: нижний регистр, плотная однострочная тема + тело (что/зачем/прогнано);
  префикс области (`normalization:`, `agent_core:`, ...).
- Полный прогон затронутого пакета перед коммитом; в теле — что реально
  прогнано (тесты, контракты, smoke), а не что «должно бы».
- `tmp/` в gitignore: правки smoke-скриптов, которые должны жить, добавляются
  `git add -f` осознанно.
- Push медленного таргета — в фон; PowerShell показывает NativeCommandError на
  любой stderr uv/git — смотри факт, не код возврата.

## Что здесь нельзя брать на веру

Состояния «готово/закрыто» читаются только из доков пакета (`AGENTS.md`
«Известные долги», `DESIGN_*.md`) и из трасс. Если док и поведение расходятся —
это баг дока или продукта; почини то и другое в одном коммите.
