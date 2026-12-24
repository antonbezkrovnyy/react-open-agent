# Прогресс рефакторинга

Журнал выполненных шагов. Ведётся по мере реализации, чтобы не запутаться.

## 2026-12-24

### Native: evidence-mismatch diagnostics и повторная live граница

- По сохранённому `eb2d6e9b` trace доказаны две конкретные причины: Core `mappings=[]` при
  expected `event_type`, а module timestamp assertion содержал исходный `+03:00` вместо emitted UTC `Z`.
  `validate_factory_snapshot` теперь принимает optional bounded diagnostics и в том же pure pass
  возвращает Core field diff и module expected/actual; `validate_factory` отдаёт их как
  `evidence_diagnostics`. Generic prompt требует executable Core rules, exact UTC assertions и запрещает
  повторять unchanged edits вместо чтения diagnostics.
- Проверки: focused 47; полный **Taxonomy 342 fast + 7 PostgreSQL + 4 baseline**, ruff/pyright/import/
  domain contracts зелёные. Replay старого candidate показал `event_type expected=[pool_group_deleted],
  actual=[]` и timestamp `12:34:56+03:00 → 09:34:56Z` именно через новый diagnostic contract.
- Live run `log-runtime-factory-research-smoke-d67c79be` / runtime `3e43af3b6e4b414299c8d77ef3403ac1`
  поднялся после liveness fix и сократил Factory loop до 41 model call, но завершился
  `requirement_readback_required` после upstream `requirement_research_failed` для четырёх exact
  unused-capture capabilities. Публикации нет, Native acceptance по-прежнему **не пройден**. Краткий
  run-specific summary сохранён в `src/runtime_gateway/tmp/factory_research_docker-d67c79be.live-summary.json`.

### S9: Logicore readiness + reference identity, срез завершён

- Logicore readiness больше не сообщает process-only `ok:true`: lightweight Taxonomy `/health/ready`
  probe требует `mode=mp` + `target_mode=mp`. Factory/mapping-only дают 503 `unsupported`; transport/
  contract failure — 503 `unavailable`, без URL/secrets и без formula download/conversion.
- `latest-formulas` grouping исправлен на `(parser_id, taxonomy)`; `taxonomy` добавлен в owning payload,
  Logicore `XpFormula`, deterministic ordering, source-set SHA-256 и каждый development item. Это
  предотвращает silent reference collision и сохраняет consumer-visible provenance.
- Follow-up: Docker healthcheck использует новый `/health/live`, поэтому Factory `unsupported` не
  блокирует Native startup. Fresh project `log-runtime-native-liveness-smoke-0601`: Logicore live 200,
  readiness 503 `unsupported`, Gateway ready 200; volumes сохранены. Это не MP external acceptance.
- Проверки: **Logicore 21 passed**, **Taxonomy 341 fast + 7 PostgreSQL**, все lint/type/domain/error
  contracts зелёные. Обязательный isolated Docker consumer smoke `4dc84784` прошёл readiness,
  reference/read-back, HTTP YAML/report download и matching source-set SHA-256: 2 source formulas,
  1 success + 1 development failure. Saturn replay/Logicore import по-прежнему не заявляются.

### S5 (Taxonomy + closure): SQLite fallback удалён из всех runtime stores

- Former SQLite Taxonomy suites переведены на unique `taxonomy_test_<uuid>` PostgreSQL DB; owning
  `taxonomy_service`/`postgres_database` автоматически маркируют DB tests, pure config/container tests
  используют non-connecting placeholder и не получают fallback. Девять boundary tests были явно
  классифицированы после fast failure, без скрытия ошибок.
- SQLite upsert/admission/process-lock fallback удалены; `taxonomy_database_url_requires_postgresql`
  каталогизирован и покрыт negative test. Migration roundtrip выполняется на PostgreSQL.
- Проверки: **Taxonomy 159 DB + 190 fast + 4 baseline**, **0 leftover `taxonomy_test_*` databases**.
  Финальный root DB: **Parser 78 + Normalization 161 + Taxonomy 159 + Gateway 37 passed**; root fast
  также полностью зелёный. Таким образом S5 закрыт целиком: aliases/reference, mode-scoped resources,
  explicit DSN и PostgreSQL-only test/runtime stores. Native/MP live limitations остаются отдельно.

### S5 (Normalization): SQLite fallback заменён isolated PostgreSQL

- Все former SQLite suites переведены на guarded PostgreSQL: shared `postgres_registry` для существующих
  cross-registry cases и unique `normalization_test_<uuid>` DB для isolated files. Файлы переименованы в
  `test_dream_postgres.py`/`test_ingestion_postgres.py`; DB marker classification обновлена. Один
  compaction test, который реально пишет runner feedback, явно стал `db`.
- Dialect-specific SQLite upsert/admission, partial-index option и legacy-only SQLite migration test
  удалены. Storage отклоняет другой driver как `normalization_database_url_requires_postgresql`.
  Historical migration code не используется как runtime fallback.
- Проверки: **161 DB + 142 fast + 2 baseline passed**, ruff/pyright/import/domain/error contracts
  зелёные; SQL read-back после прогона — **0 leftover `normalization_test_*` databases**. Это закрывает
  Normalization подсрез; Taxonomy остаётся отдельно.

### S5 (Gateway): SQLite fallback заменён isolated PostgreSQL

- Все 37 runtime/readiness tests переведены с per-file SQLite на unique `runtime_gateway_test_<uuid>`
  PostgreSQL databases. Fixture разрешает только `parser_test` cluster, dispose pool и удаляет лишь
  созданную test DB. Пять config/container tests остаются fast и не открывают соединение.
- `engine_for` и typed Settings отклоняют non-PostgreSQL как `runtime_database_url_requires_postgresql`;
  SQLite StaticPool/in-memory branch удалён. Root fast исключает `db`, root DB теперь включает Gateway.
