# Реестр решений владельца

## Простыми словами

Есть система, которая сама разбирает логи. Работает так: парсер разбирает строку,
нормализатор приводит её к нормальным полям, таксономия собирает готовое событие.
Режимов два — наш собственный (Native) и MP SIEM (по запросу).

Сейчас мы **наводим порядок в коде**: убираем старый хлам и всё, что делали
«на всякий случай», без оглядки на обратную совместимость (прод нет).

**Что уже сделали:**
- убрали веб-морду — она не нужна, лежит в архиве;
- убрали пару старых механизмов совместимости;
- доставку требований между агентами перевели на нормальный путь, а не через «почту» (Exchange).

**Что решили (2026-12-23):**
- главный режим — наш (Native), MP — только по запросу;
- LLM включается только для неизвестного формата, известное — без LLM;
- переезжаем с GPT Lab на Neuraldeep Qwen XL (138k/16k, +3 потока = 6/60), embeddings Qwen3-Embedding-4B;
- у каждого агента явно разделим «просто выполнить» (runtime) и «исследовать новое» (authoring);
- общие штуки вынесем в agent_core, но домен останется сам по себе;
- MP reference — обе версии (8.0 и 28.0), с явным выбором на каждый MP-запуск;
- coordinated — заархивировать/удалить (вместо него х2 по агентам и СУБД);
- Logicore Export — сохранить (вторая по важности фича после Native);
- СУБД/registries/volumes — отдельные на режим (Native ≠ MP);
- retention — целевая политика сохранения (REFACTORING §11);
- Rust — удалить из дерева; план `docs/refactoring/AUTONOMOUS_RUST_DATA_PLANE_PLAN.md` — отдельный трек;
- единый общий ERROR_CATALOG/обработка ошибок + короткие доки;
- pyright (ужесточить), не mypy;
- целевая система тестов + явный infra/opt-in для env-gated тестов;
- provider policy: сначала `noreason`, при model-side authoring failure — reasoning только у нужного агента;
- P1: closed model-facing tool arguments обязаны иметь видимую LLM typed JSON Schema во всех агентах;
- Native Factory: все normalized values — event data; отдельной metadata-секции сейчас нет и её не выдумывают.

**Что решили (2026-12-27):**
- Native/MP — физические границы пакетов: MP-код живёт в `services/mp/`, `agent/mp_tools.py`,
  `domain/mp/` каждого агента; domain/engine/storage mode-neutral;
- Native-процесс не загружает MP SDK: композиционные корни выбирают runtime лениво
  (`runtime_class_for_mode` в фасаде `services.runtime`), режимное исполнение инжектится явно
  (`formula_executor`, режимный case-сервис), а не ветвится внутри общего кода;
- режимные runtime — сиблинги над нейтральной базой (`NormalizationRuntimeBase`), а не
  наследники «нативного» класса; MP-публикация/ingestion taxonomy живут в `services.mp`;
- границу проверяет `checks/check-mode-boundaries.py` в fast-гейте (MP-импорт вне mp-модуля
  или явного transitional-allowlist роняет гейт);
- переработка MP-режима продолжается на этой основе; состояние Cisco MP сознательно не
  восстанавливалось.

**Актуальная незавершённая работа:** D10 (единый ERROR_CATALOG/error handling),
D11b (pyright strict + tests), D12 (классификация тестов), S13 legacy cleanup и S14 final acceptance.
D13 уже разрешил реализацию; актуальные статусы — `index.md`, а не этот исторический список.

## D0. Основная продуктовая цель системы

Статус: **принято 2026-12-23 — Native является ядром системы**.

Предлагаемая формулировка:

> Автономная система обработки логов, которая принимает RAW по API, сама
> исследует новые форматы, развивает parser/normalization/taxonomy registries,
> повторно обрабатывает известные сообщения детерминированно без LLM и
> возвращает полное событие Native/Factory. MP SIEM XP и Logicore YAML —
> отдельные optional-контуры вывода, а не ядро системы.

Подтверждено:

- это описание продукта соответствует цели владельца;
- **LLM и агенты используются только для ранее неизвестных форматов; известные
  форматы обрабатываются детерминированно без LLM;**
- основным результатом является полное Native/Factory событие;
- MP XP и Logicore YAML относятся к optional downstream-контурам;
- Native/Factory glossary и конкретный состав автономных capabilities уточняются
  в D1 и D5, а не переоткрывают решение о Native-first направлении.

Решение владельца: `accepted — Native — ядро`.

## D1. Native/Factory glossary и целевой набор режимов

Статус: **принято 2026-12-23 — схема нейминга Runtime/Authoring**.

Решение владельца: принять предложенную схему нейминга — явное разделение
Runtime (без LLM) / Authoring (LLM, только unknown) для всех слоёв
(`RuntimeNativeTaxonomy` ← `FactoryService`, `AuthoringNativeTaxonomy` ←
`factory_loop`, `RuntimeMpTaxonomy` ← `TaxonomyService`, `AuthoringMpTaxonomy` ←
`suggest`/`research`, и аналогично Parser/Normalization). Канонический
runtime-вход — `map_normalized`; сырой `map(...)` убрать либо переименовать в
`map_raw` (точный выбор — в срезе реализации).

Осталось уточнить на срезе реализации (не блокирует нейминг):
- `map_raw` переименовать vs удалить;
- остаётся ли MP mapping-only (`TAXONOMY_TARGET_MODE=native`, event без XP)
  отдельным поддерживаемым вариантом;
- допустимые сквозные сочетания Parser/Normalization/Taxonomy/Runtime и
  startup handshake вместо поздней ошибки `/v1/map`.

Все три пункта закрыты в реализации: D1a выше, D1b/D1c ниже.

Уточнение владельца: **пользовательских режимов два — Native и MP**, никакой
отдельной «Factory» нет. «Factory» — текущее внутреннее имя Native-таксономии,
которое только путает. Требуемый glossary и нейминг:

- `TaxonomyService` → это MP-маппинг (`MpMappingService`/`MpTaxonomy`), не «вся
  таксономия»;
- `FactoryService` → это Native (`NativeTaxonomyService`), а не отдельная
  «фабрика»;
- `map(parser_id, raw, context)` → сырой convenience-вход, молча нормализующий;
  канонический runtime-вход — `map_normalized`. Сырой `map` убрать либо явно
  назвать `map_raw`;
