# План: единый контур генерации правил для Native, MP SIEM и будущих SIEM

Статус: WP0–WP4, WP5a onboarding/reuse и WP5c official SDK tool contour реализованы и проверены.
Полный clean-slate WP5, coordinated publication, MP import/vendor acceptance и KUMA остаются
отдельными этапами.

## 1. Цель

По RAW-строкам и evidence corpus система должна один раз исследовать событие, сохранить его
смысл в типизированном правиле и выпускать независимо проверенные артефакты для:

1. **Native** — существующих parser/normalization/taxonomy registries и собственного
   детерминированного движка;
2. **MP SIEM** — готового текста правила, который пользователь может загрузить в MP SIEM;
3. **KUMA в будущем** — только при появлении фактического потребителя, справочника и
   acceptance-среды конкретной версии KUMA.

Ближайший продуктовый результат — RuBackup 603, работающий в Native и экспортированный в
загружаемое правило MP SIEM 28.0.

Целевой сценарий:

```text
RAW / corpus
  → parser исследует извлечение
  → normalization описывает typed transformations
  → taxonomy описывает смысл события
  → общий Semantic RuleSpec + evidence
  ├── Native Backend → существующие Registry-релизы → replay в своём движке
  └── MP SIEM Backend → MP AST или agent formula.xp → official rcc/normalizer-cli → import/replay
```

## 2. Главное архитектурное решение

Свой движок, MP SIEM и KUMA не соединяются последовательно. Это **параллельные execution
backends** под общим контуром исследования, evidence и release management.

```text
                   LLM-агенты
        Parser / Normalization / Taxonomy
                         │
                         ▼
              Общий Semantic RuleSpec
       captures + transforms + смысл + evidence
                         │
          ┌──────────────┼───────────────┐
          ▼              ▼               ▼
   Native Backend   MP SIEM Backend   KUMA Backend
      сейчас           сейчас          только позже
          │              │               │
          ▼              ▼               ▼
  Native Registry    MP Rule AST      KUMA Rule AST
          │              │               │
          ▼              ▼               ▼
    Свой движок        MP SIEM           KUMA
          │              │               │
          └──────────────┴───────────────┘
                         │
          Независимый acceptance каждой цели
```

Общими являются **исследование, смысл, evidence, lineage и выпуск версий**, а не runtime и
не синтаксис правил. Свой движок не является промежуточным runtime для MP SIEM или KUMA.

## 3. Как избежать переусложнения

План не предполагает построения универсального языка всех SIEM.

Ограничения первой реализации:

- реализуются только два фактических backend: `native` и `mp_siem_28.0`;
- KUMA не получает stubs, пустых модулей, таблиц, миграций или заранее придуманного AST;
- `RuleSpec` включает только операции, необходимые текущему Native subset и первому
  MP-кейсу RuBackup;
- каталог semantic operations закрыт и расширяется только вместе с реальным потребителем,
  реализацией, evidence и тестами;
- нет автоматического «приблизительного» lowering: если backend не может сохранить смысл,
  target получает `blocked/unsupported`;
- нет второго полного runtime поверх RuleSpec: Native Backend компилирует его в уже
  существующие модели и использует текущий движок;
- существующие Registry-контуры продолжают работать. Их массовая миграция в новый формат не
  входит в первый срез.

Таким образом, общий слой оправдан двумя реальными потребителями, а не гипотетической
поддержкой всех SIEM.

## 4. Источник истины и границы артефактов

Для нового coordinated rule источником истины является связанный набор:

```text
RuleBundle
├── Semantic RuleSpec          # общий смысл и evidence
└── target variants            # производные, независимо валидируемые представления
    ├── native
    └── mp_siem_28.0
```

Target variant не редактируется молча в обход RuleSpec, если изменение затрагивает общий
смысл. Target-specific выбор полей, Enum и синтаксиса хранится в variant и не загрязняет
общий RuleSpec.

Существующие legacy Registry-релизы не считаются автоматически новыми RuleBundle. Их можно:

- оставить в текущем контуре; либо
- отдельно onboarding-нуть в RuleSpec с доказанным replay-эквивалентным результатом.

Одновременное независимое редактирование legacy release и RuleSpec для одного coordinated
rule запрещено: у правила должен быть один канонический владелец смысла.

## 5. Semantic RuleSpec

Предлагаемая минимальная концептуальная форма:

