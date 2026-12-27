# План: единый MP SIEM SDK sidecar для Parser, Normalization и Taxonomy

Статус: **implementation in progress; transport и sidecar smoke зелёные, live/corpus не завершены**.

Согласованные решения владельца:

- текущий runtime profile — только `mp_siem_28.0`; 8.0 поддерживается в контракте, но не
  объявляется рабочим до поставки official 8.0 artifacts;
- один profile на sidecar instance; для одновременных 8.0/28.0 используются isolated instances;
- завершение MP 28.0 требует и E2E, и полного 11 mappings / 1752 official replay corpus;
- импорт в реальный MP SIEM не входит в задачу, `external_acceptance=not_run`;
- local SDK остаётся для development/tests и standalone, но Compose MP использует только sidecar;
  automatic local/remote fallback запрещён.

Документ фиксирует согласованную архитектуру после проверки официального
`PTSIEMSDK_GUI.5.2.4.1483-28.0.tar.gz`. Цель — одинаково хорошо проверить MP 28.0 у всех трёх
агентов, не дублируя Windows compatibility runtime в их образах.

## 1. Что уже доказано probe-прогонами

- Mono не подходит: `rcc.exe` и `normalizer-cli.exe` не содержат Mono-compatible CIL image.
- `rcc.exe` — Windows apphost для `Microsoft.NETCore.App 10.0.0`; его single-file bundle содержит
  50 managed files и не содержит native binaries.
- Официальный managed `rcc.dll` запускается на Microsoft .NET 10 Linux с
  `DOTNET_ReadyToRun=0` (используется IL вместо Windows ReadyToRun code).
- `normalizer-cli.exe` — native Windows x64 C++; он запускается под Wine.
- Временный Linux probe выполнил полный official pipeline: Cisco `formula.xp` → `rcc` →
  `formulas_graph.json` → `normalizer-cli` → exact normalized event. Positive case нормализован;
  timestamp, categories, severity, network fields и datafields совпали с ожиданиями.
- Это доказывает compatibility runtime только на deterministic probe. Это не MP import acceptance,
  не vendor certification и не acceptance трёх агентов.

Временные probe-образы удалены. Незавершённая сборка отдельного MP taxonomy image остановлена.
Агентские Dockerfiles возвращены к исходному виду. Remote transport, single-profile sidecar и
profile-safe reuse реализованы. `tmp/sidecar-smoke-19cc1e2b/summary.json` подтверждает direct replay,
все три agent-facing `validate_mp_formula`, 3 concurrent clients и restart с `ok=true`; полный live
Compose и 11/1752 corpus acceptance ещё впереди.

Ревью подтвердило: готового accepted набора из 11 MP formulas нет. Есть 11 reviewed Native
MappingDefinition и отдельные Cisco formula candidates с разными bytes; они не являются canonical XP.
Для first-hit candidate можно выполнить untrusted reuse после profile binding и full fresh replay,
остальные формулы создаются через обычные owning controllers. Перед authoring дополнительно нужен
inventory фактической `taxonomy_mp_xp_artifacts` БД: наличие artifacts в файлах репозитория не является
полным inventory и не заменяет read-back owning storage.

## 2. Целевая архитектура

```text
Parser ───────┐
Normalization ├── HTTP──> mp-siem-sdk sidecar
Taxonomy ─────┘             ├─ official rcc на .NET 10 Linux
                            ├─ official normalizer-cli под Wine
                            ├─ taxonomy 28.0.904 + KB
                            ├─ bounded compile/replay caches
                            └─ serialization официальных процессов
```

Границы:

- Sidecar принадлежит только `src/mp_siem_sdk`.
- Sidecar не импортирует Parser/Normalization/Taxonomy/`agent_core`, не содержит LLM, БД,
  migrations, prompts или собственный XP parser/interpreter.
- Агентские Dockerfiles остаются исходными: без Wine, .NET, SDK archive и wrappers.
- Docker socket агентам не нужен. Вызовы выполняются только через узкий HTTP API.
- Native/Factory Compose не поднимает sidecar и сохраняет прежнее поведение.
- MP включается отдельным `compose.mp.yaml`, а не установкой compatibility packages в агентов.