- Проверки: **37 DB passed + 5 fast passed**, ruff/pyright зелёные; post-run SQL read-back показал
  **0 leftover `runtime_gateway_test_*` databases**. Normalization/Taxonomy SQLite suites остаются
  отдельными вертикальными подсрезами и здесь не засчитаны.

### S5 (storage): explicit DSN и live applicability feedback

- Normalization, Taxonomy и Gateway больше не имеют implicit `*_agent.db`/`runtime_gateway.db`:
  `NORMALIZATION_DATABASE_URL`, `TAXONOMY_DATABASE_URL`, `RUNTIME_STATE_DATABASE_URL` обязательны с
  каталогизированными ошибками. Isolated tests получают explicit per-test SQLite URL; это временный
  test fallback, а не скрытое production поведение и не завершённый PostgreSQL перевод всех suites.
- Root `check-db.ps1` явно передаёт Normalization/Taxonomy DSN. Autouse test fixtures уступают owning
  PostgreSQL fixtures, поэтому прежние 7 Taxonomy skip устранены, а не скрыты.
- Полный root fast: core 77, Parser 215, Normalization 194, Taxonomy 341, Gateway 41, MP SDK 45,
  converter 3781, Logicore 16. Root DB: **Parser 78 + Normalization 110 + Taxonomy 7 passed**.
  Ruff/pyright/import-linter/domain/error contracts зелёные; новый Normalization error golden обновлён.
- Native live project `log-runtime-factory-research-smoke-4f0b6455`, runtime
  `1238b51d6cf9413088d03bc43a618900`: Normalization release 1 опубликован, Factory loop сделал 77 model
  calls, но завершился `requirement_readback_required` после failed Normalization semantic research.
  Durable feedback и 145/320-event traces сохранены. Причина model guidance: parser metadata был
  ошибочно помещён в normalized-only `FactoryCondition`, поэтому modules не применялись. Engine здесь
  не «чинился» под vendor: system prompt теперь требует dedicated `parser_ids/families`, а домен
  отклоняет такие conditions как `factory_condition_metadata_forbidden`. Failed requirements не
  закрывались вручную; нужен новый live replay для доказательства исправления.
- Повторный Native run `log-runtime-factory-research-smoke-eb2d6e9b` / runtime
  `b829519daee94e3bbf683786c69620c5` подтвердил устранение прежнего applicability loop (preview стал
  успешным), но не прошёл: 95 model calls закончились `repeated_failed_tool_operation` на несовпадающих
  evidence attachments. Publication отсутствует. Read-back сохранённой DB показал failed trace
  `e6d27f213dfd4044ad04b58f8cd073f3` и два open feedback (`validation`, `repeated_failed_tool_operation`).
  Это остаётся model/evidence-authoring limitation; третий одинаковый full run не выполнялся и оба
  open feedback не закрывались искусственно.

### S5 (resources): mode-scoped Compose projects, volumes and databases

- Root Compose теперь выбирает `log-runtime-factory`/`log-runtime-mp` project и физическую
  `log_runtime_factory`/`log_runtime_mp` БД одним `TAXONOMY_MODE`. Все agent DSN и Gateway audit по
  умолчанию используют selected DSN; Polaris schema/bootstrap/runtime и healthcheck тоже переведены,
  старого implicit `log_runtime` в topology не осталось. Run-specific `-p` сохраняет дополнительную
  изоляцию. Старые ресурсы не удалялись.
- Первый smoke выявил stale Polaris DSN до трафика; после исправления `smoke_factory_docker.py`
  полностью зелёный: project `log-runtime-factory-smoke-18c20a3b`, Parser/Normalization/Factory
  release 1, identical replay до/после restart, нулевые case/research и MP side effects.
  Отдельный fresh MP Postgres `log-runtime-mp-resource-smoke-0427` healthy, `current_database()` =
  `log_runtime_mp`; init read-back видит обе mode-specific DB names. Контейнеры остановлены без
  удаления volumes.
- Smoke больше не импортирует удалённый `rule_orchestration`: текущий candidate сериализован в
  autonomous `scripts/fixtures/synthetic_factory.json` и валидируется активными Pydantic models.
  Host command использует `src/taxonomy_agent` project с реальными dependencies; локальный current-engine
  replay fixture зелёный. Удалённые coordinated commands в README/docstring исправлены.
- Проверки: Gateway ruff/pyright + **40 tests**, обе Compose configs и factory Docker acceptance.
  Это закрывает per-mode default resources, но не explicit-DSN/SQLite fallback подсрез.

### S5 (reference): explicit MP reference everywhere

- `RuntimeMpTaxonomy`, HTTP `ApiSettings`, CLI, Dream и Outbox больше не имеют implicit MP reference:
  каждый MP runtime выбирает `mp_siem_8.0|mp_siem_28.0`; отсутствие даёт `taxonomy_reference_required`
  до runtime side effects. Publication service тоже получает reference обязательным параметром.
- Factory очищает irrelevant reference и работает без него. Compose больше не подставляет 28.0 молча;
  `.env.example` требует явного выбора только для MP. Analysis без injected service также требует reference.
- Проверки: **Taxonomy 338 fast + 7 PostgreSQL + 4 baseline**, lint/import/domain/error/pyright зелёные;
  Native Factory и MP 28.0 Compose configs валидны. Это закрывает D2 default discrepancy, но не per-mode
  DSN/SQLite части S5.

### S5 (config): Gateway mode alias isolation

- Gateway `Settings` больше не использует `populate_by_name`: ambient `TAXONOMY_MODE` и Python field
  `taxonomy_mode` не могут подменить независимый `RUNTIME_TAXONOMY_MODE`. Test helpers перешли на
  явные `RUNTIME_*` aliases; поведение выбора `factory|mp` сохранено.
- Проверки: **Gateway 40 passed**, ruff/pyright зелёные; regression test доказывает ambient ignore,
  field-name ignore и явный MP selection. Остальные части S5 (per-mode resources, reference и SQLite)
  этим коммитом не закрыты.

### S8: Taxonomy Dream + typed Outbox, срез реализован