- runtime-путь (`map`/`map_normalized`/`/v1/process`) исполняет известные правила
  без LLM; authoring (`/v1/research`/`suggest`/Dream) — только для неизвестных.

Целевая схема нейминга (явное разделение runtime/authoring, общая для всех агентов):

| Слой | Runtime (без LLM) | Authoring (LLM, только unknown) |
|---|---|---|
| Native | `RuntimeNativeTaxonomy` (сейчас `FactoryService`) | `AuthoringNativeTaxonomy` (сейчас `factory_loop` research) |
| MP | `RuntimeMpTaxonomy` (сейчас `TaxonomyService`) | `AuthoringMpTaxonomy` (сейчас `suggest`/`research`) |
| Parser | `RuntimeParser` (`/v1/parse`) | `AuthoringParser` (`/v1/research`) |
| Normalization | `RuntimeNormalization` (`/v1/normalize`) | `AuthoringNormalization` (`/v1/research`) |

Канонический метод runtime-таксономии — `map_normalized`; сырой `map(...)` убрать
либо переименовать в `map_raw`.

### D1a. Сырой convenience-вход MP Taxonomy

Статус: **принято в реализации 2026-12-23 — явный `map_raw`, без alias**.

- `RuntimeMpTaxonomy.map(parser_id, raw, context)` переименован в `map_raw`;
  compatibility-имя `map` удалено из кода и тестов.
- `map_normalized(NormalizationResult, parser_release=..., normalization_release=...)`
  остаётся каноническим runtime-входом и единственным HTTP mapping-контрактом.
- `RuntimeNativeTaxonomy.map(FactoryInput)` не является RAW convenience-входом и
  сохраняет имя typed execution; его NormalizationResult-вход — `map_normalized`.

### D1b. MP mapping-only

Статус: **принято в реализации 2026-12-24 — только явный standalone diagnostic**.

- Пользовательских runtime-режимов остаётся два: Native и полный MP с XP.
- Standalone MP Taxonomy может явно выбрать `target_mode=native` для mapping-only
  исследования/диагностики. Это не полный Gateway MP runtime и не третий пользовательский режим.
- Для `TAXONOMY_MODE=mp` отсутствующий/пустой `TAXONOMY_TARGET_MODE` отклоняется
  `config_mode_mismatch:mode=mp:target_mode=required`; неявного mapping-only default нет.
- Factory при отсутствующем target по-прежнему выбирает единственный допустимый Native;
  Factory + MP target отклоняется до runtime side effects.
- Gateway MP readiness требует Taxonomy `target_mode=mp`; mapping-only там не принимается.

### D1c. Startup/readiness handshake и допустимая матрица

Статус: **принято в реализации 2026-12-24 — readiness gate перед трафиком**.

- Parser и Normalization `/health/ready` сообщают `target_mode`; Taxonomy сообщает
  `mode` и `target_mode`.
- Gateway `/health/ready` сверяет все три upstream с выбранным контуром. Существующий
  Compose service-ready порядок используется как startup gate; несовместимость даёт
  HTTP 503 `config_mode_mismatch` без registry/case/research side effects.
- Native pipeline: Parser `native`, Normalization `native`, Taxonomy `factory` + `native`,
  Gateway `factory`.
- Полный MP pipeline: Parser `mp`, Normalization `mp`, Taxonomy `mp` + `mp`, Gateway `mp`.
- MP `factory` комбинации и Gateway MP + mapping-only Taxonomy запрещены; скрытого
  fallback Native↔MP нет.

Инвентаризация показала, что `native` у controllers обозначает tooling без MP SDK,
`factory` — отдельный semantic registry/event contract, а `coordinated` —
internal controller seam. Эти вопросы закрыты в D1a–D1c; только устранение
расхождения code/Compose defaults остаётся отдельной темой S5:

- целевой glossary и недопустимость использования одного `target_mode` для всех
  этих понятий;
- остаётся ли MP mapping-only (`TAXONOMY_TARGET_MODE=native`, event без XP)
  отдельным поддерживаемым вариантом;
- допускаются ли Parser/Normalization=`mp` вместе с Factory либо для Factory
  они всегда `native`;
- какие сквозные сочетания Parser/Normalization/Taxonomy/Runtime разрешены и как
  проверяется startup handshake вместо поздней ошибки `/v1/map`;
- должны ли Factory metadata требоваться для `target=normalized`, где Taxonomy
  не вызывается;
- как устранить различия code defaults и Compose defaults без legacy defaults.

## D2. Политика MP reference 8.0/28.0

Статус: **принято 2026-12-23 — обе версии (8.0 и 28.0)**.

Решение владельца: поддерживать обе версии `mp_siem_8.0` и `mp_siem_28.0`.

Следствия (по REFACTORING 9.2):
- выбор версии обязателен и явен **для каждого MP-запуска**; Native не требует
  MP reference;
- silent fallback между версиями запрещён;
- reference-specific tests и registries изолированы;
- доказанно reference-independent MP contract tests выполняются один раз;
  всё зависящее от reference относится к MP 8.0 или MP 28.0.

Факты для решения:

- library/CLI/code defaults — 8.0, root Compose и Coordinated — 28.0;
- reference меняет не только dataset, но и counts, prompt rules и fallback
  capacity `datafield1..10` → `datafield1..20`;
- official docs mounts указывают на 28.0;
- active-reference scope guard существует, но `latest-formulas` группирует XP
  только per `parser_id`, без reference в ключе;
- mixed legacy/manually created artifact sets и coordinated+8.0 не проверены.

## D3. Судьба Coordinated

Статус: **принято 2026-12-23 — заархивировать/удалить**.

Решение владельца: смысл Coordinated как «универсальной прослойки» Native+MP
не подтверждён — архивировать и удалить. Вместо одного combined investigation
владелец выбирает **х2 по агентам и СУБД**: MP и Native работают одновременно
отдельными контурами (см. D6). Соответственно удаляются `coordinated_workflow`,
связанные `rule_orchestration` lowering/RuleSpec и третий `target_mode`/special
контракты из агентов.

Зачем он существует: один semantic investigation формирует общий RuleSpec, из
которого строятся Native и MP 28.0 outputs без повторного исследования. Цена:
специальный controller target, closed payloads и submit gates во всех агентах,
Rule Orchestration и узкий RuBackup lowering.