```text
SemanticRuleSpec
├── rule_id и description
├── extraction graph
│   ├── captures
│   ├── типы и описания
│   └── applicability
├── semantic transformations
│   ├── capture reference
│   ├── key-value lookup
│   ├── split / index
│   ├── scalar conversion
│   ├── IP parsing
│   └── datetime parsing
├── event semantics
│   ├── участники события
│   ├── действие / объект / результат
│   ├── продукт и категория источника
│   └── дополнительные meaningful facts
├── evidence corpus
├── lineage
└── content identity
```

Точные модели и их размещение определяются с первым потребителем. MP/KUMA-доменная семантика
не переносится в `agent_core`.

### Пример RuBackup на общем уровне

```text
captures:
  kv.user      → строка учётной записи
  kv.src       → исходная строка с адресом
  kv.eventTime → исходное время

transformations:
  account_name = string(kv.user)
  source_ip    = ip(split(kv.src, "/")[0])
  event_time   = datetime(kv.eventTime)

event:
  actor       = account
  operation   = delete
  object_kind = pool_group
  result      = success
  product     = Astra RuBackup
```

Это описание не содержит MP `KEYVALUE(...)`, `src.ip` или KUMA-specific полей. Оно фиксирует
смысл, который каждый backend обязан сохранить.

### Semantic operations — не произвольный язык

Каждая операция имеет:

- закрытое имя и typed input/output;
- формально проверяемое поведение на отсутствии значения, пустой строке и invalid input;
- positive/negative golden examples;
- lineage;
- реализации только у тех backends, где доказана эквивалентность.

Например:

```text
Semantic operation: split_and_index

Native: зарегистрированный transform
MP:     csv(...)[index]
KUMA:   добавляется только с фактическим KUMA-потребителем
```

Наличие похожей функции у двух движков само по себе эквивалентность не доказывает.

## 6. Работа трёх агентов

Для пользователя это один case и один RuleBundle. Внутри — управляемая цепочка с явными
обратными требованиями, а не свободный групповой чат.

### 6.1. Общее исследование

1. **Parser** создаёт extraction graph, capture schema и parsing evidence.
2. **Normalization** создаёт typed semantic transformations над captures, их types,
   positive/negative examples и lineage.
3. **Taxonomy** определяет смысл события и meaningful facts, не выдавая MP Enum за
   универсальную таксономию.
4. Общий RuleSpec проходит структурную валидацию и Native evidence replay.

Каждый агент сохраняет собственный bounded loop:

```text
inspect → search → обновить свою часть → preview → validate → submit
```

Модель не сохраняет и не публикует release. Это делает контроллер после независимой
валидации.

### 6.2. Target-specific работа

После общего исследования включаются выбранные targets:

- Native Backend выполняет lowering в существующие Registry definitions;
- parser/normalization используют MP tools для target-specific extraction/expressions, если
  общий смысл требует отдельного представления;
- taxonomy использует полный MP reference для MP assignments;
- при появлении KUMA аналогичный контур создаётся отдельно по её reference.

Обратные требования остаются типизированными:

```text
Taxonomy → Normalization: отсутствует typed value для нужного смысла
Normalization → Parser: отсутствует необходимый executable capture
Target Backend → владелец RuleSpec: конструкция не может быть сохранена без потерь
```

Изменение общего extraction/transformation требует повторного replay всех включённых
targets. Изменение только MP Enum не требует повторного исследования RAW, но требует MP
validation/replay.

## 7. Backend contracts

### 7.1. Native Backend

Native Backend отвечает за:

- lowering RuleSpec в существующие Parser/Normalization/Native mapping definitions;
- переиспользование существующих atoms/composites/codecs/transforms;
- публикацию через действующие release paths соответствующих пакетов;
- exact replay на текущем движке;
- сохранение связи RuleSpec identity с опубликованными release identities.

Кирпичики остаются Native-реализациями semantic operations и библиотекой знаний для reuse.
Они не обязаны быть универсальным промежуточным форматом MP/KUMA.

### 7.2. MP SIEM Backend

MP Backend владеет target-specific представлением:

```text
MpSiemRuleVariant
├── target = mp_siem_28.0
├── TEXT AST
├── MP expressions
├── MP assignments
├── MP reference content hash
├── exact MP evidence events
├── provenance к RuleSpec
└── validation/release state
```

Он отвечает за:

- MP TEXT atoms, alternatives, captures и static fields;
- `UNTIL`, `KEYVALUE`, `$kv["key"]`, `csv(...)[index]` и другой подтверждённый subset;
- MP assignments, required fields, Enum, automatic fields и category hierarchy;
- учёт direct extraction targets из `TEXT` в required/duplicate validation;
- детерминированный renderer для closed RuBackup subset;
- round-trip `AST → текст → AST` без потерь для этого subset;
- handoff agent-authored `formula.xp + MpGraphArtifact + MpValidationReport` без custom AST и без
  повторной компиляции, с проверкой identity и evidence coverage контроллером;
- typed unsupported errors;
- фактический import и differential replay в тестовом MP SIEM.

Renderer не выбирает смысл и не исправляет решения модели. Semantic lowering и target
validation выполняются до сериализации и проверяются тестами.

### 7.3. Будущий KUMA Backend

До появления требования реализации KUMA ничего не создаётся. Когда потребитель подтверждён,
backend добавляется вместе с:

- версией и полным необходимым KUMA reference;
- capability matrix;
- target AST и renderer;
- KUMA-specific mappings;
- preview/replay;
- import/execution acceptance;
- positive/negative corpus.

Общий RuleSpec при этом расширяется только если существующих semantic operations действительно
недостаточно.

## 8. RuleBundle и независимые статусы

Концептуальный выпускаемый артефакт:

```text
RuleBundle
├── rule_id
├── semantic_spec_hash
├── evidence_hash
└── targets
    ├── native
    │   ├── release identities
    │   ├── validation_status
    │   └── replay_status
    └── mp_siem_28.0
        ├── generated_rule
        ├── reference_hash
        ├── backend_version
        ├── validation_status
        └── import/replay_status
```

Статусы независимы:

```text
native:  published
mp_siem: published
kuma:    blocked — unsupported timestamp transformation
```

Ошибка одного target не должна незаметно откатывать или блокировать уже доказанный другой
target. Публикация каждого target атомарна внутри своего контура; попытка создать видимость
единой распределённой транзакции между Native, MP SIEM и KUMA в план не входит.

Повторная выдача сохранённого артефакта и deterministic replay не требуют нового
LLM-исследования.

## 9. Evidence и acceptance contract

У правила два связанных уровня ожиданий:

1. **Semantic evidence** — какие captures, typed values и факты должны быть получены из RAW.
2. **Target evidence** — exact event/artifact для каждого backend с учётом его названий,
   типов, Enum и automatic fields.

Нельзя сравнивать MP и Native просто по одинаковым именам полей. Соответствие доказывается
общими semantic expectations и отдельно зафиксированными exact target events.

Обязательные проверки:

1. Unit/contract tests каждого затронутого пакета.
2. Semantic positive/negative replay на Native.
3. Target-specific exact evidence replay.
4. Повторный прогон даёт равные event, lineage и stable errors.
5. MP whole-rule golden: variant → стабильный текст → повторный parse → тот же AST.
6. Unsupported operation, unresolved capture, wrong type, duplicate target и invalid evidence
   блокируют соответствующий candidate.
7. Live-smoke всех затронутых LLM loops после правок prompts/tools/cycle.
8. Полный прогон затронутых пакетов; БД-голодные smoke не параллелятся.
9. Новые машинные коды ошибок получают `ERROR_CATALOG`, recovery и bare-литералы в тестах.

### Доказательство загружаемости MP SIEM

```text
одинаковый RAW + context
  ├── Native semantic replay
  ├── MP preview/replay
  └── MP SIEM с загруженным сгенерированным правилом
        → semantic expectations совпадают
        → exact MP non-automatic fields совпадают с MP evidence
```

Automatic fields MP SIEM заполняет сам и сравнивает их отдельно по контракту MP. Наш mapping
не подставляет их вручную.

До фактического импорта в тестовый MP SIEM результат называется только синтаксически
провалидированным candidate, а не подтверждённым загружаемым правилом.

## 10. Первый вертикальный срез: RuBackup 603

MP-артефакт первого среза:

```text
TEXT = '{event_src.ip=IPV4|event_src.ip=IPV6|event_src.hostname=HOSTNAME}
        RuBackup: CEF:{NUMBER}|RuBackup|RuBackup|{$version=UNTIL("|")}{msgid="603"}|Pool group deleted|{NUMBER}|{$kv=KEYVALUE(" ", "=", "")}'

subject = "account"
action = "remove"
object = "resource"
status = "success"
subject.account.name = $kv["user"]
object.type = "pool group"
src.ip = csv($kv["src"], "/", "")[0]
time = $kv["eventTime"]
importance = "info"
event_src.vendor = "astra"
event_src.title = "rubackup"
event_src.category = "Backup server"
id = "PT_Astra_RuBackup_syslog_603_Pool_group_deleted"
```

