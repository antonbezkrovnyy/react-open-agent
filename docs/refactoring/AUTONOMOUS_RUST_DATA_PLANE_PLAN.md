# План автономного расширения Python → Rust data plane

Статус: отдельный целевой план, а не описание уже реализованных возможностей. Документ не меняет
объём `AUTONOMOUS_FACTORY_PLAN.md` и не включает Rust в существующие routine gates без отдельной
реализации и приёмки. Фактические статусы этапов обновляются только после реальных прогонов.

## 1. Цель

Построить полностью автономный контур, в котором Parser, Normalization и Taxonomy развивают как
декларативные releases, так и недостающие примитивные возможности Python/Rust executors без участия
человека:

```text
недостающая возможность
→ owning-агент фиксирует контракт и evidence
→ coding-субагент реализует Python, затем Rust
→ автоматические build/test/replay/parity gates
→ выпуск нового Rust binary и совместимого Family Bundle
→ атомарная активация либо автоматический rollback
```

Человек не выполняет review, approval, merge, deploy или rollback в штатном пути. Это не означает,
что любая задача обязана завершиться успехом: после исчерпания общего бюджета блокируется только
конкретная CapabilityCase/Family, а остальная фабрика и текущий data plane продолжают работать.

## 2. Исходный Rust baseline

Исторический контур R030 (`a6fc7f8`) уже использовал простую модель:

```text
утверждённые Python Registry revisions
→ исторический bundle.py export
→ FamilyBundle.json
→ один заранее собранный Rust binary
→ dispatch → parse → normalize → map → event
```

Сохранённый текущий crate находится в `src/rust_log_data_plane`:

- `bundle.rs` загружает декларативный `FamilyBundle`, проверяет schema/revisions и compatibility hash;
- `parser.rs` компилирует Grok и содержит built-in codecs `grok`, `cef`, `csv`, `kv`;
- `normalization.rs` содержит built-in operations и отклоняет неизвестную операцию;
- `mapping.rs` и `taxonomy.rs` исполняют декларативные mappings и taxonomy validation;
- `engine.rs` выполняет весь pipeline без LLM;
- `lib.rs` и `tests/cisco_parity.rs` описывают golden parity;
- `main.rs` предоставляет `run`, `validate`, `verify` и `route`.

Важные ограничения исходной точки:

- исторический корневой `bundle.py` был удалён при архивации старого контура в `a8f4878`;
- подключённый к актуальным Registry экспортёр в текущем дереве не обнаружен;
- текущий crate и fixtures нельзя выдавать за уже подключённый современный production pipeline;
- Rust отдельно проверяется при работе с ним и не входит в routine fast/CI по текущему решению
  владельца;
- количество тестов, corpus coverage и производительность фиксируются только по фактическим прогонам
  соответствующего этапа.

## 3. Основные решения

### 3.1. Декларативное исполнение остаётся основным путём

Агент не пишет код для каждого нового parser/profile/mapping. Если существующих codecs, transforms,
conditions и mapping operations достаточно, результатом является только новый декларативный release:

```text
ParserSpec + NormalizationSpec + MappingSpec
→ существующий Rust binary
→ replay
→ новый Family Bundle без пересборки движка
```

Новый код появляется только при отсутствии необходимой примитивной возможности executor.

### 3.2. Один Rust crate и статические built-in возможности

Первый целевой срез использует один `log-data-plane` binary. Новые codecs/operations добавляются в его
crate как built-in реализации и попадают в data plane через выпуск новой версии binary.

Не создаются:

- DLL/SO и динамическая загрузка кода;
- per-family native plugins;
- plugin ABI и hot reload;
- WASM-контур;
- отдельный верхнеуровневый Rust Builder LLM-агент;
- независимые extension releases, которые можно активировать без совместимого binary/bundle.

NetFlow/IPFIX или другой действительно необходимый binary codec рассматривается как built-in codec
движка, а не как отдельная DLL. Сетевой collector, transport и принадлежащее протоколу состояние не
передаются generated transform/parser коду без отдельного host-контракта.

### 3.3. Владелец домена сохраняет владение смыслом

| Владелец | Обычный результат | Кодовая CapabilityCase |
|---|---|---|
| Parser | Grammar, ParserSpec, captures, constraints, evidence | Новый codec или parsing primitive |
| Normalization | Fields, transforms composition, typed values, evidence | Новый transform/value conversion |
| Taxonomy | MappingSpec, conditions, value maps, taxonomy lineage | Только новый generic mapping capability |

Taxonomy не получает второй transform-контур. Если для mapping требуется новое значение, запрос
направляется Normalization через owning exchange. Обычные mappings не требуют изменений Python/Rust.