## 3. Единая SDK factory и конфигурация

Все production consumers уже проходят через `get_mp_siem_sdk()`:

- `parser_agent.agent.tools.validate_mp_formula`;
- `normalization_agent.agent.tools.validate_mp_formula`;
- `taxonomy_agent.agent.tools.validate_mp_formula`;
- `taxonomy_agent.services.mp_artifacts` для независимого publication replay и graph bytes.

Поэтому transport подключается в общей factory, без изменения агентских prompts/Registry/domain.

### Local mode

- `MP_SIEM_SDK_URL` отсутствует.
- `config_from_env()` возвращает существующий `MpSiemSdkConfig`.
- `get_mp_siem_sdk()` возвращает client поверх существующего локального `MpSiemSdk`.
- Текущие unit tests и запуск официальных tools непосредственно на Windows не меняются.

### Remote mode

- `MP_SIEM_SDK_URL` задан явно.
- `config_from_env()` возвращает отдельный typed `MpRemoteConfig`: logical profile и resource limits,
  без executable/KB paths на машине caller.
- `get_mp_siem_sdk()` возвращает remote client с теми же четырьмя операциями.
- Общий typed client protocol принимает соответствующий local/remote config; неправильная комбинация
  config/client даёт `mp_sdk_config_invalid`, а не случайное чтение локального пути.
- Profile выбирается явно: `MP_SIEM_SDK_PROFILE=mp_siem_8.0|mp_siem_28.0`; default между ними
  отсутствует. Один sidecar instance настраивается ровно на один profile. Для одновременной работы
  обоих создаются отдельные isolated sidecar instances. В Root Compose profile сверяется с
  `TAXONOMY_REFERENCE`, чтобы Parser/Normalization/Taxonomy и sidecar не работали с разными snapshots.
- Sidecar отображает profile в реальные пути и `MpSiemSdkConfig`. Caller-side executable paths,
  schema/appendix/lib paths и KB paths не принимаются. Profile включает official compiler/runtime,
  taxonomy/KB и их content identity; cache/environment fingerprints разделяют profiles.
- Предоставленный archive содержит official taxonomy 28.0.904. Для `mp_siem_8.0` требуется отдельно
  смонтированная совместимая official SDK/taxonomy/KB. Bundled research `reference/mp_siem_8.0.json`
  не подменяет official compiler `taxonomy.json`; совместимость общего 28.0 CLI с 8.0 не предполагается
  без official evidence. При отсутствии 8.0 artifacts profile unavailable, а не silently mapped to 28.0.
- URL и bearer token не входят в request/config/environment fingerprints и не попадают в reports.
- Поддерживающие файлы для сложных правил настраиваются на sidecar. API не разрешает читать
  произвольный server-side path и не принимает произвольную команду.

При недоступном sidecar нет fallback на local execution: это скрыло бы инфраструктурную ошибку и
могло бы запустить другой SDK environment.

## 4. HTTP-контракт

Только следующие endpoints:

```text
GET  /health/ready
POST /v1/validate
POST /v1/compile
POST /v1/replay
POST /v1/compare
```

Требования:

- Используются существующие `MpValidationReport`, `MpCompileReport`, `MpReplayReport` и
  `MpGraphArtifact`; добавляются только закрытые typed transport models.
- `validate` сохраняет one-call contract; `compile`, `replay`, `compare` остаются отдельными для
  publication и cache-aware consumers.
- Graph bytes передаются в Base64 только на transport boundary. Client восстанавливает
  `MpGraphArtifact.graph_bytes`; SHA-256, automatic fields и оба fingerprints проверяются.
- Remote `compile` обязан вернуть graph bytes: одного `model_dump()` недостаточно, поскольку поле
  намеренно excluded в обычном public dump.
- `replay` проверяет graph/config/environment identity на стороне официального local engine.
- Ошибки transport, timeout, malformed JSON/Base64 и invalid report shape возвращаются как существующие
  typed SDK errors с catalog entry/recovery и bare-literal emitter tests; не добавляется traceback
  вместо результата.