При выборе учесть:

- поддержан только RuBackup onboarding/reuse, не generic clean-slate;
- нет cross-registry transaction/rollback;
- hard success не требует official MP compile/replay;
- supplied formula не проходит final official-supply path;
- Factory integration отсутствует;
- полезность единого investigation нужно сравнить с ценой отдельного режима и
  специальных контрактов во всех агентах.

## D4. Сохранение Logicore Export

Статус: **принято 2026-12-23 — сохранить как независимый optional MP-only exporter**.

Решение владельца: Logicore Export **точно нужен** — вторая по важности фича
после Native режима. Сохраняется как независимый read-only HTTP-сервис последних
MP XP normalization rules в Saturn YAML + development report; источник — только
MP-mode Taxonomy `/v1/mp-artifacts/latest-formulas`.

При сохранении отдельно решить:

- должен ли сервис запускаться только при MP, либо readiness должен явно
  показывать `unsupported` в Factory вместо `ok:true` при нерабочем export;
- как версионируется `/v1/mp-artifacts/latest-formulas` при выборе MP reference
  и отсутствии reference в grouping key;
- как синхронно меняются XP artifact contract, vendored converter, YAML/report и
  smoke без compatibility adapter;
- какой smoke является действительным acceptance: conversion, HTTP download,
  Saturn replay или Logicore import (последние два сейчас не заявлены).

## D5. Допустимые capability-исключения

Статус: **принято 2026-12-23 — почти полный паритет; одно исключение**.

Решение владельца (по пунктам):

1. **Taxonomy Dream/Outbox** — `закрыть как gap`: добавить Dream/Outbox для
   паритета с Parser/Normalization (обслуживание не только через persistence retry).
2. **Factory analysis (409)** — `закрыть как gap`: добавить Factory analysis
   (typed findings по traces/feedback).
3. **Factory CLI** — `закрыть как gap`: CLI должен уметь оба режима (MP и
   Native/Factory), не только MP.
4. **MP global semantic index vs Factory bounded local reuse** — `исключение`
   (принято по рекомендации исполнителя): Factory оставляет локальный
   reuse-поиск. Обоснование: Factory ищет похожие модули в контексте кандидата;
   глобальный index не требуется для корректности. Риск: менее полный reuse при
   большом каталоге — компенсируется bounded-контекстом; пересматривается при
   потребности. Consumers: Factory workbench.
5. **MP vs Factory external runtime ID** — `закрыто 2026-12-24`: оба создают
   внутренний `run_id` отдельно от external `runtime_run_id`; MP уже имел такую
   семантику, Factory исправлен. Внешний ID продолжает идти в traces/requirements.
6. **Normalization: два Dream-триггера и два requirement-контура** — `закрыто
   2026-12-24`: legacy extraction domain/service/repository/gates и CLI actions
   удалены; Parser-owned requirements используются напрямую. Runtime trigger удалён,
   единственный scheduler — `dream_runner`. Physical legacy table удаляется в S13
   после P0, не в этом code-only срезе.
7. **Rust Dream/HTTP/LLM** — снят (Rust удалён, D9).

Следствия для плана срезов: #1/#2 (новые capabilities) — отдельные срезы/пункты
паритета; #3 — в S6 (rename/CLI); #5/#6 — в S7/S12. Подробности — `PLAN-slices.md`.

Отдельный архитектурный вопрос (см. ниже D5b): единый механизм требований между
агентами должен жить в `agent_core`, а не дублироваться по агентам.

## D5b. Единый механизм требований в agent_core

Статус: `implemented 2026-12-24 — typed Protocol + общие CAS/transition/payload/
history/checkpoint gates; три agents мигрированы, legacy contour удалён`.
Доменные upstream/research/replay стратегии остаются у owning agents по D5b.

Механика requirements продублирована в parser/normalization/taxonomy
(immutable payload, CAS revision, append-only history, dedup/identity,
read-back/replay, status transitions). Общее ядро должно содержать typed конверт
+ state machine + controller-интерфейс; агенты оставляют только доменные payload
(`ExtractionContract`, `SemanticCapability`, `TransformationContract`,
`factory_record`). `agent_core.exchange` остаётся механикой сообщений, а не
durable contract.

Порядок: (1) убрать `normalization_to_parser` и перевести доставку на typed
storage; (2) отдельным срезом вынести единый механизм в `agent_core` и мигрировать
всех агентов. Не смешивать два шага.

## D6. Архитектура хранения и топология ресурсов

Статус: **принято 2026-12-23 — отдельная СУБД/registries/volumes на режим**.

Решение владельца: Native и MP — **отдельные СУБД/registries/volumes** на каждый
режим («х2 по агентам и СУБД»), чтобы MP и Native работали одновременно.
Смешивание MP/Native scopes запрещено; независимые тесты на изолированных
ресурсах. Детали отдельных хранилищ (immutable Factory archive, ClickHouse,
SeaweedFS/Parquet/Iceberg/Polaris) уточняются на срезе реализации, но принцип
разделения на режим — фиксированный.

- PostgreSQL registries и диагностика;
- RAW archive и Factory Core;
- ClickHouse read models;
- SeaweedFS, Parquet, Iceberg и Polaris;
- MP XP artifacts;
- Compose projects, volumes и уникальные run resources;
- локальные test fallbacks и правила параллельности.

Для каждого хранилища требуется решить owner, read/write path, identity,
read-back/replay, consumers и retention.

Конкретные открытые вопросы:

- ~~общий root PostgreSQL между режимами~~: с S5 default projects/DSN разделены на
  `log-runtime-factory`/`log_runtime_factory` и `log-runtime-mp`/`log_runtime_mp`; произвольный
  `RUNTIME_DATABASE_URL` обязан ссылаться на выбранный режим, старые ресурсы не удаляются;
- где должен находиться immutable Factory archive: сейчас `factory-archive`
  volume, а SeaweedFS используется только для materialized modules;
- как согласуются archive + SQL + ClickHouse без распределённой транзакции;
- ~~несоответствие `RUNTIME_STATE_DATABASE_URL`~~: Compose audit по умолчанию получает тот же
  selected-mode DSN, что и pipeline; standalone override остаётся явным;
