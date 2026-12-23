# Реестр решений владельца

Статус: **черновик; D0 принят, остальные решения ожидают инвентаризацию и подтверждение**.

Факты собираются в `INVENTORY.md`. Этот файл содержит только вопросы, варианты
и последствия решений. Он не должен дублировать инвентарные таблицы.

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

Статус: `pending`.

Инвентаризация показала, что `native` у controllers обозначает tooling без MP SDK,
`factory` — отдельный semantic registry/event contract, а `coordinated` —
internal controller seam. Требуется решить:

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

Статус: `pending`. Варианты: только 28.0, только 8.0, обе версии с явным
selection и изолированными reference-specific контрактами.

Факты для решения:

- library/CLI/code defaults — 8.0, root Compose и Coordinated — 28.0;
- reference меняет не только dataset, но и counts, prompt rules и fallback
  capacity `datafield1..10` → `datafield1..20`;
- official docs mounts указывают на 28.0;
- active-reference scope guard существует, но `latest-formulas` группирует XP
  только per `parser_id`, без reference в ключе;
- mixed legacy/manually created artifact sets и coordinated+8.0 не проверены.

## D3. Судьба Coordinated

Статус: `pending`. Варианты: удалить; оставить отдельный optional workflow без
третьего agent-internal runtime-режима; сохранить текущий вариант с обоснованием.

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

Статус: `pending`. Требуется подтвердить его как независимый optional MP-only
exporter либо принять решение об удалении.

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

Статус: `pending`. Каждое исключение должно содержать обоснование, consumers и
риск. Документированное исключение без явного решения владельца не принимается.

Отдельный архитектурный вопрос (см. ниже D5b): единый механизм требований между
агентами должен жить в `agent_core`, а не дублироваться по агентам.

Фактические кандидаты:

- Taxonomy Dream и Outbox намеренно отсутствуют;
- Taxonomy `/v1/analysis*` в Factory возвращает 409, отдельного Factory analysis
  нет;
- отдельного Factory CLI нет;
- MP search имеет global semantic index, Factory — только bounded local reuse;
- MP и Factory по-разному используют external runtime ID;
- у Normalization два Dream trigger paths и два requirement-контура, которые
  нельзя считать эквивалентными;
- Rust пока не имеет Dream/HTTP/LLM path и не подключён к актуальным registries.

## D5b. Единый механизм требований в agent_core

Статус: `pending`.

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

Статус: `pending`. Отдельно определить целевую систему хранения и разделение
runtime/test ресурсов:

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

- остаётся ли общий root PostgreSQL для всех registries при запрете смешивания
  MP/Factory scopes и потребности в независимых тестах;
- где должен находиться immutable Factory archive: сейчас `factory-archive`
  volume, а SeaweedFS используется только для materialized modules;
- как согласуются archive + SQL + ClickHouse без распределённой транзакции;
- как исправить несоответствие `RUNTIME_STATE_DATABASE_URL` в example/Compose;
- какие local SQLite/Parquet fallbacks допустимы только в isolated tests.

## D7. Retention и cleanup policy

Статус: `pending`. Определить архивацию, read-back/restore checks, хранение
failed/succeeded runs, ручной cleanup и правила удаления архивов.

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

Статус: `pending`. Отдельно от статуса остальных пакетов определить:

- роль `rust_log_data_plane` в детерминированном исполнении известных форматов;
- какие части `AUTONOMOUS_RUST_DATA_PLANE_PLAN.md` подтверждаются для развития;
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

Статус: `pending`. После отдельной инвентаризации решить:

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

## D11b. Типовая проверка: pyright / mypy

Статус: `pending`.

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

Статус: `pending`. После census решить:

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

Статус: `pending`.

Выбор D0–D12 и ADR не является разрешением менять код. После выбора решений
план вертикальных срезов актуализируется, проходит независимое ревью и снова
останавливается. Реализация начинается только после отдельного разрешения
владельца с перечнем разрешённых срезов.