- HTTP non-200 не превращается в успешный report. Нет blind retries.
- `external_acceptance` остаётся `not_run`.
- Readiness сообщает один active profile и проверяет его manifest/official files, но не заменяет
  compile/replay smoke. Запрос другого profile возвращает typed config error. В текущей поставке
  sidecar настраивается только на 28.0; 8.0 instance появляется после official 8.0 artifacts.

## 5. Sidecar runtime и concurrency

- Один process-wide `MpSiemSdk` instance владеет bounded compile/replay caches.
- Официальные process calls сериализуются через lock: несколько агентов не должны одновременно
  изменять один Wine prefix или смешивать case workspaces.
- Каждый logical case по-прежнему получает изолированную indexed directory и ограничения
  formula/RAW/graph/output bytes, per-process timeout и overall deadline.
- Readiness не запускает тяжёлый compile на каждый healthcheck. Реальные `rcc --version`,
  `normalizer-cli --version` и полный replay доказываются отдельным smoke.
- Bearer token опционален по аналогии с остальным local runtime; loopback publish для smoke
  отделён от внутреннего Compose network. Production authn/authz/TLS/HA не заявляются.

## 6. Хранение XP и переиспользование наработок агентов

Sidecar не является владельцем итоговых формул или промежуточных authoring artifacts и не имеет БД.

### Parser

- Executable grammar/captures продолжают храниться и версионироваться в Parser Registry releases;
  существующий registry/semantic search используется до создания новых definitions.
- `parser_cases` уже сохраняет `CaseForm.mp_formula`, RAW, base release, submitted response и
  research linkage. Это authoring history, а не executable runtime rule.
- Для новых MP cases controller прикрепляет `mp_profile=mp_siem_8.0|mp_siem_28.0` из выбранной SDK
  config вместе с `mp_formula`; model-facing `set_case` не получает profile argument и не может его
  подменить. Legacy formula без profile остаётся читаемой, но не участвует в automatic reuse.
  Обязательность profile проверяется на новых write/submit/reuse paths, а не глобальным валидатором,
  который сломал бы чтение старых payload.
- Bounded search/read поверх существующих cases возвращает compact candidates по exact profile и
  parser/family scope, case/research/release lineage и formula hash. Полная formula выдаётся только
  для выбранного case, а не неограниченным списком.

### Normalization

- Normalization fields/components/transforms/lookups/profiles продолжают храниться и
  переиспользоваться через Normalization Registry releases и существующие search tools.
- `normalization_cases` уже сохраняет `CaseForm.mp_formula`, parser ID, RAW, parser/base releases,
  context и research linkage. Как и у Parser, добавляется обязательный `mp_profile` для новых cases.
- Bounded search/read работает поверх существующей case history, без duplicate registry и новых
  таблиц. Существующий `search_research` не считается доказательством profile-safe formula reuse,
  поскольку его response/search text не идентифицирует MP formula/profile.

### Taxonomy

Каноническое хранилище итогового XP остаётся существующим Taxonomy-owned PostgreSQL storage:

- база `log_runtime_mp`, таблица `taxonomy_mp_xp_artifacts`;
- exact bytes `formula.xp` и `formulas_graph.json`;
- exact typed official validation report, SHA-256 и case/research/runtime/release lineage;
  Taxonomy сама сериализует `validation.json` и ZIP, не обещая byte-identical HTTP response sidecar;
- атомарная запись mapping release и XP artifact в одной publication transaction;
- read-back и скачивание через Taxonomy/Gateway `/v1/mp-artifacts/{artifact_id}/formula.xp`,
  `/formulas_graph.json`, `/validation.json` и `/package.zip`.

### Logicore conversion contract

- `src/logicore_export` уже является read-only consumer финальных Taxonomy formulas через
  `/v1/mp-artifacts/latest-formulas`; отдельную новую интеграцию sidecar → converter не создаём.
- В `mpsiem_xp_converter` поступает только полный опубликованный XP normalization rule с
  parsing/captures, normalization transformations и taxonomy assignments. Parser/Normalization
  intermediate cases помогают собрать этот rule, но сами не являются export input.