- ~~local SQLite fallback~~: S5 завершил PostgreSQL-only runtime/tests с guarded unique disposable DB;
  implicit и explicit SQLite execution paths удалены из трёх stores. Parquet остаётся isolated-test
  projection fallback и не подменяет root Iceberg.

## D7. Retention и cleanup policy

Статус: **принято 2026-12-23 — целевая политика сохранения по REFACTORING §11**.

Решение владельца: принять целевую state-retention policy:
- уникальные ресурсы на запуск и режим; отдельные Compose projects/БД/volumes;
- сохраняются **failed и успешные** logs/reports/traces/feedback, Compose config,
  image IDs/digests, DB dump и статус контейнеров;
- run-specific каталоги вместо перезаписи одного report; failed-окружение
  сохраняется для разбора;
- автоматические check-сценарии не удаляют ранее существовавшие диагностические
  ресурсы и не сбрасывают общую БД ради fixture;
- ручной cleanup — только по явно перечисленным project/run ID, не трогает
  архивные/чужие ресурсы; срок хранения самих архивов — отдельное решение.

Обязательно разрешить текущие конфликты:

- старое правило усекать smoke trace против нового run-specific retention;
- безусловные `down -v` против сохранения диагностики;
- fixed Compose projects/reports и возможные stale `ok:true`;
- trace pruning удаляет `running` и потенциально чужие активные traces;
- test feedback/traces уничтожаются без pre-cleanup export;
- `docker image rm`/prune не найдено, но image IDs/digests не сохраняются;
- нет единого archive lifecycle для Iceberg snapshots и materialized files.

## D8. Судьба дополнительных пакетов

Статус: **частично принято 2026-12-23 — Web archived/removed**. Rust вынесен в
отдельное решение D9 и здесь повторно не рассматривается.

Решение владельца: Web вне scope — заархивирован в
`archives/web-2026-12-23.tar.gz` и удалён из дерева; история Git сохраняет код.
Остальные спорные пакеты получают явный статус
`active / optional / frozen / legacy / candidate for removal`.

Для Web дополнительно учесть:

- прямые imports Parser/Normalization services/storage и mutating endpoints;
- отсутствие Taxonomy и root Compose/fast CI;
- отсутствие package AGENTS/README;
- loopback/local-only ограничения и фактических consumers владельца.

## D9. Rust-контур и план развития data plane

Статус: **принято 2026-12-23 — удалить `rust_log_data_plane`; Rust — отдельный трек**.

Решение владельца: удалить `src/rust_log_data_plane` из дерева (заархивировать,
как Web). При этом Rust имеет **отдельный трек** — `docs/refactoring/AUTONOMOUS_RUST_DATA_PLANE_PLAN.md`,
который остаётся самостоятельным планом развития data plane и **не входит** в
объём текущего рефакторинга. План и текущая реализация должны оставаться
различимыми: удаление crate не отменяет и не выдаёт за реализованный сам план.

- роль `rust_log_data_plane` в детерминированном исполнении известных форматов;
- какие части `docs/refactoring/AUTONOMOUS_RUST_DATA_PLANE_PLAN.md` подтверждаются для развития;
- связь Rust с approved Family Bundles и contracts трёх агентов;
- место Rust в системе хранения, replay/evidence и autonomous runtime;
- тесты и gates Rust, если он включается в ближайший срез;
- неизменный инвариант: LLM/агенты привлекаются только к неизвестным форматам,
  известные форматы исполняются без LLM.

План и текущая реализация должны оставаться различимыми в решении.

Факты:

- crate уже исполняет historical FamilyBundle без LLM, но современный exporter
  от актуальных Registry releases отсутствует;
- Root Compose/Gateway его не используют;
- historical `cargo test` результат не воспроизведён;
- планируемый performance-driven CapabilityCase для уже известной семьи
  потенциально нарушает D0. Нужно либо явно запретить такой coding trigger,
  либо отдельно изменить D0 — последнее не предполагается без указания владельца.

## D10. Документация, обработка ошибок и модели данных

Статус: **принято 2026-12-23 — единый общий контракт + короткие доки**.

Решение владельца: единый общий ERROR_CATALOG и общая обработка ошибок
(recovery/middleware/retry/traces/feedback) в `agent_core`; агенты оставляют
только доменные коды/модели. Документация — короткая (AGENTS/README), совпадающая
с кодом; устаревшие планы/claims убрать или явно пометить. Раздельные catalogs
(259/280/208) консолидируются в один общий контракт (доменные коды — по агентам).

- роль и требуемый объём AGENTS/README/ERROR_HANDLING/DESIGN/AUDIT/планов;
- как устранить устаревшие и противоречивые claims;
- какие части `parser_agent/ERROR_HANDLING.md` являются общим контрактом всех
  агентов, какие parser-specific и что должно находиться в `agent_core`;
- как синхронизировать ERROR_CATALOG, recovery, middleware, traces, feedback,
  retry/abort и side-effect rules без дублирования;
- какие модели и внутренние проверки сохранить, объединить, переписать или
  удалить;
- как сделать связь «инвариант → проверка → ошибка → тест» понятной без нового
  тяжёлого реестра.

Конкретные расхождения, требующие решения:

- три каталога 259/280/208 и только 47 общих кодов: определить единый общий
  контракт или явно разные catalogs с доказанным mirror;
- `ToolResult` open envelope во всех агентах против потребности в typed results;
- разные middleware/recovery, budget boundaries, feedback signatures и trace
  filtering;
- `agent_core.exchange` и `dream_trigger` имеют только по одному direct consumer;
- parser dynamic flags, Normalization 11 missing codes, Taxonomy
  `factory_case_verdict_mismatch` и core `exchange_resolution_required`;
- Normalization self-referential coverage и неполные scanner shapes;
- Factory checkpoint/tool names/status, immutable `factory_record` и различия
  response/case models;
- `mutates` расходится с фактическими side effects;
- Parser stale retry, Taxonomy cached release freshness и running trace pruning.

## D11. Подходы к разработке

Статус: `pending`. После инвентаризации решить, какие практики сохранить,
изменить или запретить:

- границы слоёв и пакетов;
- общие механизмы в `agent_core` и фактические consumers;
- code-derived verdicts и error catalogs;
- системные prompts/tools и запрет per-RAW подгонок;
- publish/replay/read-back gates;
- traces/feedback/Dream/requirements;
- live smoke после изменений prompt/loop/core;
- планирование, независимое ревью, вертикальные срезы и коммиты.

