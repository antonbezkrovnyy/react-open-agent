# План вертикальных срезов (v3, после D5 и повторного ревью)

Статус: **временная подробная спецификация незавершённых срезов**. D13 разрешил весь план;
актуальный статус и следующий шаг — только `index.md`. Исторические ссылки `INVENTORY.md`
относятся к снимку в git history, а не к текущей архитектуре.

Основа: исторический `REFACTORING.md` в git history (особенно §3, §9–§15), `INVENTORY.md`, принятые решения в
`DECISIONS.md` (D0–D14). Каждый срез — вертикальный: код + тесты + docs в одном
коммите. Порядок отражает зависимости; срез не начинается, пока не приняты
затронутые им решения и не выполнены его предусловия.

## История ревизий

- v1 — первоначальный план.
- v2 — внесены замечания независимого ревью (baseline-срез, Logicore, D2, D5,
  приёмка 17 критериев и др.).
- v3 — внесено решение D5 (почти полный паритет): добавлен срез S8 (Taxonomy
  Dream/Outbox + Factory analysis), Factory CLI включён в S6, runtime ID
  унификация в S7; D5 снят из «решения-гейтов».

## Принятые решения, на которые опирается план

- **D0** Native — ядро; LLM только для unknown.
- **D1** нейминг Runtime/Authoring (rename); `map_normalized` канонический вход.
- **D2** MP reference — обе версии (8.0 и 28.0), явный выбор на каждый MP-запуск.
- **D3** coordinated заархивировать/удалить; х2 по агентам и СУБД.
- **D4** Logicore Export сохранить (independent MP-only exporter).
- **D5** почти полный паритет: добавить Taxonomy Dream/Outbox (#1), Factory
  analysis (#2), Factory CLI для обоих режимов (#3), унифицировать runtime ID (#5)
  и Normalization контуры (#6); исключение — Factory локальный reuse-поиск (#4).
- **D6** отдельная СУБД/registries/volumes на режим (Native ≠ MP).
- **D7** целевая retention policy (REFACTORING §11).
- **D9** удалить `rust_log_data_plane`; `docs/refactoring/AUTONOMOUS_RUST_DATA_PLANE_PLAN.md` — отдельный трек.
- **D10** единый ERROR_CATALOG/обработка ошибок + короткие доки.
- **D11b** pyright ужесточить (не mypy).
- **D12** целевая система тестов + явный infra/opt-in.
- **D14** Neuraldeep **Qwen ∞ XL** (138k/16k) + 3 потока; embeddings Qwen3-Embedding-4B.

## Оставшиеся решения-гейты (собрать до соответствующих срезов)

- **D3a** — судьба `rule_orchestration` (default: заархивировать вместе с
  coordinated; уточнить на S3).
- **D1a/D1b/D1c закрыты** — явный `map_raw`; mapping-only только явный standalone
  diagnostic; Native/MP startup readiness handshake. Подробности — `DECISIONS.md`.
- **D2-подвопросы** — reference-specific изоляция registries/тестов, устранение
  расхождения code-default 8.0 vs Compose-default 28.0, `latest-formulas` без
  reference в ключе. На S5.
- **D6-подвопросы** — расположение immutable Factory archive, согласование
  archive+SQL+ClickHouse без распределённой транзакции, SQLite/Parquet fallbacks.
  На S5.

## Предусловие P0 — проверенная архивация диагностики (gate)

**Статус: выполнено 2026-12-24.** Run `p0-20261223T225937Z`; manifest:
`C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\p0-20261223T225937Z\manifest.json`.
PostgreSQL dumps восстановлены в отдельных fresh containers с exact per-table
read-back; SQLite online backups открыты read-only и сверены. Подробности — PROGRESS.

**Начинается только после отдельного разрешения владельца** (это write-операции
над ресурсами, §8). Обязательно **до** любого destructive-среза (S5, S13) и
желательно до первого удаления пакетов.

- logical dump всех БД (root PostgreSQL, отдельные SQLite), restore-check на
  отдельном ресурсе, манифест источников + run ID, read-back. Volume-копии
  недостаточно (REFACTORING §3.4).
- inventory живых ресурсов: Compose projects, containers, volumes, images, DSN,
  размеры, владельцы diagnostics (сейчас `unknown`).
- размещение архива вне удаляемых ресурсов.

## Срезы

### S1. Безопасность тестов и сохранение диагностики (D7 + часть D12)

- **Спецификация:** тест/check-сценарии не сбрасывают общую БД и не удаляют
  volumes/images/reports с диагностикой; run-specific каталоги вместо перезаписи
  одного report; failed-окружение сохраняется. env-gated интеграционные тесты
  (ClickHouse `FACTORY_TEST_CLICKHOUSE_PORT`, eventlog/rust converter, official
  SDK) выносятся из тихого `skip` в явную категорию `infra`/`opt-in` с собственным
  запуском. Закрыть retention-конфликты: `prune_traces` не удаляет `running`/чужие
  активные traces (`INVENTORY.md:1010-1013`); Iceberg snapshot lifecycle/GC —
  задокументировать и не удалять без явной политики.
- **Пакеты/файлы:** `checks/*.ps1`, smoke-скрипты `tmp/smoke_*`,
  `src/runtime_gateway/scripts/smoke_*.py`, conftest fixtures трёх агентов,
  `src/runtime_gateway/src/runtime_gateway/storage/runs.py`, trace pruning
  `storage/*/traces.py`/`observation_traces.py`.
- **Consumers:** все проверки; устраняет конфликт старого правила «усекать smoke
  trace» с D7.
- **Миграции/удаления:** нет destructive; убрать `down -v --remove-orphans` из
  routine check-скриптов (заменить на явный cleanup по project/run ID).
- **Проверки:** ruff/import-linter; прогон `checks/check-fast.ps1`; smoke-скрипты
  с новым run-specific layout; явный запуск `infra`/`opt-in` категории.
- **Диагностика:** манифест run-specific отчётов; сохранённые failed окружения.
- **Коммит:** `test: safe diagnostics retention and explicit infra/opt-in category`.

### S2. Минимальный доверенный behavioral baseline (REFACTORING §12.3)

- **Спецификация:** до любых удалений/переименований собрать явный набор
  поведенческих проверок сохраняемых и целевых контрактов: Parser → Normalization →
  Taxonomy; выбор и несовместимость режимов; publish/replay/read-back; requirement
  exchange; сохранность traces/feedback/findings; полный Native event; MP XP
  artifact; отсутствие side effects при ошибках; restart persistence. Отделить
  characterization текущего поведения от целевых behavioral tests.
- **Пакеты:** тесты трёх агентов, `runtime_gateway`, `mp_siem_sdk` (fakes),
  `logicore_export` (контракт XP-артефакта).
- **Consumers:** baseline, на который опираются все последующие срезы.
- **Миграции/удаления:** нет.
- **Проверки:** новый baseline-набор зелёный на изолированных ресурсах (после S1).
- **Диагностика:** run-specific baseline-отчёт; отсутствующие capabilities
  фиксируются как gap, не имитируются mock.
- **Коммит:** `test: minimal trusted behavioral baseline before clean break`.

### S3. Удаление Coordinated + Rule Orchestration (D3 + D3a)

- **Спецификация:** заархивировать `coordinated_workflow` (как Web); удалить из
  Parser/Normalization/Taxonomy coordinated controller target, closed payloads
  (`coordinated_payload`/`coordinated_extraction`/`coordinated_event`), submit
  gates и `make_coordinated_*` seams. D3a: заархивировать `rule_orchestration`
  (её единственный реальный consumer — coordinated) и убрать её test-tooling
  зависимость из Gateway smoke.
- **Пакеты:** `coordinated_workflow`, `rule_orchestration`, `parser_agent`,
  `normalization_agent`, `taxonomy_agent`, `runtime_gateway` (smoke tooling),
  `agent_core` (coordinated imports, если есть), корневые AGENTS/README, root Compose.
- **Consumers:** три агента (controller seams), Gateway smoke, корневые доки.
- **Миграции/удаления:** удаление coordinated branch кода; режимы `native|mp`
  остаются; MP 28.0 остаётся как обычный `TAXONOMY_REFERENCE`.
- **Проверки:** ruff/import-linter всех затронутых пакетов; удаление coordinated
  тестов и `coordinated_workflow`/`rule_orchestration` tests; baseline S2 не
  регрессирует; fast + DB на изолированном `parser_test` (после P0).
- **Диагностика:** архив `archives/coordinated-*.tar.gz` +
  `archives/rule_orchestration-*.tar.gz` с манифестом.
- **Коммит:** `coordinated: remove coordinated workflow and controller seams`
  (или два коммита при разделении coordinated/rule_orchestration).

### S4. Удаление Rust crate (D9)

- **Спецификация:** заархивировать `src/rust_log_data_plane` (как Web).
  `docs/refactoring/AUTONOMOUS_RUST_DATA_PLANE_PLAN.md` остаётся как отдельный трек — не удалять,
  пометить как план (не реализация). Согласовать env-gated тесты конвертера
  (`EVENTLOG_SET_DIR`, `MPSIEM_RUST_ROOT`): они живут в сохраняемом
  `mpsiem_xp_converter`, выносятся в `infra`/`opt-in` (S1); уточнить, не ссылается
  ли `MPSIEM_RUST_ROOT` на удаляемый crate — при необходимости переопределить root.
- **Пакеты:** `rust_log_data_plane`; ссылки в корневом AGENTS/README, `checks/`,
  `.github/workflows`, `README.md` (карта пакетов).
- **Consumers:** нет runtime consumers; только docs/checks упоминания.
- **Миграции/удаления:** удаление crate и его CI/check упоминаний.
- **Проверки:** ruff/import-linter незатронутых пакетов; `check-fast.ps1` (Rust
  уже исключён); удаление `cargo test`/Rust jobs; baseline S2 не регрессирует.
- **Диагностика:** архив `archives/rust_log_data_plane-*.tar.gz` с манифестом.
- **Коммит:** `rust: archive and remove rust_log_data_plane (separate track kept)`.

### S5. Отдельная СУБД на режим + единая конфигурация с fail-fast + MP reference (D6 + D2)

**Статус: выполнено 2026-12-24.** Gateway alias isolation, explicit MP reference, mode-scoped
projects/volumes/physical DB, selected audit/Polaris DSN и обязательные standalone DSN реализованы.
Gateway/Normalization/Taxonomy переведены на guarded isolated PostgreSQL; финальные root DB counts —
78/161/159/37, root fast зелёный, leftover test DBs нет. Live limitations не входят в этот фактический
storage/config closure и отслеживаются отдельно.

- **Спецификация:** Native и MP — отдельные СУБД/registries/volumes на режим.
  Один согласованный набор env/defaults без противоречий code-vs-Compose.
  Несовместимые сочетания отклоняются до side effects (startup handshake, D1c);
  скрытый fallback Native↔MP запрещён. D2: явный reference (`mp_siem_8.0`/
  `mp_siem_28.0`) на каждый MP-запуск, reference-specific изоляция registries/тестов,
  устранение расхождения code-default 8.0 vs Compose-default 28.0. Исправить
  `RUNTIME_STATE_DATABASE_URL` расхождение. Отдельно убрать `populate_by_name`
  fallback, из-за которого Gateway может читать ambient `TAXONOMY_MODE` вместо
  независимого `RUNTIME_TAXONOMY_MODE` (подтверждено тестовым инцидентом S6).
- **Пакеты:** `runtime_gateway`, `taxonomy_agent`, `normalization_agent`,
  `parser_agent`, root `compose.yaml`/`.env.example`, `src/deploy`.
- **Consumers:** все режимы и standalone/Compose запуски.
- **Миграции/удаления:** пересоздание dev БД после P0; squash/удаление legacy
  defaults; удаление backfill миграций (Tier B — отдельно, S13).
- **Проверки:** матрица допустимых/недопустимых сочетаний и reference-выбора как
  behavioral tests; startup handshake; fast + DB на изолированных Native/MP ресурсах.
- **Диагностика:** P0-архив; run-specific ресурсы на режим.
- **Коммит:** `config: per-mode database/resources, fail-fast matrix and mp reference policy`.

### S6. Переименование runtime/authoring + Factory CLI (D1 + D5 #3)

- **Спецификация:** переименование сервисов по схеме Runtime/Authoring
  (`FactoryService` → `RuntimeNativeTaxonomy`/`AuthoringNativeTaxonomy`,
  `TaxonomyService` → `RuntimeMpTaxonomy`/`AuthoringMpTaxonomy`, аналогично
  Parser/Normalization). Канонический вход `map_normalized`; сырой MP convenience
  переименован в `map_raw` без alias (D1a). D1b/D1c закрыты: mapping-only только
  явный standalone diagnostic, полный MP требует `target_mode=mp`; Gateway readiness
  сверяет Parser/Normalization/Taxonomy modes до трафика.
  D5 #3: CLI умеет оба режима (MP и Native/Factory), не только MP.
- **Пакеты:** все три агента + `runtime_gateway` (HTTP paths `/v1/process` vs
  `/v1/research`), `mp_siem_sdk` consumer references, `logicore_export` (если
  обращается к `TaxonomyService.map`), docs.
- **Consumers:** runtime/authoring entrypoints, Gateway, Logicore.
- **Миграции/удаления:** только rename + CLI-режим; без поведенческих изменений.
- **Проверки:** ruff/import-linter; существующие behavioral tests после rename;
  baseline S2 не регрессирует; smoke runtime/authoring путей и Factory CLI.
- **Диагностика:** нет destructive.
- **Коммит:** `refactor: rename runtime/authoring services and dual-mode cli (D1/D5)`.

### S7. Перенос общей механики в agent_core + провайдер Qwen XL + runtime ID (D5b + D11 + D14 + D5 #5)

- **Спецификация:** единый механизм requirements (typed конверт + state machine +
  controller-интерфейс) в `agent_core`; агенты оставляют доменные payload
  (`ExtractionContract`, `SemanticCapability`, `TransformationContract`,
  `factory_record`). Шаг 1 D5b (`normalization_to_parser` убран) уже выполнен
  (`PROGRESS.md`) — здесь шаг 2. Консолидация LLM-контура (loop/budgets/checkpoint/
  compaction/model construction/prompts) в `agent_core`; в `agent/` агентов —
  только доменные tools/prompts/schemas. Сюда же — единый model-конфиг Neuraldeep
  **Qwen ∞ XL** (138k/16k, 60/6 RPS) во всех трёх агентах, возврат env-контроля
  temperature/max_retries/streaming, бюджеты под 138k/16k; embeddings
  Qwen3-Embedding-4B (2560-dim) + переиндексация. D5 #5: унифицировать external
  `runtime_run_id` (MP и Factory используют переданный ID одинаково). D5 #6:
  свести два Normalization requirement-контура и два Dream-триггера к одному.
  Решить судьбу `agent_core.exchange`/`dream_trigger` (один direct consumer каждый).
- **Границы со S10:** S7 владеет loop/budgets/checkpoint/compaction/model/prompts,
  requirements и runtime identity; S10 владеет ERROR_CATALOG и error handling
  (tool middleware, recovery, retry/abort, feedback signatures, trace filtering).
- **Пакеты:** `agent_core`, `parser_agent`, `normalization_agent`, `taxonomy_agent`.
- **Consumers:** три агента; после среза — общий механизм с реальным
  multi-agent использованием.
- **Миграции/удаления:** перенос, не удаление; домен остаётся без `agent_core`
  зависимости; переиндексация semantic-индексов (смена dimension).
- **Проверки:** ruff/import-linter; behavioral tests requirements/loop у всех
  трёх агентов; live smoke затронутых consumers (loop/prompt/core) + разбор
  feedback; dimension-guard тесты пересобрать.
- **Диагностика:** нет destructive; smoke trace усечение по новым правилам S1.
- **Коммит:** `agent_core: consolidate requirements and agent loop mechanics + qwen xl (D5b/D11/D14)`.

### S8. Паритет возможностей: Taxonomy Dream/Outbox + Factory analysis (D5 #1/#2)

**Статус: реализовано 2026-12-24.** Factory analysis — `de7a96e`; Dream/Outbox, migration 0011,
CLI workers и проверки описаны в `PROGRESS.md`/`src/taxonomy_agent/DREAM.md`. Factory stale rebase
намеренно остаётся failed без typed exact-evidence операции. Полный MP live acceptance отдельно
ограничен отсутствующим official SDK, а не выдаётся за успех.

- **Спецификация:** добавить Taxonomy Dream/Outbox (автономное обслуживание
  taxonomy через общий Dream-механизм из S7, не только persistence retry) и
  Factory analysis (typed findings по traces/feedback, `/v1/analysis*` вместо 409).
  Это новые capabilities, строящиеся поверх единых механик S7.
- **Пакеты:** `taxonomy_agent` (Dream/Outbox, Factory analysis), `agent_core`
  (общие Dream/analysis-механики, если дорабатываются).
- **Consumers:** taxonomy maintenance/observability; паритет §15.7.
- **Миграции/удаления:** новые таблицы/статусы — вместе с consumer (не «на
  всякий случай»).
- **Проверки:** behavioral tests Dream/analysis у taxonomy; live smoke (loop/
  prompt/core) + разбор feedback; baseline S2 не регрессирует.
- **Диагностика:** нет destructive.
- **Коммит:** `taxonomy: add dream/outbox and factory analysis (D5 parity)`.

### S9. Logicore как проверенный MP consumer (D4)

**Статус: реализовано 2026-12-24.** Readiness ready/unsupported/unavailable, parser+reference grouping
и consumer payload/hash/report подтверждены unit/PostgreSQL и isolated HTTP smoke. External Saturn
replay/Logicore import не заявляются.

- **Спецификация:** сохранить `logicore_export` как независимый optional MP-only
  exporter и проверить его как MP consumer: readiness явно показывает
  `unsupported` (не `ok:true`) в Factory/при нерабочем export (`INVENTORY.md:118-120`);
  версионирование `/v1/mp-artifacts/latest-formulas` с учётом reference в grouping
  key (D2/D4 связка); определить действительный acceptance smoke (conversion /
  HTTP download / Saturn replay / Logicore import — задекларировать, какие
  заявлены, какие нет); синхронизировать XP artifact contract с vendored converter.
- **Пакеты:** `logicore_export`, `taxonomy_agent` (`/v1/mp-artifacts`),
  `mpsiem_xp_converter` (vendored).
- **Consumers:** Taxonomy XP → Saturn YAML/report; MP-only.
- **Миграции/удаления:** нет; readiness и versioning-правки.
- **Проверки:** unit + HTTP download smoke; readiness `unsupported` в Factory;
  baseline S2 (XP artifact) не регрессирует.
- **Диагностика:** run-specific export-отчёты (не fixed перезаписываемые).
- **Коммит:** `logicore: verify export as mp consumer, fix readiness and versioning (D4)`.

### S10. Единый ERROR_CATALOG и короткие доки (D10)

**Статус: реализовано 2026-12-25.** Каталоги всех агентов покрыты behavioral emitters без self-referential
fixtures; dynamic literals, requirement/storage/loop guards и shared `completion_recovery`/`final_content`/`ErrorSpec`
закоммичены (`a166659`, `1e1abbd`, `3b43d17`, `8c5a5b7`, `2b7c052`, `075cd32`, `028358b`,
`5220dae`, `58d89d7`, `71ddcb5`). Root fast и owning fast/DB зелёные. MP preflight по-прежнему требует
официальный SDK; повторные Native live-запросы остановлены provider 429 и не считаются acceptance.

- **Спецификация:** консолидировать каталоги 259/280/208 в один общий контракт в
  `agent_core` (доменные коды — по агентам); общая обработка ошибок (typed
  recovery, tool middleware, retry/abort, feedback signatures, trace filtering) в
  `agent_core`; устранить self-referential fixture и declaration-vs-behavioral gap.
  Закрыть известные отсутствующие коды: 11 кодов Normalization
  (`duplicate_normalization_fields` и др., `INVENTORY.md:1217-1225`),
  `factory_case_verdict_mismatch`, `ambiguous_probe`/`empty_match`/
  `ingestion_lease_expired` (`INVENTORY.md:1170-1175`, `:1252-1253`). Короткие
  AGENTS/README, совпадающие с кодом; устаревшие claims/планы пометить/удалить.
  Cross-agent trace filtering (Normalization/Taxonomy не фильтруют по `trace_id`).
- **Границы со S7:** см. S7.
- **Пакеты:** `agent_core`, три агента, корневые/package доки.
- **Consumers:** все три агента, error-code checkers.
- **Миграции/удаления:** удаление дублей `ErrorSpec`, неиспользуемых кодов,
  устаревших доков.
- **Проверки:** error-code checkers (behavioral emitter coverage), ruff/import-linter,
  fast + DB.
- **Диагностика:** нет destructive.
- **Коммит:** `errors: unify error catalog and error handling in agent_core (D10)`.

### S11. Классификация тестов common/Native/MP/reference/cross-agent (D12)

**Статус: реализовано 2026-12-25.** Независимые `native`/`mp`/`reference_mp_siem_8_0`/`reference_mp_siem_28_0`/`cross_agent`
маркеры и отдельные процессы/env/resources введены. `check-fast.ps1`/`check-db.ps1` выполняют только common;
Native, MP, обе references и cross-agent изолированы собственными командами. Gateway целиком относится к
cross-agent и не даёт пустой common suite. Все suites зелёные; S12 следующий срез.

- **Спецификация:** независимые оси классификации; separate suites и команды;
  cross-agent suite фиксирует режим и reference; доказанно mode/reference-independent
  common — один запуск. Native и MP в разных процессах/env/ресурсах. Маркеры
  Native/MP/reference/cross-agent (сейчас отсутствуют). Выполняется после S3/S4,
  чтобы не классифицировать удалённые пакеты.
- **Пакеты:** тесты всех пакетов, `checks/*`, `justfile`-recipes, CI.
- **Consumers:** routine/fast/DB/acceptance gates.
- **Миграции/удаления:** перенос/переименование тестов; удаление legacy/дублей
  с причиной (не ради скорости).
- **Проверки:** сами переклассифицированные suites; root fast/DB/acceptance.
- **Диагностика:** нет destructive.
- **Коммит:** `test: classify suites by mode/reference and isolate env resources`.

### S12. pyright strict (D11b)

- **Спецификация:** pyright `strict` + включить tests; дочистка аннотаций по
  пакетам; включение в `just`/`check-fast`/CI. Механический срез, отвязан от D14
  (provider) и выполняется после S3/S4.
- **Пакеты:** все Python-пакеты с pyright.
- **Consumers:** gate.
- **Миграции/удаления:** нет.
- **Проверки:** pyright strict зелёный; ruff/import-linter.
- **Диагностика:** нет destructive.
- **Коммит:** `types: enable pyright strict incl tests (D11b)`.

### S13. Tier B — legacy-читатели и backfill (D7 + REFACTORING §3)

- **Спецификация:** после P0 удалить legacy readers/writers, compatibility
  facades/aliases, dual-read/dual-write, backfill-миграции, legacy JSONB/Factory
  Core v1 ветки. Полезное поведение — только в одном актуальном контракте.
- **Пакеты:** три агента (storage/domain/migrations), `agent_core` (если есть),
  Rule/SDK/converter остатки.
- **Consumers:** все; это миграция контракта, не удаление мёртвого кода.
- **Миграции/удаления:** squash миграций, drop legacy колонок после P0-архива.
- **Проверки:** behavioral tests новых контрактов; DB-прогоны на изолированных
  ресурсах после архива.
- **Диагностика:** P0-архив обязателен; read-back/restore-check.
- **Коммит:** по одному кандидату: `legacy: remove …`.

### S14. Финальная документация и приёмка (REFACTORING §15.1–15.17)

- **Спецификация:** синхронизировать корневые/package AGENTS/README/RUNTIME, карту
  потребителей, retention policy; обновить ссылки на `src/web` в корневом
  README/AGENTS (orphaned-задача `PROGRESS.md`). Проверить **все 17** критериев
  приёмки §15.1–§15.17, включая: §15.14 намеренно проваленный Docker/DB smoke на
  изолированном run с полным набором материалов; §15.15 representative corpus +
  before/after baseline (`not measured` там, где нет данных); §15.16 фактические
  результаты агентов (Native event, MP XP, traces, findings, места хранения).
#### Обязательные 17 критериев приёмки

1. Единый glossary и набор режимов выбран и задокументирован; противоречия в старых планах и AGENTS устранены.
2. Все сохранённые ADR-режимы запускаются в изолированных окружениях без скрытого переключения.
3. Политика MP 8.0/28.0 выбрана явно и последовательно реализована для MP-запусков; Native не зависит от выбора MP reference.
4. Судьба `coordinated` решена через ADR; не остаётся непонятного третьего режима по исторической причине.
5. Logicore Export корректно проверен как MP consumer либо явно удалён по отдельному решению владельца.
6. Один RAW можно явно прогнать через каждый режим из ADR и получить предусмотренный результат. Coordinated и Logicore
   runtime-режимами не считаются.
7. Общие возможности реализованы у всех относящихся к ним агентов либо каждое исключение содержит обоснование,
   consumers и риск и явно принято владельцем. Документированного исключения самого по себе недостаточно.
8. Для каждой производственной проверки известны защищаемый инвариант и owner.
9. Для каждого required-инварианта есть behavioral positive test. Negative test обязателен, когда нарушение наблюдаемо
   через контракт; иначе фиксируется обоснованная неприменимость. Незакрытый пробел блокирует приёмку без отдельного решения.
10. Для каждого нетривиального теста можно объяснить, что он доказывает и что не доказывает.
11. Common/Native/MP/cross-agent тесты классифицированы по независимым осям и имеют отдельные команды. Cross-agent suites
    указывают режим и reference; common запускается один раз только при доказанной независимости.
12. Не остаётся собственных compatibility aliases, readers/writers, facades, legacy defaults, dual paths,
    deprecated/upgrade paths и backfill. Нужное поведение существует только в одном актуальном контракте.
13. Ни один test/check-сценарий не удаляет общую диагностическую БД, volumes, images или ранее сохранённые ресурсы.
14. Намеренно проваленный Docker/DB smoke выполняется на новом изолированном run и оставляет полный набор материалов,
    не затирая результаты предыдущих запусков.
15. До изменений зафиксированы representative corpus, команды, окружение, настройки модели, метрики и источник baseline —
    архивные traces либо отдельный безопасный прогон. Before/after-сравнение качества, времени, стоимости и tool errors
    выполняется только на сопоставимых сценариях; отсутствующие данные обозначаются `not measured`, а не нулём или улучшением.
16. Для сохранённых режимов и применимых capabilities показаны фактические результаты работы агентов: Native event, MP XP,
    traces, findings и места хранения артефактов. `Not applicable` допускается только по принятому ADR.
17. Итоговый отчёт содержит только реально выполненные проверки, найденные feedback и оставшиеся ограничения.

- **Пакеты:** docs, корневой AGENTS/README/RUNTIME, `docs/refactoring/index.md`.
- **Consumers:** все.
- **Миграции/удаления:** финализация doc-структуры; удаление устаревших доков.
- **Проверки:** приёмка §15.1–15.17; финальный прогон затронутых пакетов.
- **Диагностика:** итоговый отчёт только с реально выполненными проверками.
- **Коммит:** `docs: align documentation with refactored architecture`.

## Зависимости

```
P0 (архивация) ──────────────┬─> S5 ─> S13
S1 (безопасность) ─┬─> S2 ─> S3 ─> S6 ─> S7 ─> S8 ─> S10 ─> S14
                  ├─> S4 ──────────────────────────┘
                  ├─> S5
                  ├─> S11 (после S3/S4)
                  └─> S12 (после S3/S4)
S9 (Logicore) ── после S5/S6 ──> S14
```

S2 (baseline) обязателен до S3/S5/S6 (удаления/переименования). S3 (coordinated)
до S6 (rename), чтобы не переименовывать удаляемый код. S7 включает провайдер
Qwen XL (D14) — выполняется вместе с D11 (agent_core), как требует D14; pyright
(D11b) — отдельный механический срез S12. S8 (паритет Dream/analysis) после S7
(общие механики). S9 (Logicore) после S5/S6 (reference policy и rename).

## Правила исполнения (из корня и REFACTORING §13)

- Один срез за раз; коммит lowercase+префикс, тело — что реально прогнано.
- Изменение `agent_core`/exchange/общего контракта → проверка всех затронутых
  агентов и runtime.
- Не запускать destructive DB/Docker без разрешения владельца и выполненного P0
  (P0 сам начинается только после разрешения владельца).
- После loop/prompt/core — live smoke всех затронутых consumers + разбор feedback.