- Source выбирает latest artifact на `(parser_id, taxonomy reference)`, сохраняет exact formula
  bytes/hash/lineage и не использует sidecar cache или случайную case history как источник.
- Export использует только публичный `mpsiem_xp_converter` normalization facade, без LLM repair,
  custom AST, post-processing VRL или второго XP source.
- Полный acceptance проверяет exact expected parser/artifact set и 11/11 latest formulas →
  11 converted rules с `failed=0`. `source_set_sha256` должен совпадать в YAML response header,
  results response header и results body; не добавляется в YAML постфактум. Paired repeat сравнивает
  YAML bytes, canonical results JSON и `converter_version`. Per-rule failure делает conversion
  readiness незавершённой, даже если HTTP export сам по контракту вернул 200. Saturn replay/Logicore
  import/runtime acceptance в этот scope не входит.

### Правила reuse

- Старая Parser/Normalization formula — только untrusted authoring candidate, не runtime release и
  не доказательство semantics для нового parser.
- Агент сначала использует active owning Registry и ищет sibling MP cases того же profile; изменяет
  только необходимые части вместо проектирования с нуля.
- Каждый reuse обязан заново пройти sidecar compile/replay на новых positive/negative evidence и
  обычные owning save/publish gates. Старый tool call/trace или cache hit не считается acceptance.
- Parser/Normalization cases не становятся вторым источником итогового XP: Taxonomy independently
  проверяет и публикует exact artifact в `taxonomy_mp_xp_artifacts`.
- Sidecar только выполняет official compile/replay и возвращает graph bytes/report контроллеру.
- ZIP является скачиваемой проекцией durable artifact, а не вторым источником истины. Каждый из
  11 parser IDs получает собственный content-identified artifact; latest formulas читаются из
  owning registry.

## 7. Packaging и Docker

Добавляется `src/mp_siem_sdk/Dockerfile`:

- packager stage получает `PTSIEMSDK_GUI.5.2.4.1483-28.0.tar.gz` через named build context;
- извлекаются официальные CLI dependencies, taxonomy/KB и managed rcc bundle;
- native binaries внутри rcc bundle отклоняются packaging gate;
- archive SHA-256 и component hashes записываются в manifest и wrapper identity;
- финальный image содержит Python API, .NET 10 Linux, Wine и извлечённые official components;
- архив в final image не копируется;
- процесс запускается под отдельным non-root user с writable Wine prefix;
- Mono не используется.

`compose.mp.yaml`:

- добавляет один sidecar service с одним active profile и его healthcheck;
- передаёт `MP_SIEM_SDK_URL`, тот же `MP_SIEM_SDK_PROFILE` и optional bearer token всем трём агентам;
- добавляет sidecar в `depends_on` Parser, Normalization и Taxonomy;
- не добавляет sidecar в Native/Factory topology;
- использует отдельный SDK data volume и не открывает обязательный внешний порт.

Запуск MP:

```powershell
docker compose -f compose.yaml -f compose.mp.yaml up -d --build --wait
```

Прежние MP stages в агентских Dockerfiles и связанные настройки удаляются полностью, а не оставляются
как второй способ запуска.

## 8. Этапы и обязательные gates

### Этап 0 — очистка отменённого подхода

- Убрать из Compose/docs/tests настройки, предполагавшие SDK внутри каждого агента.
- Сохранить только reusable archive packager и доказанные compatibility findings.
- Не трогать незакоммиченные пользовательские изменения в `agent_core` и других файлах.

Gate: агентские Dockerfiles совпадают с исходными; Native Compose config проходит.

### Этап 1 — transport и unit tests

- Реализовать local/remote client selection и закрытые transport models.
- Покрыть все четыре операции, Base64 graph round-trip, malformed responses, timeout, transport
  errors, invalid graph, config mismatch и запрет local fallback.
- Проверить, что remote caller не читает executable/KB paths и не отправляет bearer в payload.
- Проверить явный выбор 8.0/28.0, profile/reference mismatch и typed rejection 8.0 на 28.0-only
  sidecar; никакой fallback между profiles не допускается.
- Сохранить существующие cache semantics и publication flow.