### 3.4. Вердикт и публикацию определяет код

Coding-субагент может сообщить «реализация готова», но это не verdict. Success выводится только из
фактических build/test/replay/parity/read-back результатов. LLM не активирует release собственным
текстовым решением и не может изменить locked evidence ради прохождения gates.

## 4. Когда создаётся CapabilityCase

Используется короткое различение, без отдельного исследовательского контура ради самого решения:

```text
Существующие primitives выражают Spec и replay зелёный
→ публикуется только декларативный release

Spec требует отсутствующий codec/operation/mapping primitive
→ создаётся CapabilityCase

Агент пока не нашёл рабочий Spec
→ продолжается обычный bounded research;
  отсутствие найденного Spec само по себе не доказывает необходимость нового кода

Нужны network/filesystem/collector/другие host-side возможности
→ это отдельный host capability, а не generated executor operation
```

Основанием для CapabilityCase является конкретный capability gap относительно версионированного
каталога возможностей и фактический `unsupported_*`/contract result. Бинарность RAW сама по себе не
является таким основанием. Производительность становится основанием только после benchmark корректной
декларативной реализации.

CapabilityCase содержит:

- owning domain и исходные case/research/release identities;
- требуемый primitive и версию executor API;
- входные/выходные типы, параметры, ошибки и deterministic context;
- locked positive/negative evidence с ожидаемыми результатами;
- требования к captures/residual/normalized/event в зависимости от домена;
- разрешённые dependencies и host functions;
- resource budgets;
- локальный и общий attempt budgets;
- список разрешённых для изменения файлов.

Новые публичные error codes добавляются через owning `ERROR_CATALOG` и тесты фактического emitter.

## 5. Coding-субагент как внутренний tool

### 5.1. Роль

Owning-агент не обязан сам вести длинную траекторию компиляции. Он вызывает условный tool
`implement_capability`, который запускает coding-субагента с отдельной траекторией и изолированным
worktree.

Это внутренний implementation worker, а не новый равноправный доменный агент. Он не владеет parser,
normalization или taxonomy semantics и не принимает release-решений.

### 5.2. Вход и выход

Вход одной попытки:

```text
CapabilityCase + immutable spec hash
locked golden evidence
разрешённые пути и dependencies
предыдущий компактный failure summary, если попытка не первая
attempt ID и оставшийся общий бюджет
```

Траектория попытки:

```text
зафиксированный Python contract
→ Python implementation
→ Python golden results
→ Rust built-in implementation
→ implementation tests и локальные diagnostics
→ patch/candidate на независимые gates
```

Выход:

- isolated patch/source revision;
- добавленные implementation tests;
- фактические build/test/replay reports либо diagnostics;
- typed failure category;
- attempt/trace identities.

Субагент имеет единый системный контракт для всех CapabilityCase. Vendor/RAW-specific системные
prompts и одноразовые подгонки под конкретную строку запрещены.

### 5.3. Ограничения

Coding-субагент не может:

- менять locked golden evidence или ожидаемые captures/values/events;
- менять verdict/status machine;
- выбирать собственный parser/profile/mapping identity;
- расширять разрешённые API и dependencies без новой ревизии CapabilityCase;
- публиковать или активировать release;
- получать production secrets;
- объявлять успех без внешнего runner.

Полная траектория попытки сохраняется. Родителю возвращается компактный typed result, чтобы compiler
spam и неудачные ветки не вытесняли доменный контекст.

## 6. Детерминированный builder и gates

Rust Builder — обычный изолированный CLI/worker, а не LLM. Отдельный сетевой сервис создаётся только
при фактической эксплуатационной потребности.

### 6.1. Build/test environment

- фиксированные Python/Rust toolchains и locked dependencies;
- изолированный worktree/container без production secrets;
- отсутствие сети во время build/test, кроме заранее подготовленного dependency mirror;
- CPU/memory/wall-clock limits и принудительное завершение всего worker process по timeout;
- запрет `unsafe`, `build.rs`, proc macros и произвольных dependencies для generated Rust в первом
  срезе;
- запрет generated network/fs/env/clock/random; необходимые значения передаются через typed context;
- read-only locked evidence и отдельный writable implementation workspace.

Таймаут потока не считается безопасным способом остановить нативный код. Worker изолируется и
останавливается как процесс.

### 6.2. Обязательные gates release candidate

1. Форматирование, lint/type checks и owning package tests.
2. `cargo test` и отдельные Rust checks затронутого crate.
3. Locked positive/negative CapabilityCase evidence.
4. Regression replay существующих активных bundles до активации нового global binary.
5. Differential replay Python ↔ Rust по полному публичному результату затронутого домена:
   captures/residual, normalized values/types, event/Core/modules, statuses/errors и release lineage.