- `taxonomy-dream` выполняет deterministic Native/MP review с отдельными baselines, общим
  `DreamTrigger`, durable retries/leases, run-specific traces и gzip+SHA-256 artifacts. MP apply
  использует только existing exact-evidence `refresh_normalization_release` с mutation fences;
  duplicate mappings не объединяются и feedback не закрывается автоматически. Empty Factory имеет
  honest release 0; stale Factory rebase остаётся явно failed до появления typed safe operation.
- `taxonomy-ingest` принимает successful typed `NormalizationResult` с exact release/mode/record
  identity. Covered Native/MP input завершается без LLM; research требует submitted exact candidate,
  fresh official MP formula validation либо Factory gates и deterministic source replay. Admission
  cap/dedup, JIT CAS claims, heartbeat, absolute-expiry recovery и stale-owner fencing реализованы.
- Migration 0011 создаёт ровно три consumed tables: Dream runs/artifacts и ingestion outbox.
  Factory analysis открыт отдельно (`de7a96e`) и использует owning feedback + empty base release 0.
- Проверки: **Taxonomy 336 fast + 7 PostgreSQL + 4 baseline**, включая concurrent outbox claim;
  ruff/import-linter/domain-docs/error emitters/pyright и `uv lock --check` зелёные. Полный root
  `checks/check-fast.ps1` также зелёный (core 77, Parser 215, Normalization 193, Taxonomy 336,
  Gateway 39, MP SDK 45, converter 3781, Logicore 16). Новых LLM prompts/loop mechanics срез не менял;
  deterministic Dream/Outbox не выдаются за дополнительную live acceptance.

### S7: live Qwen verification — ограничение official SDK

- Parser run `723e5e9f` построил и validated draft, но publish откатился после transient embedding
  HTTP 422. Тот же сохранённый draft позже прошёл штатный publish: **release 1, 67 semantic documents,
  exact replay ok/21 captures**; read-only batch retry вернул 64 vectors ×2560, поэтому input/dimension
  bug не подтверждён. Recovery feedback закрыт фактическим resolution, open feedback после него 0.
- Continued run `22284bbbf35f4ffdb70723b09b5703ff` успешно выполнил Parser/Normalization и получил
  submitted Taxonomy mapping, но остановился на `taxonomy_mp_validation_failed` с `ValueError`.
  Fresh rebuilt run `32fc3135562242c7bea4acf10a6dfccd` повторил тот же boundary; все three loops
  дошли до результата и failure evidence содержит zero open feedback. Полный MP acceptance не зелёный.
- Read-only official SDK reproduction на актуальном rebuilt image дал точную причину:
  `mp_sdk_config_invalid:missing_env:MP_SIEM_SDK_NORMALIZER_CLI`. Default SDK mount содержит только
  README, официальные Linux `rcc`/`normalizer-cli` не предоставлены. Это infrastructure limitation,
  а не подтверждённый semantic formula failure; эмуляция не использовалась и новых MP retries нет.
- Smoke теперь всегда пересобирает images и выполняет SDK config/file preflight. Run `d1822fc6`
  доказал fail-fast на отсутствующем `MP_SIEM_SDK_NORMALIZER_CLI` до любого `/v1/process` вызова.
  Deadlines 3600/provider timeout 900 явно читаются внутри контейнера; host-only env bug устранён.

### S7: общий checkpoint store + metrics middleware

- `agent_core.checkpoint` содержит bounded incremental `CheckpointState`,
  identity-aware thread-safe LRU `CheckpointStore` и общий lock для construction.
  Parser сохраняет env-controlled capacity/clip; prompts/case/workspace rules не
  менялись.
- Дословно общий `MetricsMiddleware` вынесен из Normalization/Taxonomy в
  `agent_core.metrics`; error middleware остаётся доменным до S10.
- Taxonomy tests autouse удаляют ambient `TAXONOMY_MODE/TARGET_MODE`; targeted
  default-Native config test прошёл без ручной очистки shell.
- Проверки: **core 77**, Parser **215 fast + 78 db + 3 baseline**,
  Normalization **193 fast + 110 db + 2 baseline**, Taxonomy **324 fast + 6 db +
  4 baseline**; ruff/import-linter/pyright зелёные.
- Live Qwen full-authoring acceptance пока не зелёный; failures и следующий
  эксперимент документируются отдельно, не смешиваются с этим verified refactor.

### S7: live Qwen verification (в работе)

- Credentials хранятся в Git-ignored `.env.neuraldeep`; Compose получил
  `AGENT_ENV_FILE` с прежним default. Chat provider smoke: Qwen `OK`;
  embedding provider: 2560 dimensions/unit norm.
- Первый isolated authoring run не дошёл до LLM из-за занятого ClickHouse 8123.
  Smoke теперь назначает port 0 всем published services и сохраняет исходный
  `CalledProcessError` output в run log.
- Run `e41d1208` дошёл до живого Parser: draft/save/validate прошли, затем
  `agent_deadline_exceeded` через 600s. Gzip trace `7d09dd048a1947b9a0e40a9fbefd5661`
  прочитан из сохранённой DB: 53 events, 14 tool calls, 7 compaction events;
  последний model call занял ~92s. Это измеренная latency, не schema loop.
  Agent deadlines выставлены 3600s, provider request 900s, Gateway authoring 7200s.
- Последующие фактические результаты и terminal SDK limitation вынесены в отдельный раздел выше.
  Failed volumes/reports/traces сохранены; этот исторический пункт больше не означает активный run.

### P0: проверенная архивация диагностики

- Run `p0-20261223T225937Z`, архив вне репозитория:
  `C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\p0-20261223T225937Z`.
- Полные `pg_dumpall` трёх существующих clusters + globals/test clones:
  deploy 1 449 238 bytes, parser_agent 7 802, runtime 74 069 847; SHA-256 в manifest.
  Каждый восстановлен в отдельный fresh PostgreSQL container; database names и
  точные row counts всех пользовательских таблиц совпали. Runtime: 50 tables/1451 rows.