Предложение по структуре `services/` (одинаково для parser/normalization/taxonomy):

```text
services/
  runtime/       # parse/normalize/map, replay/read-back, publication (без LLM)
  authoring/     # research/suggest: контроллер, запускающий agent/-цикл (LLM)
  maintenance/   # Dream review/apply (автономное обслуживание)
```

Publication и requirements — контроллер/межагентская собственность → в `runtime/`
(или отдельный `controller/`), не в authoring. semantic/embedding/websearch —
инфраструктура, отдельно от обоих. Разделять по ответственности, а не наивно
только «runtime vs authoring».

Отдельно устранить неоднородность текущих правил:

- root fast, `just test`, `just all`, pre-push и CI не эквивалентны;
- Parser/Normalization `just test` не вызывают Pyright, root fast вызывает;
- Parser `just all` не включает acceptance;
- pre-push может запустить полный DB+acceptance и Ruff format;
- live smoke — ручные destructive scripts вне pytest/CI;
- `agent_core` consumer docs неполны, а Gateway не имеет полного source import
  contract;
- root DB steps продолжаются после failed commands.

Отдельно определить **agent parity**: Parser является эталонным baseline по
оценке владельца. Для каждого механизма LLM-агента решить, обязан ли он быть
унифицирован с Normalization/Taxonomy/Factory, должен ли остаться общим
механизмом с разными adapters или является обоснованным доменным отличием.
Нельзя копировать Parser без учёта этих различий и нельзя сохранять расхождение
только потому, что оно уже существует.

### agent/-контур и agent_core

`agent/` у агентов (loop, tools, middleware, checkpoint, modes, model, prompts)
практически дублируется — навести порядок. Связь с `agent_core`:

- общая механика LLM-контура (loop state/budgets/retry, checkpoint, compaction,
  middleware, metrics, model construction, prompts/hash) → консолидируется в
  `agent_core`; в `agent/` агента остаются только доменные tools/prompts/schemas;
- `agent_core.exchange` и `dream_trigger` сейчас имеют по одному direct consumer —
  либо довести до общего механизма с реальным многократным использованием, либо
  вернуть в owning-агента (правило «обкатано несколькими агентами»);
- **домен остаётся независимым** (только pydantic/stdlib + primitives): смена
  парадигмы касается agent/services-слоёв (они могут/должны зависеть от
  `agent_core`), а не domain. Домен не начинает зависеть от `agent_core`.

## D11b. Типовая проверка: pyright / mypy

Статус: **принято 2026-12-23 — оставить pyright и ужесточить**.

Решение владельца: не переходить на mypy. Оставить pyright и ужесточить
(`strict` + включить tests). Отдельный срез, не часть удаления legacy.

Сейчас в gate подключён pyright (`basic`, tests excluded). Владелец предлагает
подключить Mypy в ходе рефакторинга. Решить:

- оставить pyright и ужесточить (`strict` + включить tests);
- перейти на mypy одним срезом (выпилить pyright из пакетов и gate);
- держать оба (не рекомендуется — дублирование и противоречивые verdicts).

Если mypy: определить целевую строгость (`strict_optional`, `check_untyped_defs`,
`disallow_untyped_defs`), overrides по слоям, включение в `just`/`check-fast`/CI и
последовательную дочистку аннотаций по пакетам. Это отдельный срез, не часть
удаления legacy.

## D12. Подходы к тестированию

Статус: **принято 2026-12-23 — целевая система тестов + явный infra/opt-in**.

Решение владельца: принять целевую систему тестов по REFACTORING §12 — классификация
common/Native/MP/reference/cross-agent по независимым осям; env-gated интеграционные
тесты (ClickHouse `FACTORY_TEST_CLICKHOUSE_PORT`, eventlog/rust converter, official
SDK) — **отдельная явная категория `infra`/`opt-in`** с собственным запуском, без
тихого `skip` внутри routine gate. `skip` должен быть видимым, а не скрывать
непроверенный real path.

- классификацию common/Native/MP/reference/cross-agent;
- роль characterization/golden и behavioral tests;
- доверенный baseline до clean break;
- fast/DB/Docker/live/acceptance gates;
- требования к названиям, fixtures, mocks и доказываемым claims;
- исследовательский прогон до закрепления новых обобщений;
- обязательный прогресс и before/after-измерения.

Конкретные проблемы, для которых нужна целевая политика:

- Native/MP/Factory markers отсутствуют, Parser conftest глобально ставит native;
- root acceptance запускает только Parser, а routine исключает все 39 acceptance
  functions, а не только самый долгий replay;
- SQLite real-I/O suites входят в `not db`; `test_transformations.py` зависит от
  ambient DB;
- Taxonomy PostgreSQL guard не проверяет имя БД;
- Normalization error coverage частично self-referential, у остальных agents
  scanner shapes неполны;
- fakes не доказывают live model/official SDK/semantic-provider quality;
- fixed Compose projects/reports, stale mutable images и `down -v` мешают
  воспроизводимости и диагностике;
- durations и progress не измеряются единообразно, Web/Rust/DB/Docker/live/SDK
  не имеют отдельных CI jobs;
- **разобраться с классификацией env-gated/skipped интеграционных тестов**:
  ClickHouse (`FACTORY_TEST_CLICKHOUSE_PORT`), eventlog/rust converter
  (`EVENTLOG_SET_DIR`, `MPSIEM_RUST_ROOT`), taxonomy `parser_test` guard. Такие
  тесты должны быть отдельной явной категорией (например, `infra`/`opt-in`) с
  собственным запуском и не тихо `skip` внутри routine gate; `skip` должен быть
  видимым, а не скрывать непроверенный real path (Factory Core ClickHouse,
  official SDK).

## D13. Разрешение на реализацию

Статус: **принято 2026-12-23 — разрешён весь план (P0 + S1–S14)**.

Решение владельца: разрешить реализацию всего плана `PLAN-slices.md` v3, включая
P0 (проверенная архивация диагностики) и destructive-срезы S5/S13 (пересоздание
dev-БД, удаление legacy-колонок) — владелец подтверждает destructive-операции.