Gate: `src/mp_siem_sdk` — Ruff, Pyright, все существующие и новые pytest.

### Этап 2 — profile-safe reuse Parser/Normalization cases

- Добавить `mp_profile` и валидатор совместного заполнения с `mp_formula`; старые cases остаются
  читаемыми, но без automatic reuse.
- Добавить bounded submitted-case search/read в owning services и agent-facing reuse surface:
  exact profile обязателен, compact summaries ограничены, full formula возвращается по одному case.
- Не создавать новые таблицы или второй Registry: потребители используют существующие case records.
- Проверить отсутствие cross-profile/cross-parser leakage, bounded context, exact formula hash и
  обязательный fresh sidecar replay перед публикацией.
- Проверить, что owning Parser/Normalization releases по-прежнему являются единственным executable
  runtime input, а case formula не исполняется напрямую.

Gate: unit/DB tests для search/reuse, storage read-back и отказ stale/unscoped/wrong-profile reuse.

### Этап 3 — deterministic sidecar smoke

Под non-root в реальном sidecar image:

- `rcc --version` и `normalizer-cli --version`;
- official compile сохранённой Cisco formula;
- exact positive replay;
- wrong message ID и truncated RAW → rejected;
- повторный compile/replay и cache behavior;
- несколько параллельных clients для проверки process serialization;
- read-back manifest hashes и отсутствие archive в final image;
- повторный запуск с `mp_siem_28.0` и отклонение `mp_siem_8.0` до поставки official 8.0 artifacts.
  Отдельный 8.0 compile/replay обязателен после их появления и до заявления 8.0 sidecar support.

Gate: graph/replay green, exact event, ожидаемые rejected cases, новый append-only report.

### Этап 4 — отдельный smoke каждого агента

Через реальный agent-facing `validate_mp_formula`, а не только прямой HTTP call:

1. Parser → sidecar;
2. Normalization → sidecar;
3. Taxonomy → sidecar.

Для каждого проверяются graph/replay, exact positive, negative evidence, typed errors и отсутствие
локального SDK fallback. Sidecar остаётся одним процессом/контейнером для всех трёх проверок.

### Этап 5 — полный MP Compose acceptance

На run-specific Compose project/volumes, без сброса пользовательских Registry:

- пустые Parser/Normalization/Taxonomy registries;
- live `Parser → Normalization → Taxonomy` на Cisco fixture;
- releases всех агентов и exact normalized/event results;
- независимый official validation с positive/negative evidence;
- `mp_artifact` и совпадение formula/graph SHA-256;
- скачивание `formula.xp`, `formulas_graph.json`, `validation.json` и `package.zip` через Gateway;
- replay с `authoring=never` без LLM;
- повтор после restart с тем же artifact и exact event;
- traces/analysis по `runtime_run_id`;
- open feedback **0** у всех трёх агентов.

Любой failed gate останавливает acceptance; нет fallback на Native mapping-only или локальный SDK.

### Этап 6 — полный MP 28.0 corpus acceptance

После успешного E2E, а не вместо него:

- сначала inventory owning БД и gated authoring всех недостающих formulas; готовых accepted 11 XP
  заранее не предполагается. Все 11 Cisco parser IDs получают актуальные mapping + formula + durable
  artifacts; sibling reuse того же profile проходит fresh replay;
- до replay замораживаются exact expected parser IDs, parser/normalization/taxonomy releases и один
  durable artifact на parser ID с formula/graph/config/environment identities. На время corpus и
  paired Logicore export новый authoring/publication запрещён;
- каждый artifact проходит single-rule Logicore conversion preflight, затем 11/11 preflight до
  дорогого replay. Изменение formula создаёт новый artifact identity и обнуляет прежний coverage;
- expected events строятся независимо от official actual через существующий Native observation/
  mapping path и canonical DateTime conversion. Actual official event никогда не подставляется в
  expected;
- каждый artifact компилируется один раз через remote `compile_formula`. Все его RAW делятся на
  bounded chunks с учётом `max_cases`, aggregate bytes и HTTP limits; каждый chunk проходит отдельные
  `replay` и `compare`. Один гигантский `validate()` и агрегированный `ok` не засчитываются;