- Три текущих SQLite defaults сохранены через online backup, открыты свежие
  read-only копии и сверены per-table rows: Normalization 17/234, Gateway 3/3406,
  Taxonomy 17/140.
- Сохранены 3 Compose configs, container states и image IDs/digests. Четыре running
  agent containers ссылаются на уже удалённые local image IDs; это честно записано
  как `image_available=false`, не скрыто. Manifest status:
  `complete_with_unavailable_image_ids_recorded`.
- P0 закрыт и разблокирует S5/S13 по D13; legacy table/SQLite deletion выполняются
  только отдельными срезами после этого архива.

### S7 (D5 #6): удаление Normalization legacy contour + один Dream scheduler

- Удалены `domain/models/requirements.py`, `services/extraction.py`,
  `engine/gates.py`, `storage/requirements.py` и их state-machine tests.
  `request_extraction` теперь создаёт только Parser-owned requirement; evidence
  выводится из golden tests при отсутствии отдельного списка, malformed input —
  typed `invalid_tool_arguments`.
- Dream закрывает extraction feedback по Parser `succeeded` + exact current release
  через публичный `RuntimeParser`; новый behavioral test это пинает.
- `requirement-list/show` читают transformation repository с parser filter;
  `requirement-action` удалён. Concurrent insert test мигрирован на Transformation.
- Runtime trigger/last-run helpers удалены: `RuntimeNormalization.dream` только
  review/apply, единый due/retry/baseline scheduler — `dream_runner`. SQLite naive
  regression использует реальный `as_utc_datetime`; domain checker обновлён на
  актуальные models (старые coordinated/requirements imports удалены).
- Удалены 34 legacy error codes + golden/boundary/dynamic pins обновлены.
  `ExtractionRequirementRecord`/migration физически остаются до S13 после P0;
  runtime readers отсутствуют. `.gitignore` игнорирует отдельный `.env.neuraldeep`.
- Проверки: focused 58; **Parser 215 fast + 78 db + 3 baseline**, **Normalization
  193 fast + 110 db + 2 baseline**; ruff/import-linter (5 kept)/pyright/domain-docs/
  error-code contracts зелёные. Provider live: Qwen chat `OK`, embedding 2560/unit.
  Полные live agent smoke будут выполнены на run-specific ресурсах, не старых
  hardcoded drop-schema scripts.

### S7 (D5b): общие durable requirement gates

- `agent_core.requirements` добавляет structural `RequirementEnvelope` Protocol,
  expected-revision CAS, allowed transitions, immutable payload/protected links,
  append-only history + release consistency и shallow/nested checkpoint merge.
- Parser/Normalization/Taxonomy repositories и controllers мигрированы; доменные
  модели не импортируют core. Release-specific closing gates остаются в owning storage.
- Проверки: **core 72**; focused Parser 4, Normalization 14, Taxonomy/Factory 11;
  полный **Parser 215 fast + 78 db + 3 baseline**, **Normalization 197 fast + 126 db +
  2 baseline**, **Taxonomy 324 fast + 6 db + 4 baseline**; ruff/import-linter/pyright
  и error contracts зелёные. Error emitters 251/291/325 после переноса в core.
- D5b позже закрыт удалением legacy contour (см. выше); на этом шаге фиксировался
  только перенос общих gates. Live smoke тогда ждал credential.

### S7 (D5 #5): единый runtime identity

- MP уже разделял internal `run_id` и external `runtime_run_id`; Factory теперь
  тоже всегда создаёт внутренний UUID вместо использования внешнего ID как run ID.
- External ID по-прежнему передаётся в trajectory/requirements; тест
  `test_native_authoring_separates_internal_run_and_external_runtime_ids` проверяет
  internal run в research/result и external ID в loop одновременно.
- RUNTIME/Taxonomy AGENTS и D5 #5 синхронизированы. Проверки: ruff/import-linter/
  pyright + **Taxonomy 324 fast + 6 db + 4 baseline** passed. Live acceptance
  отдельно отслеживается в S7 live verification и здесь не засчитывается.

### S7 (D11): общие loop state/tool ledger/budgets

- Добавлены `agent_core.loop` и `agent_core.limits`: `RunState`, `ToolOutcome`,
  parallel call registration/scan, repeated-failed-mutation kill guard, injected
  correction hooks, checkpointer partial recovery, общие model/tool/deadline codes,
  `limits_stop` и positive env integer validation.
- Parser/Normalization сохраняют domain-specific submit state в наследниках;
  Taxonomy и Factory используют `RunState` напрямую. Factory больше не импортирует
  приватные `_RunState`/`_scan_tool_messages` из MP loop.
- Локальные limits оставляют только env names/defaults и typed/env readers;
  доменные terminal/verdict/publication правила не переносились.
- Проверки: **agent_core 67**, Parser **215 fast + 78 db + 3 baseline**,
  Normalization **197 fast + 126 db + 2 baseline**, Taxonomy **323 fast + 6 db +
  4 baseline**; ruff/import-linter/pyright зелёные. Error emitters теперь 257/298/332
  после переноса в core; прежние warning 7/64 не выросли.
- Live acceptance выносится в S7 live verification ниже; на этом шаге он не
  засчитывался. Позже полученные credentials не меняют фактическую историю.

### S7 (D14): единый Qwen model/embedding profile

- Официальный Neuraldeep reference подтвердил IDs `qwen4-unlim-xl` и
  `qwen3-embedding-4b`. `agent_core.llm` задаёт общий 138k/16384 profile;
  `max_tokens=16384` проверен на реальном ChatDeepSeek constructor без network call.
- Parser/Normalization/Taxonomy используют один typed `Settings.from_env` path;
  temperature/max_retries/streaming восстановлены во всех wrappers. Defaults и
  `.env.example` обновлены; локальные GPT Lab `.env` владельца не изменены.
- `agent_core.embedding` проверяет 2560 dimensions для выбранной Qwen model до
  indexing; unknown custom models сохраняют прежнее поведение. Неиспользуемые
  `python-dotenv` dependencies Normalization/Taxonomy удалены, locks обновлены.