Порядок исполнения — по плану; destructive-операции выполняются после P0 и не
начинаются без фактически выполненной архивации с restore-check.

## D14. Провайдер и модель LLM: GPT Lab → Neuraldeep Qwen

Статус: **принято 2026-12-23 — Qwen ∞ XL + 3 потока**.

Агенты переводятся с GPT Lab на Neuraldeep, модель **Qwen 4**.

Ограничения Neuraldeep (зафиксированы как факт):

| Тир | Контекст | Ответ | Потоки | RPS | Скорость |
|---|---|---|---|---|---|
| Qwen ∞ | до 46k токенов | до 8 000 | 3 | 30/мин | ~130 t/s |
| Qwen ∞ XL | до 138k токенов | до 16 384 | 3 | 30/мин | — |
| +3 потока | — | — | 6 | 60/мин | — |

Точные provider IDs подтверждены официальным Neuraldeep reference 2026-12-24:
`qwen4-unlim-xl` для Qwen ∞ XL и `qwen3-embedding-4b` для embeddings
(`https://neuraldeep.ru/llms-full.txt`). Код использует именно эти строки, а не
маркетинговое имя тира.

Live `/v1/limits` 2026-12-24 подтвердил опцию Qwen ∞ XL, но сообщил для chat key
30 RPM / 3 inflight. До видимого включения дополнительных потоков код/ smoke используют
консервативный предел 30/3; +3/60 не считается подтверждённым провайдером.

Следствия для кода (выполнить вместе с D11/D11b, не отдельно «свалить»):

- единый model-конфиг на Neuraldeep Qwen во всех трёх агентах (сейчас рассинхрон:
  parser `gpt-jet`/`neuraldeep.ru`, taxonomy `deepseek-chat`/`api.deepseek.com`);
- вернуть env-контроль temperature/max_retries/streaming во все три агента
  (сейчас Normalization/Taxonomy теряют эти параметры);
- бюджеты loop (recursion/model/tool/deadline) и пороги compaction должны
  укладываться в выбранное окно контекста и лимит ответа (46k/8k или 138k/16k);
- live/authoring и параллельные tool calls не превышают rpm/streams (30/3 или
  60/6).

Открытый под-вопрос закрыт: выбран тир **Qwen ∞ XL (138k контекст / 16 384 ответ)
+ 3 потока** (итого 6 потоков, 60 RPS/мин). Это задаёт пороги compaction и
допустимый параллелизм: бюджеты loop укладываются в 138k/16k, параллельные
tool calls не превышают 60/6.

### Embeddings → Neuraldeep Qwen

Статус: **принято 2026-12-23 — Qwen embeddings; модель подтверждена**.

| Модель | Контекст | Dimension | Цена |
|---|---|---|---|
| Qwen3-Embedding-4B | 16k | 2560 | 5,36 ₽/1M |
| Qwen3-Embedding-8B | 8k | 4096 (MRL, режется `dimensions`) | 10,72 ₽/1M |
| Giga-Embeddings | 4k | 2048 | 5,36 ₽/1M |

Решение: берём **Qwen3-Embedding-4B** (2560-dim, 16k ctx). Следствия:

- смена dimension меняет identity semantic-индекса (хранение model-aware) → полная
  переиндексация всех пакетов после смены модели;
- обновить `EMBED_*` конфиг (base_url/model/2560-dim) и dimension-guard; тесты,
  пинящие размерность/`embedding_provider_dimension_mismatch`, пересобрать.

## D15. Per-agent reasoning fallback

Статус: **принято 2026-12-24 — сначала `noreason`, затем reasoning у агента, который не справился**.

- Базовый live authoring использует `qwen4-unlim-xl-noreason`. Если конкретный агент показал model-side
  failure (неверные аргументы/семантический тупик при рабочих contracts), для него допустим fallback на
  `qwen4-unlim-xl` с reasoning. Другие агенты остаются на `noreason`.
- `AGENT_ENV_FILE` задаёт общий provider config; `PARSER_AGENT_ENV_FILE`, `NORMALIZATION_AGENT_ENV_FILE` и
  `TAXONOMY_AGENT_ENV_FILE` переопределяют его только в owning service. Env files остаются Git-ignored,
  credentials не выводятся и не коммитятся.
- Reasoning fallback не запускается для transport/validation/gate defects, не ослабляет validation/publication/
  replay и не превращает failed authoring в success. Сначала исправляются доказанные code/contract bugs;
  model variant выбирается только для оставшегося model-side поведения.

## D16. Model-facing tool schemas должны быть явными во всех агентах

Статус: **принято 2026-12-24 — обязательный P1 cross-agent audit**.

- Closed nested tool arguments описываются typed Pydantic models; untyped `definition: dict` не должен скрывать
  существующую доменную схему от LLM. Plain `dict` допустим только для намеренно open-form данных.
- Фактическая `tool.args`/JSON Schema проверяется тестом, а не выводится из сигнатуры на глаз. Validation и preview
  responses содержат actionable recovery и, для сложных nested contracts, минимальный корректный пример.
- Inventory и критерии завершения: `docs/refactoring/index.md`. Найденные Factory defects
  исправляются первыми; аналогичные места в Taxonomy MP, Normalization, Parser и общих wrappers проверяются
  обязательно до объявления среза завершённым.

## D17. Native Factory: data, а не выдуманная metadata

Статус: **принято 2026-12-24 — все normalized values являются данными события**.

- Event/signature/message identifiers, timestamps, actors, severity, hosts, paths и другие normalized values —
  data. Отдельной metadata-секции/контейнера сейчас нет; модель не выдумывает её и не использует
  как причину отбрасывания значений. В общий prompt попадает только этот инвариант, без частных имён полей.
- Parser identity или constant `event_type` не является exact duplicate normalized identifier. Такие значения
  сохраняются в подходящем Core/module с lineage либо доказывается exact duplicate другого emitted поля.
- Правило форсируется кодом, а не только prompt: distinct normalized value обязан быть emitted. `unused_normalized_reasons`
  допустим только при exact duplicate того же значения и типа в другом emitted normalized-поле; prose reason
  сам по себе не доказывает право потерять значение.
- Acceptance покрытия проверяет фактические data values, а не наличие специальной metadata-области.

## D18. Partial transforms не считаются полным покрытием capture