6. Bundle schema/revision/hash и binary capability compatibility checks.
7. Read-back выпущенных артефактов и повторный replay по прочитанным identities.
8. Live smoke всех затронутых agent consumers, если менялись loops/prompts/core, с последующим разбором
   feedback согласно корневым правилам.

Полный regression не обязан выполняться после каждого compiler error внутри попытки, но обязателен
перед активацией кандидата. Acceptance/full-corpus прогоны не считаются выполненными без фактического
запуска.

## 7. Release identity, активация и rollback

Каждый кандидат связывает одну неизменяемую комбинацию:

```text
CapabilityCase/spec hash
Python source revision
Rust source revision и toolchain
Rust binary content hash
executor capability catalog/version
Family Bundle + compatibility hash
locked evidence и replay/parity reports
```

Family Bundle получает минимально необходимую совместимость с engine version/capability catalog, чтобы
bundle с новой операцией нельзя было активировать на старом binary. Это версия движка, а не plugin ABI.

Активация:

```text
собрать и проверить candidate
→ прочитать артефакты обратно
→ подготовить новый Registry/binary instance
→ health/evidence replay
→ атомарно переключить active release
```

До переключения прежний release обслуживает трафик. Ошибка candidate не затрагивает его. Ошибка
post-activation health check возвращает предыдущую совместимую пару binary + bundles. Редактирование
активного binary/bundle не допускается.

Обновление только декларативного bundle не пересобирает Rust binary. Обновление built-in кода выпускает
новый binary, но не требует DLL/SO или per-family загрузки.

## 8. Попытки, свежие траектории и исчерпание бюджета

Существуют два независимых ограничения:

1. **Локальный attempt budget** — исправления compiler/test diagnostics внутри одного coding-субагента.
2. **Общий CapabilityCase budget** — все coding-попытки, включая свежие субагенты. Создание новой
   траектории общий бюджет не сбрасывает.

Политика повторов зависит от факта отказа:

- compiler/test failure — ограниченные исправления в текущей попытке;
- повторная ошибочная implementation strategy — свежий субагент с компактным failure summary;
- contradiction/недостаток semantic contract — возврат owning-агенту для пересмотра CapabilityCase;
- Python ↔ Rust mismatch — реализация не принимается, evidence не изменяется;
- infrastructure failure — отдельный retryable статус, не выдаваемый за semantic failure;
- benchmark failure — сначала оптимизация общей реализации, без автоматического создания plugin-контура.

После исчерпания общего бюджета:

```text
CapabilityCase/Family → blocked с сохранёнными diagnostics/evidence
прежний data plane → продолжает работать
другие CapabilityCases и Families → продолжают исследование и обработку
```

Повторное исследование blocked case запускается только при новом основании: новые RAW/evidence,
исправленный CapabilitySpec, новая разрешённая dependency/tooling/model capability. Слепой периодический
перезапуск одной и той же неудачи запрещён.

## 9. Граница безопасности автономного native кода

Отсутствие human review означает, что машинные gates являются единственным release approval. Они должны
быть внешними по отношению к coding-субагенту и не должны управляться его текстом.

Sandbox build/test и least-privilege runtime обязательны. Generated code не получает секреты и
инфраструктурные возможности. Data plane публикуется только из проверенного isolated source revision;
builder credentials не позволяют обойти gates или изменить locked evidence.

Эти меры уменьшают риск, но не доказывают безопасность и корректность произвольного нативного кода.
Если позже потребуется защита от злонамеренного generated native кода сверх процессной изоляции и
ограниченного API, это отдельный этап архитектуры; первый срез не выдаёт static linking за sandbox.

## 10. Этапы реализации

### Этап 0. Воспроизводимый baseline и актуальный exporter

- Отдельно запустить текущие Rust tests/fixtures и зафиксировать фактические результаты.
- Сопоставить исторический `FamilyBundle` с актуальными Parser/Normalization/Taxonomy contracts.
- Восстановить exporter и golden generation против актуальных approved releases, не используя удалённые
  legacy imports.
- Доказать known bundle → Rust replay → Python parity на одном актуальном Family.
- Зафиксировать engine capability catalog/version и compatibility behavior.

### Этап 1. CapabilityCase и coding tool без release side effects

- Реализовать immutable CapabilitySpec/evidence, attempt budgets и typed diagnostics.
- Добавить isolated coding-субагента с отдельной trace/worktree и единым системным контрактом.
- Реализовать deterministic builder/test runner и запрет изменения locked evidence.
- Проверить compiler failure, test failure, свежую попытку и общий budget без публикации.