Срез включает одновременно:

- общий RuleSpec с captures, typed transformations и event semantics;
- Native lowering и replay;
- MP TEXT AST и capture schema для `$version`, `$msgid`, `$kv` и extraction fields;
- MP expressions для `user`, `src` и `eventTime`;
- все constant/direct MP assignments;
- provenance между RuleSpec и обоими variants;
- positive/negative corpus;
- рендеринг единого MP-текста;
- загрузку и исполнение в тестовом MP SIEM.

Нельзя объявлять срез завершённым только по успешному `submit`, Native replay или красивому
MP-тексту.

## 11. Минимальный corpus RuBackup

- IPv4, IPv6 и hostname в первой альтернативе;
- отсутствующие `user`, `src`, `eventTime`;
- пустые KV values и дополнительные неизвестные KV keys;
- пробелы, кавычки и escaping;
- несколько `/` в `src`;
- некорректный IP после `csv(...)[0]`;
- timestamps с offset и без offset с явной timezone;
- повторные keys, если MP KEYVALUE их допускает;
- RAW, которые не должны покрываться правилом.

Для каждого варианта фиксируется semantic expectation и target-specific exact event либо
конкретный typed error. Silent defaults и подстановка текущего времени запрещены.

Особо проверяются различия Native KV/CSV codecs и MP KEYVALUE/csv: duplicate keys, пустые
значения, кавычки, escaping, разделители и граничные случаи. Похожее имя codec не является
доказательством совместимости.

## 12. Этапы реализации

### Этап 1 — минимальный RuleSpec и Native Backend

- выбрать только semantic operations, необходимые RuBackup и текущему Native subset;
- определить RuleSpec, evidence и content identity;
- реализовать Native lowering в существующие definitions без второго runtime;
- доказать exact Native replay и lineage;
- не добавлять KUMA-заготовки.

### Этап 2 — MP AST и детерминированная синтаксическая база

- зафиксировать MP subset и capability matrix для RuBackup;
- реализовать MP variant, AST renderer и round-trip parser;
- добавить typed unsupported errors;
- проверить whole-rule goldens независимо от LLM.

### Этап 3 — общие и MP tools агентов

- parser: общий extraction graph и необходимый MP TEXT;
- normalization: общие typed operations и MP expressions;
- taxonomy: общие event facts и MP assignments по полному reference;
- добавить typed requirements и whole-rule preview;
- выполнить live-smoke каждого затронутого агента.

### Этап 4 — RuleBundle и независимый контроллер

- связать RuleSpec и target identities;
- добавить независимые target validation/publication statuses;
- повторить все проверки в контроллере перед save/publish;
- выдавать пользователю Native release metadata и готовый MP-текст;
- исключить независимое редактирование canonical RuleSpec и производных variants.

### Этап 5 — RuBackup end-to-end acceptance

- прогнать полный positive/negative corpus на Native;
- выполнить MP exact replay и round-trip;
- загрузить правило в тестовый MP SIEM;
- выполнить differential replay;
- зафиксировать фактические границы поддержки и ограничения в документации.

### Этап 6 — расширение по фактическим потребителям

- добавлять новые semantic operations и MP constructs только вместе с новым правилом,
  реализацией, evidence и тестами;
- KUMA начинать отдельным вертикальным срезом после подтверждения target version, reference
  и acceptance-среды;
- не расширять RuleSpec заранее под гипотетические возможности KUMA.

## 13. Что не входит в первый срез

- универсальный expression language всех SIEM;
- реализация KUMA без фактического потребителя;
- импорт произвольных существующих MP-правил во внутренние registries;
- массовая миграция существующих Registry-релизов в RuleBundle;
- второй runtime поверх RuleSpec;
- четвёртый LLM-агент для сборки или исправления текста;
- последовательное исполнение RAW через Native → MP → KUMA;
- распределённая транзакция публикации между тремя движками;
- автоматическая публикация по уверенности модели;
- приблизительные преобразования неподдерживаемых конструкций;
- перенос MP/KUMA-доменной семантики в `agent_core`;
- объединение трёх агентов в один неструктурированный LLM-процесс.

## 14. Критерий завершения первого среза