Статус: **принято 2026-12-24 — источник частичного извлечения сохраняется как event data**.

- Бинарного `used/unused` недостаточно: один transform, извлекающий компонент compound capture, не доказывает сохранность
  остальных компонентов. Каждая code-owned implementation объявляет общий `source_coverage=full|partial` в
  `TRANSFORM_METADATA`; частные имена captures/vendors в проверке отсутствуют.
- Для `partial` обязателен отдельный direct-capture lineage того же источника с полным значением. Извлечённые
  самостоятельные компоненты также сохраняются: полное значение и декомпозиция не подменяют друг друга.
- Проверка выполняется детерминированным Normalization engine на фактическом lineage каждого preview/replay. Нарушение
  даёт `normalization_partial_capture_unpreserved`, оставляет источник в `unused_captures` и блокирует publication.
  Затем D17 обязывает Native Factory emit'ить и полное normalized-значение, и каждый distinct component.
- Общий regression использует произвольный compound `alpha/beta`: один partial extraction отклоняется, а partial extraction
  плюс полный direct source проходит. End-to-end acceptance не содержит отдельного правила для `path`, IP или vendor.

## D19. Closed value maps и semantic review unused captures

Статус: **принято 2026-12-24 — self-authored replay текущего значения недостаточен**.

- `ObservedNormalizedField.allowed_values` переносит closed domain из Normalization в typed Factory observation. `None`
  исключается из JSON/hash, поэтому старые evidence/releases сохраняют identity; объявленный domain входит в identity.
- Каждый normalized `value_map` обязан иметь declared domain и покрывать ровно все source values после declared transforms.
  Missing domain даёт `factory_value_map_domain_required`, missing/extra keys — `factory_value_map_domain_mismatch`.
  Проверка выполняется для Core и reusable modules до publication, а не только для наблюдаемого ключа.
- Для числового Core `event_severity` рост числа не может уменьшать итоговую severity; reverse-priority источник сначала
  канонизируется Normalization. Нарушение — `factory_severity_map_nonmonotonic`. Это инвариант Core, не vendor rule.
- Normalization `unused_capture_reasons` — rationale, а не code-derived verdict. Factory researcher обязан просмотреть
  каждый unused capture и запросить meaningful значение через semantic input. Constant/metadata label или обещание
  «Taxonomy назначит позже» не доказывает отсутствие потребителя. Запрет invented constants не разрешает потерять
  capture-backed facts в самой Normalization. Semantic input принимает exact unused capture или exact normalized-lineage
  capture; `expected_value` запрашивает каноническую проекцию, когда простого копирования capture недостаточно.
  `SemanticExample.source_value` отделяет исходный capture от canonical `value`: resolver и Parser golden tests
  используют source, normalized replay — output; additive `None` не меняет legacy requirement identity.
  Одинаковый source/type/output под другим именем отклоняется, а ошибочный local request до durable creation можно
  отменить `cancel_factory_semantic_input`; разные компоненты одного compound source остаются разрешены.
- Transformation finalizer сохраняет полный research result (`draft`, `case`, `work`) после publication. Field identity
  выводится из value + expected type + exact `source_capture` lineage, поэтому одинаковые значения разных captures не
  переставляются местами и publication не превращается в ложный `normalization_draft_not_created`.
- Live acceptance дополнительно проходит ручной semantic review фактического события: nonempty reason и successful
  self-authored replay сами по себе не доказывают полноту или правильность mapping.

## D20. Канонические data contracts и явное переиспользование

Статус: **реализовано 2026-12-24 — одна семантическая структура объявляется один раз; typed domain declaration проверен**.

- Сквозная карта фактических моделей и их ролей находится в `docs/refactoring/DATA_CONTRACTS.md`. Она показывает
  RAW → captures → `NormalizationResult` → `TaxonomyObservation` → `FactoryInput` → `FactoryResult`, а также
  Semantic Exchange. Источником истины остаются указанные Pydantic models, а не параллельная handwritten schema.
- Одинаковая вложенная структура обязана использовать одну domain model для typed runtime, HTTP DTO, model-facing
  JSON Schema и serialized payload, если у этих границ совпадают данные и доверие. `SemanticExample`,
  `SemanticCapability` и `TransformationContract` уже переиспользуются так между Taxonomy и Normalization.
- Отдельные Create/Edit/Durable/Execution/ORM формы допустимы только при различии набора полей, инвариантов,
  trust boundary или технической роли. Похожесть имён сама по себе не требует слияния; один универсальный класс
  для LLM, API, durable state и SQLAlchemy запрещён как скрытие server-owned/trusted данных.
- `TransformationContract.allowed_values` машинно различает canonical projection (`SemanticExample.value`) и declaration
  полного `FieldDefinition.allowed_values`. `None` исключается из JSON и сохраняет legacy identity; declared domain входит
  в requirement identity. `prove_capability` требует exact type-strict domain на candidate и active read-back. Factory
  tool использует ту же форму через optional `allowed_values`, а identity request из normalized lineage сохраняет фактический
  normalized output отдельно от исходного capture. Повторные requests исполняются многораундово по P1.8.

## Factory Lakehouse — принятые архитектурные инварианты

- Core v2 содержит ровно десять flat fields; `event_type` — semantic dictionary values, `event_modules` — фактически
  применённые modules. `origin_v1` — обязательная model-authored extension без отдельного `FactoryResult.origin`.
- Factory и MP — разные режимы и разные active registries. Одна физическая БД имеет один active semantic registry;
  MP-only artifacts, Logicore и vendored converter не импортируются в Factory/Gateway.
- `/v1/map` и `apply_factory` side-effect free. `persist=none` — default; `persist=runtime` разрешён только Factory
  `target=event` и не маскирует failure под `persist=none`. Archive содержит exact FactoryInput, NormalizationResult,
  expected FactoryResult, schema version и content hash.
- Module Lake: SeaweedFS хранит Parquet bytes, Iceberg — tables/schemas/commits, Polaris REST — catalog metadata,
  ClickHouse DataLakeCatalog — queries, PostgreSQL — Registry, releases, `source_set_hash`, `iceberg_table + snapshot_id`,
  readiness и sanitized failures. MinIO не используется; local Parquet остаётся isolated-test fallback.