- Проверки: **agent_core 60**, Parser **215 fast + 78 db + 3 baseline**,
  Normalization **197 fast + 126 db + 2 baseline**, Taxonomy **323 fast + 6 db +
  4 baseline**; ruff/import-linter/pyright и error-code contracts зелёные.
- Provider smoke после получения credentials: Qwen chat ответил `OK`, embedding —
  2560 dimensions/unit norm. `/v1/limits` показал 30 RPM/3 inflight; +3/60 не
  подтверждено. Полный live agent smoke и provider reindex фиксируются отдельно;
  старый provider не подставлялся.

### S6: dual-mode CLI + D1b/D1c, срез завершён

- Taxonomy CLI получил `--mode native|mp` (default Native), общий `status`, `map`,
  `research`, `draft-publish`; MP-only search/draft-save отклоняются честно.
  Native map требует exact record metadata до runtime/case; MP authoring options
  сохранены. Global runtime mode и search mode разведены по `dest`.
- D1b: MP `target_mode` обязателен явно; `native` — только standalone mapping-only
  diagnostic, полный MP и Gateway требуют `mp`. Factory default Native сохранён.
- D1c: readiness Parser/Normalization/Taxonomy сообщает modes; Gateway
  `/health/ready` сверяет полную Native/MP матрицу и отклоняет mismatch/mapping-only
  HTTP 503 до ready. Compose config проверен.
- Добавлены `test_cli.py` (5) и Gateway `test_readiness.py` (4, включая 2 mode
  matrix cases); Gateway autouse fixture изолирует ambient `.env` mode в тестах.
- Проверки: ruff + pyright затронутых пакетов зелёные; Taxonomy error emitters 336
  (прежнее 64-code warning); **Taxonomy 322 fast + 6 db + 4 baseline**,
  **Normalization 196 fast + 126 db + 2 baseline**, **Gateway 39 passed**,
  Parser API 14 + **3 baseline**, `docker compose config --quiet` passed.
- S6 закрыт: runtime/authoring имена у всех агентов, `map_normalized`/`map_raw`,
  authoring controllers, dual-mode CLI, D1a/D1b/D1c. Следующий основной срез — S7.

## 2026-12-23

### S6 (Taxonomy): AuthoringNativeTaxonomy + AuthoringMpTaxonomy

- `FactoryResearchService` → `AuthoringNativeTaxonomy`; модуль перенесён в
  `services/authoring.py`. Это реальный controller `/v1/research`, finalize и replay.
- Функциональный `agent.suggest` заменён `AuthoringMpTaxonomy.research` в том же
  модуле: bound runtime, прежний bounded loop, recursion 400 и injectable factories.
  Старой compatibility-функции нет.
- API/CLI и fake runners используют новую bound-сигнатуру без повторного service
  argument; добавлен `test_authoring.py` на runtime binding/default budget.
- Удалены устаревшие coordinated claims из затронутого AGENTS; docs обновлены.
- Проверки: ruff + 4 import-linter contracts + pyright зелёные; error emitters 331
  (прежнее warning о 64 непокрытых кодах сохраняется); **Taxonomy 316 fast + 6 db +
  4 baseline passed**.

### S6 (Normalization): AuthoringNormalization

- Research-оркестрация перенесена из `RuntimeNormalization.research` в новый
  `services/authoring.py::AuthoringNormalization`; runtime сохраняет только
  deterministic execution/read models/publication/maintenance.
- CLI, ingestion и behavioral tests используют новый класс; низкоуровневый
  `agent.suggest` остаётся injected runner, как `run_observation` у Parser.
- Два DB-теста переведены со старого `service.research` patch на фактический
  `ingest.AuthoringNormalization` seam; старого метода больше нет.
- Services README/DREAM/HOW_IT_WORKS синхронизированы.
- Проверки: ruff + 5 import-linter contracts + pyright + error-code contract
  зелёные; **Normalization 195 fast + 126 db + 2 baseline passed**.

### S6 (D1a): канонический map_normalized + явный map_raw

- `RuntimeMpTaxonomy.map(parser_id, raw, context)` → `map_raw`; старого
  compatibility-имени `map` больше нет. Все library tests и README обновлены.
- `map_normalized(NormalizationResult, parser_release, normalization_release)`
  закреплён каноническим runtime/HTTP входом. Native `map(FactoryInput)` сохранён,
  потому что принимает typed input, а не RAW convenience.
- Решение записано в D1a; PLAN/NEXT синхронизированы.
- Проверки: ruff + import-linter (4 kept) + pyright зелёные;
  **Taxonomy 315 fast + 6 db + 4 baseline passed**.

### S6 (Parser): RuntimeParser + AuthoringParser

- Бывший модуль-фасад `services/runtime.py` преобразован в `RuntimeParser`:
  все 50 операций стали методами; публичный function-фасад не сохранён.
  Общий stateless-инстанс `runtime` используется Parser, Normalization и smoke
  consumers; snapshots/releases не кэшируются.
- Добавлен `services/authoring.py` с `AuthoringParser`: `/v1/research` и
  extraction-requirement research используют injected runner/factory; typed
  failures и поведение ответов сохранены. Golden requirement replay перенесён в
  `RuntimeParser.replay_extraction_requirement`.
- Мигрированы Parser agent/entrypoints/services/tests, Normalization aliases
  `registry_storage`/`parser_runtime`, связанные Runtime Gateway/MP SDK smoke
  scripts и services documentation. HTTP API стал тонким адаптером.
- При финальном consumer-grep найдены и исправлены пропущенные прошлыми rename
  ссылки в четырёх Factory smoke: `NormalizationService` → `RuntimeNormalization`,
  `FactoryService` → `RuntimeNativeTaxonomy`; Taxonomy docs синхронизированы.
- Проверки: ruff + import-linter + pyright зелёные у Parser/Normalization;
  error-code emitters 261/303; **Parser 215 fast + 78 db + 3 baseline**,
  **Normalization 195 fast + 126 db + 2 baseline**, **Taxonomy 315 fast + 6 db +
  4 baseline** passed. Runtime Gateway scripts ruff green.