RuBackup-срез считается завершённым, когда:

1. один Semantic RuleSpec описывает captures, typed transformations, смысл и evidence;
2. Native Backend выпускает существующие definitions и проходит exact positive/negative replay;
3. MP Backend создаёт правило из того же RuleSpec без независимого повторного исследования;
4. MP-текст детерминирован и проходит AST round-trip;
5. все MP required/Enum/type/automatic/category проверки зелёные;
6. правило успешно загружено в тестовый MP SIEM;
7. Native и MP подтверждают одни semantic expectations на всём corpus;
8. exact MP non-automatic event совпадает с MP evidence;
9. RuleBundle хранит независимые identities/statuses и полную provenance;
10. сохранённые Native/MP артефакты повторно воспроизводятся без нового LLM-запуска;
11. в репозитории нет KUMA-stubs, неиспользуемых таблиц и универсальных механизмов «на будущее».

## 15. Исполняемый план текущей итерации

Порядок выбран так, чтобы сначала получить проверяемое детерминированное ядро и только
затем подключать к нему LLM loops. Это исключает исследование моделью ещё нестабильного
контракта и лишние live-запуски.

### WP0. Baseline и фактические границы

- [x] Скачать официальный developer reference MP SIEM 28.0, включая XP, TEXT, schema,
  Enum, categories и SDK docs (`docs/mp_siem_28.0/`).
- [x] Зафиксировать существующие публичные seams Parser/Normalization/Taxonomy и место
  coordinated contour без нарушения import-linter: новый deterministic `rule_orchestration`
  поверх существующих пакетов, без четвёртого агента и без доменной семантики в `agent_core`.
- [x] Выписать минимальный RuBackup capability subset и явно unsupported конструкции
  (`docs/RUBACKUP_MP_CAPABILITY.md`).
- [x] Извлечь и применить machine-readable `mp_siem_28.0` reference из официальных schema,
  Enum и category pages с provenance; не валидировать новый variant против legacy 8.0.
- [x] Проверить, что незавершённые пользовательские документы `IMPLEMENTATION_PROMPT.md` и
  `PORTING_TASKS.md` не перезаписываются и не смешиваются с этой работой.

Результат: зафиксированные module boundaries и отсутствие параллельной работы над одними
файлами.

### WP1. Детерминированный MP subset

- [x] Реализовать typed MP AST для RuBackup: TEXT literals/captures/assignments,
  `IPV4/IPV6/HOSTNAME/NUMBER`, `UNTIL`, `KEYVALUE`, static `msgid`, XP capture/key refs,
  `csv(...)[0]`, constants и MP assignments.
- [x] Реализовать renderer `AST → formula.xp` и ограниченный parser `formula.xp → AST`.
- [x] Добавить whole-rule validation: captures, unresolved refs, duplicate targets,
  required/Enum/automatic/category/type checks через MP reference.
- [x] Добавить golden RuBackup, round-trip, stable errors и negative tests для каждой
  неподдержанной формы.

Acceptance: сохранённый AST без LLM повторно даёт байт-эквивалентный canonical formula и
тот же AST после parse; любая потеря информации блокируется typed error.

### WP2. Минимальный Semantic RuleSpec и RuleBundle

- [x] Реализовать только semantic operations, необходимые RuBackup: capture refs, KV lookup,
  split/index, IP/string/datetime values и event facts.
- [x] Связать RuleSpec с Native/MP variants, evidence, provenance и content hashes.
- [x] Добавить независимые target statuses без распределённой транзакции.
- [x] Доказать сериализацию, identity и отсутствие MP-specific полей в общем смысле.

Acceptance: один RuleSpec имеет две производные variants; изменение spec hash invalidates
устаревшие target validations; KUMA-модели и таблицы отсутствуют.

### WP3. Native Backend для RuBackup

- [x] Реализовать lowering в существующие Parser/Normalization/Taxonomy definitions через
  публичные доменные и runtime seams, без второго runtime.
- [x] Добавить только недостающие реальные transforms/codecs с positive/negative goldens и
  полной lineage; не подменять MP-семантику похожим внутренним поведением.
- [x] Прогнать positive/negative RuBackup evidence и повторный deterministic replay.

Acceptance: exact Native normalized/event results совпадают с semantic expectations, каждое
output field имеет lineage, ошибки стабильны, повтор не вызывает LLM.

### WP4. RuBackup end-to-end fixture