### Этап 2. Первый Normalization vertical slice

- На одной фактически необходимой новой transform пройти Python → golden → Rust → parity.
- Автоматически выпустить новый binary и совместимый bundle, активировать и выполнить read-back replay.
- Доказать отсутствие пересборки для обычной декларативной NormalizationSpec.
- Проверить parity mismatch, regression failure и rollback без участия человека.

### Этап 3. Parser codec vertical slice

- Добавить один реальный недостающий codec через ту же CapabilityCase/tooling схему.
- Доказать captures/residual/constraints parity и обычный ParserSpec без изменений кода.
- Host I/O, transport и stateful protocol context не включать автоматически; при необходимости оформить
  отдельный явный host contract до codec implementation.

### Этап 4. Taxonomy и общий regression

- Подтвердить, что новые обычные MappingSpec не вызывают coding tool и не пересобирают binary.
- Реализовывать Python/Rust mapping capability только при появлении фактического consumer; отдельный
  taxonomy code path заранее не создавать.
- Прогнать объединённый active-bundle regression и измерить стоимость полного release gate.

### Этап 5. Сквозная автономная приёмка

- Выполнить сценарии раздела 11 на сохраняемом стеке.
- Обновить документы фактическими результатами, прогонами и оставшимися ограничениями.
- Только после приёмки решать, нужен ли более быстрый deployment, worker service или иной механизм
  изоляции; DLL/SO/WASM не являются автоматическим следующим этапом.

## 11. Обязательная приёмка

1. **Declarative-only:** новый Family на существующих primitives публикуется и исполняется без изменений
   Python/Rust и без пересборки binary.
2. **Normalization capability:** owning-агент через coding-субагента создаёт Python и Rust transform;
   locked positive/negative evidence и parity зелёные; release активируется без человека.
3. **Parser capability:** новый codec проходит captures/residual/constraints replay и становится
   доступен последующим declarative ParserSpec.
4. **Taxonomy reuse:** новый mapping использует существующий executor; новый mapping primitive не
   создаётся без доказанного capability gap.
5. **No self-approval:** субагент не может изменить golden, verdict или активировать собственный patch.
6. **Failure isolation:** compiler error, parity mismatch и regression failure не затрагивают активный
   data plane и не публикуют candidate.
7. **Fresh attempts:** новый coding-субагент получает отдельную trace/worktree, но общий бюджет случая
   не сбрасывается.
8. **Attempts exhausted:** блокируется только конкретная CapabilityCase/Family; другая обработка и
   исследования продолжаются, бесконечного автоматического перезапуска нет.
9. **Atomic release/rollback:** crash или failed health check до/во время переключения оставляет либо
   восстанавливает прежнюю совместимую пару binary + bundles.
10. **Replay without LLM:** повторная обработка известных сообщений использует активный Rust release
    без Python agent loop и LLM.
11. **Contract compliance:** изменения agent loops/prompts/core сопровождаются live smoke затронутых
    потребителей и разбором feedback; публичные error codes имеют catalog/test coverage.
12. **Honest evidence:** в отчёте указаны фактически запущенные команды, corpus, число cases, mismatches,
    resource limits и незапущенные проверки.

## 12. Метрики

- доля declarative-only releases без пересборки binary;
- CapabilityCases по доменам и причинам capability gap;
- успешные releases по числу локальных и независимых попыток;
- compiler/test/parity/spec/infrastructure failure distribution;
- blocked cases и повторы только при новых основаниях;
- duration/cost coding attempts и полного release gate;
- regression coverage и parity mismatches;
- activations, rollbacks и failed health checks;
- доля known records, обработанных Rust без LLM;
- незапланированные изменения locked evidence — целевое значение ноль.

Метрики не должны стимулировать создание нового кода там, где достаточно существующих primitives.

## 13. Правила реализации

- Соблюдать AGENTS owning packages и import-linter; coding tool не обходит доменные контракты.
- Не переносить доменную семантику в общий builder или универсальный `AgentPlugin`.
- Общий механизм появляется только для повторяющейся инфраструктуры попыток/build/reports; executor
  contracts остаются доменными.
- Новые таблицы, модули, статусы и публичные коды создаются вместе с фактическим consumer этапа.
- Вердикты/status transitions и release approval выводит код, не модель.
- После изменений loops/prompts/core обязательны live smoke затронутых потребителей и feedback review.
- Не параллелить прогоны, которые сбрасывают общую тестовую БД; Rust/full acceptance не смешивать с
  такими прогонами.
- Документировать только фактически доказанное. Наличие плана, patch или сообщения субагента не равно
  работающему release.