- Parser не требовал live smoke: agent loop/prompt/model/agent_core не менялись.

### S6 (Normalization): переименование runtime сервиса

- `NormalizationService` → `RuntimeNormalization` (runtime `/v1/normalize`),
  механический rename по 23 файлам (normalization_agent + taxonomy_agent consumers).
- Проверки: ruff green обе; **normalization 195 fast + 126 db, taxonomy 315 fast + 6 db passed**.
- Parser приведён к той же схеме отдельным подшагом — см. S6 (Parser) выше.

### S6 (Taxonomy): переименование runtime/authoring сервисов

- Механический rename по всему пакету (33 файла):
  `TaxonomyService` → `RuntimeMpTaxonomy` (runtime MP mapping),
  `FactoryService` → `RuntimeNativeTaxonomy` (runtime Native/Factory).
  Это делает runtime-контур явным по D1 (Runtime/Authoring glossary).
- Проверки: ruff green; **315 fast + 6 db + 4 baseline passed** (taxonomy).
- Runtime Gateway Factory consumers и Taxonomy docs догружены в S6 (Parser) после
  финального grep по всем пакетам.
- Дальше (подшаги S6/S7): `map_normalized` canonical + `map_raw`, authoring-имена
  (AuthoringNativeTaxonomy/AuthoringMpTaxonomy), agent_core механика + Qwen XL.

### S3b (Taxonomy): удаление coordinated-швов

- Удалены `domain/models/coordinated.py`, `agent/prompts/taxonomy_coordinated.md`,
  `tests/test_coordinated_payload.py`.
- `CaseForm`: убран `coordinated_event`; `mp_formula` оставлен.
  `domain/models/__init__` — экспорт `COORDINATED_RUBACKUP_PARSER_ID`/
  `CoordinatedEventPayload` убран. `errors.py` — `taxonomy_coordinated_scope_forbidden` убран.
- `agent/modes.py`: `TargetMode=native|mp`, фильтры упрощены. `agent/tools.py` —
  убран `coordinated_event` + `target_mode in {mp,coordinated}`. `agent/loop.py` —
  `== "mp"`. `prompts/__init__.py` — убран coordinated prompt. `entrypoints/cli.py` —
  `--target-mode native|mp`.
- `services/cases.py` — убраны coordinated_event обработка/scope checks в
  `fill_form`/`case_status`/`submit`.
- Тесты: `test_agent_prompts.py` (mp-only prompt), `test_mp_sdk_tools.py`
  (убран CoordinatedEventPayload + coordinated_registry).
- Проверки: ruff green; **315 fast + 6 db passed** (taxonomy, native+mp без регрессий).
- Итог S3b по всем агентам: parser 215+78, normalization 195+126, taxonomy 315+6
  passed. Coordinated полностью удалён из всех трёх агентов.

### S3b (Normalization): удаление coordinated-швов

- Удалены `domain/models/coordinated.py`, `agent/prompts/registry_coordinated.md`,
  `tests/test_coordinated_payload.py`, `fixtures/prompts/system_prompt_coordinated.txt`.
- `CaseForm`: убраны `coordinated`, `coordinated_payload` + валидатор; `mp_formula`
  оставлен. `domain/__init__`/`models/__init__` — экспорт убран (CaptureReference и
  др. coordinated-типы). `errors.py` + `fixtures/error_codes.json` — coordinated-коды убраны.
- `agent/modes.py`: `TargetMode=native|mp`, фильтры упрощены. `agent/tools.py` —
  убраны coordinated-аргументы/коды/`target_mode in {mp,coordinated}`. `agent/loop.py` —
  убрана coordinated-ветка. `prompts/__init__.py` — убран coordinated prompt.
- `services/cases.py` — убрана coordinated-обработка в `fill_form`/outstanding/submit.
- `entrypoints/cli.py` — `--target-mode` теперь `native|mp`.
- `test_prompt_golden.py` — coordinated-тесты/части убраны.
- Проверки: ruff green; **195 fast + 126 db passed** (normalization, native+mp без
  регрессий).

### S3b (Parser): удаление coordinated-швов

- Удалены `domain/models/coordinated.py`, `services/coordinated.py`,
  `agent/prompts/registry_coordinated.md`.
- `CaseForm`: убраны `coordinated`, `coordinated_extraction` + валидатор;
  `mp_formula` оставлен (обычный MP). `domain/__init__`/`models/__init__` —
  экспорт убран. `errors.py` — 8 coordinated-кодов удалены.
- `agent/modes.py`: `TargetMode=native|mp`, убраны `_COORDINATED_ARGUMENTS`,
  `resolve_target_mode`; `case_tool_schema`/`case_argument_error` упрощены до
  mp_formula. `observation.py` — убраны `coordinated`/`_workflow_mode` и
  `run_coordinated_observation`. `cli.py` — убран `make_coordinated_agent`.
  `validation.py` — убран `check_coordinated_extraction`. `tools.py` — убраны
  coordinated-аргументы/submit-гейт/коды. `prompts/__init__.py` — убран
  coordinated prompt + `resolve_target_mode`.
- `services/cases.py` — убрана coordinated-обработка в `fill_case`/`case_status`.
- Тесты: удалены `test_coordinated_payload.py`, `system_prompt_coordinated.txt`;
  coordinated-части в `test_mp_sdk_tools`, `test_agent_boundary`, `test_case_form`,
  `test_standalone_runtime`, `test_prompt_golden` (+ недостающие pytest imports).
- Проверки: ruff green; **215 fast + 78 db passed** (parser, native+mp без
  регрессий). Baseline parser **3 passed**.

### S4: удаление Rust crate

- `src/rust_log_data_plane` заархивирован в `archives/rust_log_data_plane-2026-12-23.tar.gz`
  (исключён `target/`), read-back подтверждён, удалён из дерева.
- `AUTONOMOUS_RUST_DATA_PLANE_PLAN.md` остаётся отдельным треком (уже помечен как
  план, не реализация).