- [x] Собрать единый versioned fixture: RAW variants, context, semantic expectations,
  Native expected и exact MP non-automatic expected event.
- [x] Сгенерировать MP formula из того же RuleSpec, что и Native definitions.
- [x] Проверить round-trip, negative cases, release identity и воспроизведение артефактов без
  LLM.
- [x] Подготовить runner для `normalizer-cli`/MP SIEM, который явно сообщает
  `acceptance_unavailable`, если SDK/KB/тестовая среда не предоставлены.

Acceptance: внутренний срез зелёный; внешний MP acceptance честно либо выполнен, либо
обозначен как не запущенный из-за отсутствующего SDK/KB, но не как passed.

### WP5. Подключение агентов

Текущий узкий срез — **WP5a onboarding/reuse**. Он добавляет три package-local payload,
deterministic assembler и coordinated smoke, но не объявляет clean-slate generation, полный
corpus authoring, reverse requirements или coordinated publication завершёнными. Эти пункты
остаются отдельной работой WP5b+.

WP5a задачи:

- [x] Добавить explicit taxonomy reference selection с legacy 8.0 default и 28.0 runtime/search.
- [x] Добавить package-local extraction/transformation/event payloads и coordinated case gates.
- [x] Собрать canonical RuleSpec из трёх payloads в `rule_orchestration` без reverse imports.
- [x] Выполнить sequential onboarding/reuse live-smoke с тремя traces, feedback review и
  deterministic WP4 acceptance; не выдавать его за clean-slate или coordinated publication.

Общие WP5 задачи:

- [ ] После стабилизации deterministic contracts добавить agent tools для общего RuleSpec и
  MP variant, не создавая четвёртого агента.
- [ ] Сохранить существующие verdict/publication gates и добавить typed requirements между
  владельцами captures, transformations и assignments.
- [ ] Обновить собранные prompts/goldens только на уровне общих правил, без RuBackup-specific
  prompt подгонки.
- [ ] Выполнить live-smoke каждого затронутого агента и разобрать feedback.

Acceptance: submitted candidate проходит тот же deterministic WP1–WP4 acceptance, публикация
остаётся у контроллера, traces и prompt hashes сохранены.

### WP5c. Официальный SDK как общий MP-контур агентов

- [x] Создать независимый `mp_siem_sdk` вместо развития собственного XP interpreter.
- [x] Добавить `search_mp_siem_reference` и `validate_mp_formula` во все три tool surfaces.
- [x] Добавить `mp_formula` и coordinated submit gates для сохранения кандидата.
- [x] Добавить общие prompts и namespace/validation правила для parser/normalization/taxonomy.
- [x] Доказать `rcc + normalizer-cli` replay через tools всех трёх пакетов и lexical reference
  search (6/6 synthetic cases, включая MP-specific invalid-IP semantics).
- [x] Выполнить вызов `validate_mp_formula` из живого LLM loop каждого агента и проверить traces.
  `tmp/smoke_agent_tools_live.py`: parser 1, normalization 2 и taxonomy 1 вызов, все cases
  `submitted`, исходная формула сохранена точно, open feedback 0, 85 taxonomy trace events и 1 duplicate
  tool call; report — `rule_orchestration/tmp/live_agent_sdk.report.json`.
- [x] Разделить controller-owned `native|mp|coordinated`, добавить paginated `get_mp_siem_reference_page`,
  process-wide bounded caches и handoff `MpGraphArtifact + formula.xp + MpValidationReport` без custom AST.
- [x] Добавить optional injected-provider hybrid reference ranking с model/provider-scoped identity,
  document refresh и честным `lexical_fallback:<диагноз>`; live `smoke_semantic_reference.py` завершился
  с `provider_mode=hybrid` и релевантными datetime/timezone результатами.
- [x] Ограничить процессы/deadlines/output, добавить exact mismatch diffs, replay cache и trace только
  для rejected/error по умолчанию; successful normalized event не требует второго `normalizer-cli`.

Embedding provider восстановлен: normalization non-DB suite — **171 passed**, включая ранее
падавшие publication tests с реальным provider. Embeddings не отключались.

### WP6. Внешний acceptance и расширение