- для каждой из 1752 rows сохраняются parser/replay line/RAW SHA, artifact/formula/graph IDs,
  case ID, status, expected/actual non-automatic event, field diffs и stable errors. Необходимы
  `compiled_artifacts=11`, `requested=observed=compared=exact=1752`, `failed=0`, exact case ID set,
  отсутствие duplicates и per-parser counts из bundle;
- Pass A выполняется на fresh sidecar/cold caches: все official process outcomes получены заново.
  Pass B повторяет `compare` и требует идентичный canonical row hash; warm cache допустим только при
  полном per-row read-back и никогда не заменяет coverage. Timings, durations, cache flags и
  временные paths в canonical hash не входят;
- parser-owned negative evidence, near-miss message ID и truncated RAW проверяются отдельным
  negative counter через `compare`; 1752 относится только к positive corpus;
- bounded append-only checkpoint пишется после каждого chunk с corpus/artifact/graph/config identity
  и chunk range. Неполный checkpoint не засчитывается как coverage;
- corpus/release/artifact hashes и open feedback фиксируются в append-only report;
- `/v1/mp-artifacts/latest-formulas` отдаёт exact expected set из 11 актуальных полных XP только
  `mp_siem_28.0`. Logicore Export выдаёт `total=11`, `succeeded=11`, `failed=0`, 11 distinct artifact
  UUID, одинаковый `converter_version` и `source_set_sha256` в YAML header + results header/body;
  paired repeat даёт идентичные YAML bytes и canonical results JSON;
- static mapping без XP не засчитывается как MP coverage.

До 1752/1752 exact non-automatic official replay и повторного детерминированного прохода задача не
считается завершённой на уровне подтверждённого Native corpus. Automatic official metadata сравнивается
отдельно и не смешивается с заявлением exact non-automatic event equality.

### Этап 7 — регрессия и документация

- Native/Factory Compose config и container tests.
- Проверка, что агентские images не содержат Wine/.NET/SDK archive.
- Полный `mp_siem_sdk just test`; checks всех затронутых пакетов; root fast gate.
- `checks/smoke-logicore-export.py` после изменений source contract/Compose и полные
  `logicore_export`/`mpsiem_xp_converter` checks при изменении их integration.
- Live-smoke после любых изменений loops/prompts — отдельный обязательный gate по правилам монорепо.
- `git diff --check`, обновление RUNTIME/README/AGENTS только по фактически пройденным гарантиям.

## 9. Границы итогового заявления

- Успешный official replay не является MP import acceptance или vendor-confirmed coverage.
- Wine compatibility не является vendor-supported certification.
- Один Cisco end-to-end не эквивалентен полному Native corpus acceptance 1752/1752; полный corpus
  является обязательным этапом 6 данной задачи, а не опциональным продолжением.
- MP import в реальный SIEM не входит в согласованный scope.
- До прохождения этапов 3–6 статус остаётся `implementation/probe`, а не `MP verified`.

## 10. Вопросы ревьюеру

1. Не нарушает ли предложенный local/remote config protocol существующие типы, publication replay или
   cache identity?
2. Не остаётся ли скрытых consumers кроме четырёх перечисленных production call sites?
3. Достаточно ли transport сохраняет graph bytes, automatic fields и config/environment fingerprints?
4. Нет ли способа передать произвольный server-side path, секрет или небезопасную команду через API?
5. Какие ещё обязательные negative/concurrency/restart gates нужны до полного live Compose run?
6. Согласован один profile на sidecar instance. Есть ли в текущем corpus/tooling готовые 11 MP
   formulas или их придётся создать через gated authoring, и как лучше организовать 1752 official
   replay без нарушения resource budgets и без ложного зачёта cache hits как полного coverage?
7. Достаточно ли существующих `parser_cases`/`normalization_cases` для bounded profile-safe reuse,
   и где лучше разместить `mp_profile`, чтобы старые cases читались без destructive migration?
8. Подтверждает ли существующий Logicore Export source contract все поля, необходимые для
   детерминированной конвертации 11/11, без добавления второго formula store?