- `MPSIEM_RUST_ROOT` указывает на Saturn mpsiem-библиотеку (не на crate) —
  converter-тесты не затрагиваются; `test_container.py` имеет отрицательный
  assert (`rust_log_data_plane not in compose`) — не сломан.
- Обновлены `.gitignore`, `src/.dockerignore`, package-таблицы в `README.md` и
  `src/parser_agent/README.md` (удалены/помечены web, coordinated, rust).
- Root `AGENTS.md`/`REFACTORING.md` sync — отложено в S14.
- Проверки: crate архивирован read-back; runtime-кода crate не импортировал.

### S3a: архивация coordinated_workflow + rule_orchestration

- Заархивированы `src/coordinated_workflow` → `archives/coordinated_workflow-2026-12-23.tar.gz`
  и `src/rule_orchestration` → `archives/rule_orchestration-2026-12-23.tar.gz`
  (исключены .venv/кэши/tmp/.env), read-back подтверждён.
- `src/runtime_gateway/scripts/smoke_docker.py` архивирован (git rm): он сидировал
  synthetic RuBackup через `rule_orchestration` (`synthetic_rubackup_603_spec` +
  `NativeBackend.lower`) — после удаления библиотеки его seeding невозможен.
  Это RuBackup combined-authoring smoke; базовый runtime-flow покрывается
  `runtime_gateway/tests/test_api.py` и factory-smoke.
- `checks/check-fast.ps1`: удалены шаги `rule_orchestration` и
  `coordinated_workflow`. `compose.yaml`/CI на пакеты не ссылаются.
- Решение D3a владельца: «архивируй coordinated + rule_orchestration».

### S2: минимальный доверенный behavioral baseline

- Зарегистрирован маркер `baseline` в parser/normalization/taxonomy pyproject.
- Помечено 9 behavioral-тестов по контрактам REFACTORING §12.3: cross-agent flow
  (taxonomy MP event), Native Factory event (genesis+execution), publish/replay/
  read-back (parser/normalization), release lifecycle, requirement exchange
  (reverse chain close), traces/feedback/findings, no-side-effects-on-error.
- Документ `docs/refactoring/BASELINE.md` (запуск `pytest -m baseline`, покрытие,
  ограничения).
- Проверки: collect-only по всем агентам корректен; прогон — parser **3 passed**,
  normalization **2 passed**, taxonomy **4 passed** (вкл. Native Factory genesis
  на изолированной parser_test). Исправлены недостающие `import pytest` в
  test_agent_authoring/test_normalization_service/test_runtime (иначе каскад
  NameError при коллекции).

### S1 (часть): smoke-скрипты — run-specific ресурсы и сохранение volumes (D7)

- 7 smoke-скриптов (`smoke_docker`, `smoke_factory_docker`,
  `smoke_factory_runtime_docker`, `smoke_factory_research_docker`,
  `smoke_authoring_docker`, `explore_factory_second_family_docker`,
  `checks/smoke-logicore-export.py`): unique per-run Compose project и
  report/outputs (uuid suffix) — повторный запуск не переиспользует stale data и
  не перезаписывает прошлые отчёты; `down -v --remove-orphans` →
  `down --remove-orphans` (volumes/диагностика сохраняются, контейнеры останавливаются).
- Docstring'и обновлены под D7. `explore_factory_second_family_docker` использует
  `RUN_ID`/`compose` из `smoke_factory_research_docker`.
- Проверки: ruff green по всем скриптам; `py_compile` OK; фактический `down -v`
  больше не встречается (остался только в комментариях). Docker-smoke **не
  запускались** (тяжёлые/destructive) — проверка синтаксиса/линта, не live-прогон.

### S1 (часть): явная категория `infra`/`opt-in` для env-gated тестов

- Зарегистрирован маркер `infra` в `taxonomy_agent/pyproject.toml` и
  `mpsiem_xp_converter/pyproject.toml`.
- Помечены: `taxonomy test_factory_clickhouse.py` (`db`+`infra`, ClickHouse),
  `converter test_eventlog_set_report.py::test_report_on_eventlog_set` (`infra`,
  EVENTLOG_SET_DIR), `converter test_field_cast_runtime.py::test_generated_field_casts_in_saturn`
  (`infra`, MPSIEM_RUST_ROOT).
- Routine gate исключает `infra` (не тихий skip): `check-fast.ps1` taxonomy
  `not db and not infra`, converter `not infra`; `check-db.ps1` taxonomy
  `db and not infra`; justfile taxonomy/converter синхронизированы. Отдельный
  запуск — `pytest -m infra`.
- Проверки: collect-only подтверждает фильтры (taxonomy `not db and not infra` → 320,
  `infra` → 1, `db and not infra` → 6; converter `not infra` → 3781, `infra` → 2);
  converter fast **3781 passed**; taxonomy fast **316 passed + 4 failed** — падения
  из-за ambient `TAXONOMY_MODE=mp` в shell (D12, env-изоляция — scope S11), с чистым
  env те же 4 теста **passed**. Не связано с правками.

### S1 (часть): retention не удаляет `running`-трейсы

- Во всех трёх агентах `prune_traces` (`parser/storage/observation_traces.py`,
  `normalization/storage/traces.py`, `taxonomy/storage/traces.py`) теперь удаляет
  только завершённые (`succeeded`/`failed`) сверх retention; `running` и прочие
  не-терминальные статусы сохраняются (D7 — активная работа не удаляется).
- Behavioral-тесты: `parser test_trace_analysis.py::test_trace_retention_preserves_running_traces`,
  `normalization test_traces.py::test_retention_preserves_running_traces`,
  `taxonomy test_traces.py::test_retention_preserves_running_traces`.
- Проверки: ruff + import-linter green (parser 4, normalization 5, taxonomy 4 kept);
  parser `test_trace_analysis.py -m db` **5 passed**; normalization `test_traces.py`
  **3 passed**; taxonomy `test_traces.py` **3 passed**.

### План вертикальных срезов + независимое ревью