- [x] Получить MP SIEM SDK 28.0 и экспорт Knowledge Base (`evt-sdk 1.1.3007`, taxonomy `28.0.904`).
- [ ] Сверить `taxonomy.json`, `appendix.xp`, graph conflicts и фактическую версию reference.
- [x] Выполнить `normalizer-cli` differential replay на synthetic corpus (6/6); это не MP import.
- [ ] Выполнить импорт в тестовый MP SIEM и replay после импорта.
- [ ] Только после RuBackup расширять subset под следующий реальный источник.
- [ ] KUMA начинать отдельным требованием и вертикальным срезом, не в этой итерации.

## 16. Решение по XP: официальный SDK вместо собственного интерпретатора

Собственный узкий MP AST используется только для deterministic generation первого RuBackup и не
является полным XP parser или универсальным валидатором. Развивать его до полного XP не требуется:
для agent path используется независимый `src/mp_siem_sdk`, где `rcc` собирает graph, а
`normalizer-cli` исполняет evidence. Это предотвращает расхождение версий и semantics.

Для всех трёх агентов добавлены:

- `search_mp_siem_reference` — bounded lexical search по полной официальной документации;
- `validate_mp_formula` — typed graph/replay report через настоящий SDK;
- `mp_formula` в case-form для сохранения кандидата;
- общие system prompts с разделением ответственности: parser — TEXT/captures, normalization —
  expressions, taxonomy — assignments;
- live-smoke, который проверяет не только формулу, но и фактический вызов
  `validate_mp_formula` из каждого LLM loop.

КуMa и собственный MP XP interpreter по-прежнему не реализуются.

## 17. Текущие внешние блокеры и честные статусы

Документация MP SIEM 28.0, официальный SDK (`rcc`/`normalizer-cli`) и taxonomy/KB `28.0.904`
доступны; `rcc` собирает formula graph без ошибок, а `normalizer-cli` подтверждает 6/6 synthetic
cases. Реальные RAW-строки RuBackup и тестовый MP SIEM для import/replay после импорта не
подтверждены. Поэтому `mp_import_passed` и vendor-confirmed coverage не выставляются; SDK replay
не подменяет эти статусы.

Из официальных raw JSON/HTML страниц 28.0 извлечён candidate reference `mp_siem_28.0`:
301 fields, 311 Enum values, 311 category rows и 923 derivable documents. Canonical hash:
`46690162f81b263d3a8e3b09b63e2aa202af0a52498616eff3e9173ec4e05972`. Artifact и ограничения
зафиксированы в `taxonomy_agent/reference/mp_siem_28.0.provenance.*`; до сверки с KB он не
называется официальным executable `taxonomy.json`.

Baseline перед реализацией: `checks/check-fast.ps1` зелёный — parser 182, normalization 164,
taxonomy 73 и web 5 tests; Ruff, Pyright и import-linter без ошибок. Это исходная точка для
отделения регрессий новой работы от существующего состояния.

После добавления Native transforms `split_slash_first_v1` и `iso_datetime_v1` полный
normalization `just test` зелёный: **270 passed**, включая DB/migrations, Ruff, Pyright,
import-linter, domain docs и error catalog. Live-smoke не требовался: prompts/tools/loop не
менялись.

После WP5a live-smoke общий `checks/check-fast.ps1` зелёный: **617 tests** — parser 187,
normalization 170, taxonomy 161, rule_orchestration 94, web 5; Ruff, Pyright и import
contracts зелёные. Live parser verdict `reuse`, normalization `reuse`, taxonomy `new_mapping`;
все cases `submitted`, Native replay **6/6**, MP static validation `passed`, MP runtime replay
`pending`, external `unavailable`, open feedback **0**. Формула из agent payloads совпадает с
golden, материализация bundle повторно выполнена уже без LLM. Это onboarding/reuse, не
clean-slate и не coordinated publication.

После WP5c SDK integration общий `checks/check-fast.ps1` зелёный: **633 tests** — parser 190,
normalization 172, taxonomy 164, rule_orchestration 96, mp_siem_sdk 6, web 5; Ruff, Pyright и
import contracts зелёные. Live SDK smoke вызвал `validate_mp_formula` из каждого LLM loop,
получил три submitted cases и open feedback 0. Это по-прежнему не clean-slate generation,
coordinated publication или MP import acceptance. SDK runner захватывает `rcc` stdout/stderr через
PIPE и возвращает bounded `diagnostics`; reference search имеет AND + ranked OR fallback. Cisco
ASA 106100 formula построена живыми агентами без custom AST и прошла controller positive/negative
replay (`mp_siem_sdk/tmp/cisco_agent_formula.xp`).