- Projection tables разделены по `module_name + schema_hash_prefix`; writer владеет файлами и commits. `source_set_hash`
  меняется при late arrival, а одинаковый source set переиспользуется только после read-back. `materialize=never` не пишет,
  `materialize=auto` достраивает через тот же `apply_factory`; partial/corrupt никогда не `ready`.
- Backend возвращает только полное `core + applied_modules + lineage + releases`, сначала доказав coverage всех projections.
  Frontend не получает Polaris/SeaweedFS/ClickHouse credentials или внутренние paths; partial event запрещён.

## Программа 2026-12-27 (GOAL.md): решения по умолчанию автономного режима

Владелец недоступен; решения приняты исполнителем по дефолтам `GOAL.md` и могут быть
пересмотрены. Обоснование и декомпозиция — `PLAN-config-native-parallel.md`.

- **D-P1. Канонический источник корпусов — `test_data/` в корне репо, коммитится в git.**
  Дубликат `src/parser_agent/tests/data/artifact_cisco_firewall.log` (байт-идентичен,
  SHA256 `d6fe775e…`) удалён после перевода потребителей (`cisco_registry.py`,
  `test_release.py`, `test_mapping_evidence.py`, `DREAM.md` и tmp-скрипты) на корневой
  путь. `test_data/` не редактируется; состав 10 файлов / 12352 строки зафиксирован аудитом.
- **D-P2. Параллельный конвейер — отдельный runner-пакет `src/pipeline_runner` вне
  gateway** (дефолт GOAL.md). Host-процесс: только публичные HTTP/CLI интерфейсы агентов,
  без импорта их внутренностей и без собственных таблиц; resume-журнал — append-only файл.
  Gateway остаётся HTTP-only runtime-фасадом и authoring-оркестратором по требованию.
- **D-P3. Единый приоритет конфигурации: явный аргумент вызова → process env → env-файл →
  code default.** Исторический parser-приоритет «файл проекта важнее shell» снят: все три
  агента загружают Settings через общий `agent_core.settings`. Следствия: env-файл
  добавляет значения, но не перекрывает process env (смоки обязаны исключать
  ambient-конфликты — задача T1.8); `config_value`/`bind_external_adapters` для MP-имен
  теперь env-first; `EMBED_BATCH_SIZE`/`EMBED_SEARCH_TIMEOUT_SECONDS` унифицированы вместо
  `PARSER_EMBED_*`.
- **D-P4. Осознанные швы режимов (не устранять молча):** MP-доменные типы как контрактные
  данные в shared-слоях normalization (`engine/parser_contract.py`, `services/runtime_base.py`,
  `workbench.py`, `publication.py`) и `taxonomy engine/mp/siem.py`; ветка legacy-идентичности
  в `parser storage/ingestion.py` (миграция 0009, уходит в S13); fallback
  `PARSER_SEMANTIC_MODE` → `NORMALIZATION_SEMANTIC_MODE`/`TAXONOMY_SEMANTIC_MODE`
  (на нём завязаны check-скрипты и conftest). Полная карта — `DATA_CONTRACTS.md` (T2.5).
- **D-P5. `MP_SIEM_SDK_PROFILE` в compose-оверлеях не унифицируется:** root-оверлей берёт
  его из `TAXONOMY_REFERENCE` (один селектор reference на весь MP-контур), standalone
  parser-оверлей — из собственной переменной. Поведение MP не меняется; расхождение
  документировано в SETTINGS.md.
- **D-P6. T3.3 = recreate+replay через runner, не буквальный replay закрытого состояния.**
  БД закрытого Cisco-acceptance диспозабельные: `native_cisco_acceptance_*` существуют,
  но таблицы дропнуты фикстурами (проверено: `parser_releases` не существует, 0 строк);
  `parser_test` тоже пуст после рутинных прогонов. Эталон сравнения — числа закрытого
  acceptance из `index.md`/manifest (11 parser IDs, 1752/1752 строк, 0 открытых фидбеков);
  release-номера 1/12/55 — кумулятивная нумерация давно жившей БД, на свежем
  compose-проекте ожидаемо 1/1/1 с эквивалентным покрытием. Parser-сторона состояния
  детерминированная (`publish_cisco`-фикстура, check-acceptance зелёный), normalization/
  taxonomy-сторона воспроизводится research-циклами runner на отдельном проекте
  `runner-cisco` (это одновременно приёмка T4.3a/T4.3b).
- **D-P7. Лимиты провайдера neuraldeep (от владельца, уточняет D14):** **12 одновременных
  потоков и 120 запросов/минуту на моделях**; 429 означает лимит частоты/параллельности/
  квоты (в т.ч. дневная ёмкость ключа) и обрабатывается ожиданием `Retry-After` секунд.
  Ранняя оценка «~6 inflight» (D14) была артефактом минутного лимита при залпах
  research-циклов, а не потолком параллельности: клиент агентов (openai SDK под
  ChatDeepSeek) уважает `Retry-After`, бури 429 возникали при превышении 120 req/min
  и сжигали agent-side ретраи. Следствия: GOAL-бюджет 12 потоков достижим; терпение
  ретраев поднято (`PARSER_AI_MAX_RETRIES=8`); пул волн — 3 процесса × 4 concurrency.
- **D-P8. Replay-детерминизм: процедурное правило сейчас, движковая перевязка — в бэклоге
  (решение владельца 2026-12-28).** Taxonomy-маппинги привязаны к номеру релиза реестра:
  любая публикация (в т.ч. добавление нового парсера, не меняющего существующих) сдвигает
  релиз и инвалидирует все маппинги разом (подтверждено cisco-final4: authoring 12/12
  семей, но replay упал `mapping_missing` на квиесцентной БД — маппинги первых семей
  были созданы до публикаций больших семей). Правило эксплуатации (усиление 4а):
  replay детерминистичен только после **сходящегося** авторинга — пины перезакреплены,
  маппинги пересозданы под текущий релиз, публикаций больше нет; практически это второй
  verify-проход по файлу (финальный проход дешевле первого: `llm≈0` на покрытых семьях).
  **Бэклог (путь Б):** перевязать маппинги с номера релиза на контент (schema_version
  профиля) в taxonomy Factory — публикация без изменения контента не инвалидирует
  ничего, «второй проход» становится не нужен. Правка ядра Factory — отдельное решение
  с оценкой, к T3.3 не блокирует.