- Написан `docs/refactoring/PLAN-slices.md` (P0 + S1–S14) под принятые решения.
- Прогнан через независимое ревью чистым субагентом; найдено 5 блокеров (нет
  baseline-среза, нет среза Logicore/D4, D2 не операционализирован, D5 не учтён,
  приёмка ошибочно §15.1–15.11 вместо 17 критериев). Все блокеры и 15 рекомендаций
  внесены в v2.
- Закрыт D5 (почти полный паритет) — внесён в v3: добавлен срез S8 (Taxonomy
  Dream/Outbox + Factory analysis), Factory CLI в S6, runtime ID в S7.
- **D13 — владелец разрешил весь план (P0 + S1–S14), включая destructive-операции.**
  Начало реализации — S1 (после проверки `git status` и read-only инвентаризации
  живых ресурсов). Остались решение-гейты: D3a (rule_orchestration),
  D1a/D1b/D1c, под-вопросы D2/D6 — на своих срезах.

### Пройдены открытые решения D1–D14 с владельцем

Собраны и записаны в `DECISIONS.md`:

- D1 — схема нейминга Runtime/Authoring принята;
- D2 — MP reference: обе версии (8.0 и 28.0);
- D3 — coordinated заархивировать/удалить (вместо него х2 по агентам и СУБД);
- D4 — Logicore Export сохранить (вторая по важности фича);
- D6 — отдельная СУБД/registries/volumes на режим (Native ≠ MP);
- D7 — целевая политика сохранения (REFACTORING §11);
- D9 — удалить `rust_log_data_plane`; `AUTONOMOUS_RUST_DATA_PLANE_PLAN.md` —
  отдельный трек;
- D10 — единый общий ERROR_CATALOG/обработка ошибок + короткие доки;
- D11b — оставить pyright и ужесточить (не mypy);
- D12 — целевая система тестов + явный infra/opt-in для env-gated тестов;
- D14 — Qwen ∞ XL (138k/16k) + 3 потока (итого 6 потоков, 60/мин).
- D5 — почти полный паритет: добавить Taxonomy Dream/Outbox, Factory analysis,
  Factory CLI для обоих режимов, унифицировать runtime ID и Normalization
  контуры; исключение — Factory локальный reuse-поиск.

### Архивация и удаление Web

- `src/web` заархивирован в `archives/web-2026-12-23.tar.gz` (исключены
  `node_modules`, `.venv`, кэши, `tmp`, `.env`).
- `src/web` удалён из дерева; история Git сохраняет исходный код.
- Решение владельца: Web вне scope; `DECISIONS.md` D8 — archived/removed.

### Удаление legacy: Normalization `claim_due`

- Удалён compatibility batch API `claim_due` из `storage/ingestion.py`
  (production использует `claim_next`).
- `tests/test_ingestion.py`: удалён `test_claim_due_is_atomic_across_sessions`;
  `test_stale_running_record_recovers_without_llm` переведён на `claim_next`;
  импорт `Session, engine` убран.
- Проверки: ruff + import-linter green; non-DB **198 passed, 132 deselected**.

### Удаление legacy: `normalization_to_parser` Exchange bridge

Требование доставлено в Parser через typed storage, а не через Exchange.

- Parser: добавлен public seam `runtime.create_extraction_requirement(payload)`
  → `services.requirements.create_requirement`; удалён `normalization_to_parser`
  из `services/runtime.py` и `services/exchange.py`.
- Parser Dream: `process_extraction_feedback` → `process_extraction_requirements`
  (читает `requirements.list(status="pending")`, закрывает через новый
  `services.requirements.complete_requirement` с replay/read-back).
- Normalization `agent/session.request_extraction`: вместо Exchange-моста —
  `create_extraction_requirement`; возвращает `requirement_id`/`revision` +
  developer `feedback_id` + `target_agent`.
- Тесты: удалены `test_normalization_to_parser_bridge`,
  `test_normalization_requirement_reaches_parser_inbox_without_parser_write`,
  `test_extraction_requirement_uses_exchange_payload_without_reverse_storage_import`,
  `test_workspace_requirement_is_linked_to_parser_inbox`,
  `test_requirements_expose_stale_active_parser_release_without_rewrite`;
  переписаны `test_apply_dream_*`, `test_missing_capture_review_proposes_typed_extraction_requirement`,
  `test_agent_request_extraction_uses_typed_requirement_and_parser_feedback`.
- Проверки (фактически прогнано):
  - ruff parser/normalization — green;
  - import-linter parser (4 kept) / normalization (5 kept) — green;
  - `checks/check-db.ps1`: normalization **129 passed**; taxonomy **6 passed, 1 skipped**;
  - parser DB **77 passed**; parser non-DB **225 passed**; normalization non-DB
    **199 passed (129 deselected)**.

Замечание по skips: два Dream-теста парсера сначала были `skipped` из-за
`pytest.importorskip("normalization_agent")` (в venv парсера Normalization не
установлен). Убрал зависимость от импорта Normalization — теперь они реально
исполняются. Единственный оставшийся skip — taxonomy ClickHouse
(`FACTORY_TEST_CLICKHOUSE_PORT` не задан), это ожидаемо.

### Не выполнено (next)

- Единый механизм requirements в `agent_core` (D5b) — отдельный срез.
- Tier B (legacy-читатели данных и backfill-миграции) — после архивации
  диагностики.
- Обновить ссылки на `src/web` в корневом `README.md`/`AGENTS.md`.
- Решение D11b: pyright vs mypy.
- **Разобрать классификацию тестов** (D12): ClickHouse/eventlog/rust и прочие
  env-gated tests вынести в отдельную явную категорию (не тихий `skip`), чтобы
  реальный Factory Core ClickHouse и official SDK не оставались непроверенными
  внутри routine gate.

## Правила ведения

- Каждый шаг — отдельный пункт с датой, файлами и фактически выполненными
  проверками (что реально прогнано, а не «должно бы»).
- Не объявлять «готово» по тексту: только реально выполненные проверки.