`checks/check-db.ps1` также зелёный: parser **80 passed / 2 skipped**, normalization **107 passed**,
taxonomy **1 passed**. Дополнительный legacy Cisco live-smoke (`taxonomy_agent/tmp/smoke_agent.py`)
зелёный: `submitted new_mapping`, unpublished draft, active release 0, semantic/fallback checks
зелёные, open feedback 0. Он подтверждает, что изменённый общий taxonomy prompt не сломал legacy
8.0 поведение. `git diff --check` не выявил whitespace errors. Wheels для
`rule_orchestration`, `taxonomy_agent` и `mp_siem_sdk` собраны; 28.0 reference JSON/provenance,
актуальный taxonomy prompt, backend modules и SDK services включены в дистрибутивы.

Ранее после MP-bundle integration и acceptance adapter общий `checks/check-fast.ps1` был зелёным:
**592 tests** — parser 182, normalization 166, taxonomy 155, rule_orchestration 84, web 5;
Ruff, Pyright и import contracts зелёные.

Deterministic MP WP1 завершён: taxonomy `just test` — **155 passed / 1 deselected**, включая
AST round-trip и полную 28.0 validation. Semantic WP2 и Native WP3 завершены: текущий
`rule_orchestration` gate перед MP-bundle integration — **51 passed**; synthetic RuBackup
replay **6/6** exact cases, повторные lowering/replay равны, lineage проверен на всех positive
paths. Это не vendor-confirmed evidence и не MP execution proof.

## 18. Audit hardening и clean agent-authored Cisco (2026-12-19)

- Controller-owned `native|mp|coordinated` отделяет обычную работу от MP tools; SDK factories
  переиспользуют bounded compile/replay/reference caches. Official `MpGraphArtifact + formula.xp +
  MpValidationReport` передаётся в orchestration без custom AST и повторной компиляции.
- Reference search получил exact/AND/OR ranking, paginated full pages, tokenized lexical и optional
  injected-provider hybrid mode с model+provider identity, document refresh, finite/dimension checks и
  честным `lexical_fallback:<диагноз>`. Реальный provider smoke: `provider_mode=hybrid`, релевантные
  datetime/timezone pages. Parser embedding identity дополнительно включает `model_name` через migration
  `0007_semantic_embedding_model.py`; migration-only backup сохраняет дополнительные model rows при
  downgrade и восстанавливает их при повторном upgrade без потери данных.
- SDK разделяет compile/replay/compare, ограничивает deadlines/input/output, возвращает exact mismatch
  diffs и runtime trace для rejected/error. Process stdout/stderr дренируется с bounded head+tail, поэтому
  trailing `--stat` не теряется при шумном output. Successful normalized case не запускает лишний trace.
- Terminal normalization submit связан с submitted result/candidate hash/current full validation/preview,
  budget и unused-capture reasons. Unsaved candidate больше не подменяется пустым active release; attached
  vs session mismatch отклоняется до submit.
- Clean `tmp/smoke_cisco_agent_formula.py` без checkpoint/resume и supplied formula: parser `reuse`,
  normalization `new_profile`, taxonomy `new_mapping`, все cases submitted, open feedback 0. Official
  controller replay подтверждает positive и near-miss wrong-ID/truncated negatives; exact
  `time=2023-02-12T10:00:30.000Z`, `protocol=tcp`, required frame, reviewed categories и
  interface/hit-kind/hex fallback.
  Формула: `src/mp_siem_sdk/tmp/cisco_agent_formula.xp`; это не MP import/vendor acceptance. Offset
  `-10800` доказан только fixture `+03:00`; production timezone configuration остаётся обязательной.
- Live `tmp/smoke_agent_tools_live.py` на изолированном RuBackup registry: parser 1, normalization 2,
  taxonomy 1 SDK validation call, все cases submitted, supplied formula сохранена байт-в-байт,
  open feedback 0; taxonomy trace 85 events / 1 duplicate call. Это также не MP import acceptance.
- `checks/check-fast.ps1`: **682 non-DB tests** (parser 196, normalization 176, taxonomy 168,
  orchestration 100, SDK 37, web 5), Ruff/Pyright/import contracts зелёные. `checks/check-db.ps1`:
  parser **83 passed / 2 skipped**, normalization **113 passed**, taxonomy **1 passed**, включая
  lossless embedding migration round-trip и terminal-submit coverage. Wheels для SDK,
  orchestration и taxonomy собраны; новые services/prompts/reference включены в дистрибутивы.
