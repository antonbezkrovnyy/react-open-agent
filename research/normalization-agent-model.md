# Агент нормализации: модель сущностей и контур работы

Статус: концепция и реализованный vertical slice Parser → Normalizer для двух Solaris sshd parser. Фактические отличия и границы реализации описаны в разделе «Реализованный vertical slice» ниже. Связанный документ: `registry-consolidation-sleep-mode.md`.

## Цель и границы

Нормализация строится поверх готового ParserDefinition и не меняет его grammar. Parser описывает синтаксис и извлекает captures; нормализация добавляет смысловые поля, преобразует значения и документирует их происхождение.

Общей канонической схемы на старте нет. Модель может предлагать новые поля, но каждое поле обязано иметь имя, тип, текстовое описание, источник и Evidence. Не переименовывать capture только ради нового имени: если `username` уже понятно, его можно оставить.

Вход:

```text
raw + parser_id + captures + components/trace + Evidence + явный контекст
```

Результат:

```text
normalized fields + lineage + оставшиеся captures
```

Исходные RAW и captures не удаляются. Runtime работает детерминированно, без LLM.

## Почему captures недостаточно

Нормализация добавляет знания из литералов и известной структуры, а не только переставляет captures.

Пример:

```text
Accepted publickey for deploy from 198.51.100.24 port 54122 ssh2
```

Из него можно получить:

```yaml
outcome: success       # из Accepted
auth_method: publickey # из publickey
protocol: ssh          # из ssh2
protocol_version: "2"  # из ssh2
```

`sshd` в текущем parser уже приходит как `program=sshd` и может дополнительно маппиться в `service_name`.

Нельзя глобально трактовать `Accepted` как `success`: правило применяется только внутри доказанной parser-ветки или Composite. Не нужно добавлять искусственные captures в grammar ради этих фактов.

## Базовые сущности

### 1. FieldDefinition

Переиспользуемое поле-словарь, а не обязательная глобальная схема:

```yaml
name: outcome
description: "Результат операции аутентификации."
type: string
value_set: auth_outcome
```

Поле описывает смысл, тип, примеры и допустимые значения. Источник в него не зашит.

### 2. ValueSet / SemanticValue

Список допустимых статических/enum значений:

```yaml
name: auth_outcome
values:
  - value: success
    description: "Операция принята сервером."
  - value: failure
    description: "Операция отклонена сервером."
  - value: unknown
    description: "Результат невозможно установить по событию."
```

Literal в parser — лексическое значение RAW (`Accepted`, `Failed`). SemanticValue — значение результата (`success`, `failure`). Смешивать их нельзя. Текущий parser-quality `not_in_raw` нельзя механически применять к нормализованным значениям: производные поля законно могут отсутствовать в RAW.

### 3. LookupDefinition

Конечный словарь соответствий:

```yaml
name: auth_result_words
entries:
  Accepted: success
  Failed: failure
on_unknown: error
```

`on_unknown` обязателен: `error`, `unknown` или `passthrough`. Это исключает молчаливые догадки при новом слове. Lookup подходит для слов, кодов, протоколов и известных действий.

### 4. TransformDefinition

Computed — зарегистрированная чистая операция с контрактом, а не произвольный код модели:

```yaml
name: split_ssh_version
input: string
output:
  protocol: string
  protocol_version: string
implementation: ssh_version_v1
examples:
  "ssh2": {protocol: ssh, protocol_version: "2"}
```

Другие преобразования: string→integer/boolean, удаление `SHA256:`, base64 decode, объединение host/port, timestamp normalization. Новая реализация требует кодовых тестов и примеров.

### 5. NormalizationContext

Контекст не прячется внутрь вычисления:

```yaml
reference_time: "2026-12-04T12:00:00Z"
timezone: "Europe/Moscow"
```

Для timestamp без года нужны явные `reference_time`, timezone и rollover policy. Нельзя молча подставлять текущий год. Аналогично для host metadata, platform и tenant-specific словарей. При недостатке контекста результат остаётся частичным или получает явную неопределённость.

### 6. MappingRule

Связь поля с источником:

```yaml
field: outcome
kind: lookup
source: $.event
lookup: auth_result_words
```

Виды правил:

- `capture` — прямой capture/JSON Pointer;
- `constant` — фиксированное SemanticValue;
- `lookup` — словарь;
- `computed` — TransformDefinition;
- `parser` — программа и метаданные ветки.

У правила есть условия применения и детерминированный приоритет/конфликт policy.

### 7. NormalizationProfile

Набор правил для конкретного parser и его нормализационные Evidence. Первоначально предполагался общий release с parser; в реализации принято более строгое разделение: самостоятельный Normalization Registry со своими releases/drafts и явной ссылкой профиля на `parser_id + parser_release`.

### 8. Provenance / lineage

Обязательная часть каждого результата:

```yaml
field: outcome
value: success
source_kind: constant
rule: accepted_publickey_outcome
evidence: "Accepted publickey"
```

Для computed сохраняются Transform, входные значения и Context. Для lookup — словарь и найденный ключ. Ни одно новое значение не появляется без правила, описания и происхождения.

### 9. NormalizationEvidence

Нужно больше, чем `raw + expected captures`:

```yaml
raw: ...
context:
  reference_time: ...
expected:
  outcome: success
  timestamp: ...
lineage_required: true
```

Проверяются источник, значение, тип, required/allowed fields, отсутствие случайных фактов на других parser и полный replay без модели. Повторная нормализация результата обязана быть идемпотентной.

## Цикл агента нормализации

Используется знакомый ReAct-контур, но с узкими tools и scoped context:

1. `inspect_parser` — только нужный parser, Layers, компоненты и примеры.
2. `execute_parser` — фактические captures.
3. `search_fields` — поиск существующего FieldDefinition по имени, описанию и примерам.
4. Предложение direct mapping, constant, lookup или computed.
5. `upsert_field` / `upsert_mapping` — только рабочая копия.
6. `preview_normalization` — результат и lineage.
7. Проверка положительных, отрицательных и противоречивых примеров.
8. `save_draft`, validation и publish по существующим gates.

Stop condition: все созданные поля описаны, имеют доказанный источник и проходят Evidence; нет конфликтов и неожиданной потери captures. Не требовать маппинга каждого capture ради количества.

Важны узкий inspect, кеширование одинаковых результатов и запрет повторных дорогих операций. Опыт Solaris показал высокую стоимость широкого контекста; новый агент не должен повторять её.

## UI

В редакторе после успешного parser preview появляется «Нормализация»:

- captures слева, normalized fields справа;
- источник, описание и lineage каждого поля;
- пометки `capture`, `constant`, `lookup`, `computed`, `parser`;
- «Предложить маппинг» вызывает агента;
- изменения сначала локальные, с diff и preview;
- сохранение через существующий draft lifecycle.

Field Registry получает список, поиск и usage, аналогичные компонентам. Русские и английские описания могут сосуществовать; технические имена и grammar не меняются при переводе.

## Обратная связь в Parser и Dream

Нормализация обнаруживает смысловые проблемы, но не правит parser напрямую. Она создаёт структурированный Feedback:

- `missing_capture`;
- `ambiguous_semantics`;
- `wrong_type`;
- `overbroad_component`;
- `name_drift`;
- `missing_context`;
- `evidence_gap`.

Сигнал содержит source=normalization, parser/field references, evidence, наблюдение, proposed action, confidence и blocking. Существующий Feedback можно использовать как транспорт, добавив типизированные ссылки.

Dream группирует повторения и решает, что менять: grammar, parser ID/описание, FieldDefinition, MappingRule, Transform/Lookup, документацию или ничего. Например, отсутствие отдельных captures `Accepted`/`Failed` не требует изменения parser, если нормализация выводит outcome доказанным lookup.

Изменения проходят draft и replay **parser + normalization**. Сигнал может быть закрыт как `accepted_no_change`; одинаковые сигналы не должны создавать бесконечные drafts. Публикация только после gates и человеческого review.

Контур:

```text
Parser → captures
       → Normalization
       → findings/Feedback
       → Dream consolidation
       → draft
       → parser + normalization replay
       → новый release
```

## Dream для самого агента нормализации

Dream нужен не только Parser Registry, но и самому слою нормализации. Консолидировать нужно два разных контура.

### Знания нормализации

- синонимы и дубли FieldDefinition;
- пересекающиеся ValueSet и конфликтующие SemanticValue;
- одинаковые или расходящиеся Lookup;
- дубли Transform и несовместимые input/output контракты;
- избыточные, противоречивые или недостижимые MappingRule;
- неиспользуемые поля и профили;
- устаревшие ссылки после изменения parser;
- неявные Context assumptions, которые стоит сделать явными;
- описания и их русская локализация.

Цель — меньше сущностей и правил при той же или лучшей семантической покрываемости, а не максимальное удаление.

### Работа самого агента

Dream анализирует операционные следы:

- calls/tokens/duration по фазам и observations;
- повторные inspect, web_search, preview и failed operations;
- повторные failed drafts и причины validation;
- слишком широкие контексты и лишние чтения Registry;
- долю reuse существующих FieldDefinition против новых полей;
- ошибки provider, deadline и recovery;
- качество ответов и количество ручных исправлений.

Из этого он предлагает узкие tool contracts, кеши, stop rules, checkpoint/recovery, более удачные prompts и порядок операций. Изменение кода или prompt — отдельный draft/change с review, а не самоперезапись агента.

### Capability Feedback

Если агенту не хватает возможности выполнить задачу корректно, он оставляет структурированный Feedback вместо дорогого обхода или импровизации:

- `missing_tool` — нужной операции нет;
- `overbroad_tool` — инструмент возвращает слишком много данных или не позволяет ограничить область;
- `unclear_tool_contract` — непонятны аргументы, ошибки или side effects;
- `missing_context` — нет reference time, metadata или другого необходимого входа;
- `missing_evidence` — невозможно доказать значение или преобразование;
- `unsupported_transform` — нужной чистой операции нет в реестре;
- `validation_loop` — одинаковые ошибки повторяются без новой информации.

Сигнал содержит цель, фактическую попытку, tool name, ошибку, trace/evidence, предполагаемый минимальный контракт и оценку блокируемости. Например: «нужен список consumers компонента», «нужен preview только одного MappingRule», «нужен reference_time для timestamp».

Dream группирует такие сигналы и предлагает новый узкий tool, изменение существующего контракта, документацию, дополнительный Context или `accepted_no_change`. Новый tool не создаётся динамически моделью: он реализуется кодом, получает тесты и проходит review. До этого агент обязан остановиться по понятной причине, а не вызывать произвольный код.

Это тот же общий контур `Feedback → Dream → draft/change → tests/replay → publish`, что и для знаний. Он применим и к parser, и к normalization, и к самим агентам.

### Acceptance

Любая консолидация знаний проходит parser + normalization replay, сравнение normalized values, типов и lineage, проверку идемпотентности и publication gates. Операционные предложения дополнительно сравниваются по стоимости и ошибкам на одном и том же наборе observations. Разрешён результат `accepted_no_change`; Dream не обязан создавать изменение при отсутствии доказанной пользы.

## Замыкание цепи через Mapping Agent

Последующий Mapping Agent встаёт на те же рельсы: локальная рабочая копия, узкие tools, preview, Evidence, draft, validation, replay, Dream и Capability Feedback. Он не обязан предполагать одну глобальную схему; mapping profiles могут описывать конкретные целевые представления и форматы.

Mapping Agent проверяет, можно ли нормализованный результат представить в нужном mapping без потери смысла. Он возвращает нормализатору типизированные сигналы:

- `missing_normalized_field` — нужного поля ещё нет;
- `incompatible_type` — значение невозможно безопасно представить в целевом типе;
- `ambiguous_field_meaning` — одно поле неоднозначно для mapping;
- `missing_lineage` — нельзя доказать происхождение значения;
- `unsupported_target` — целевая форма не поддерживается текущим контрактом;
- `lossy_mapping` — mapping отбрасывает или искажает значение;
- `mapping_context_missing` — не хватает target metadata или Context.

Сигналы идут нормализатору, а при необходимости дальше — parser. Ни один слой не правит соседа напрямую. Общий Dream выбирает место изменения: FieldDefinition, Transform, Lookup, NormalizationProfile, MappingProfile, parser или документацию.

Нужно различать три направления:

```text
Runtime:   Parser → Normalizer → Mapper
Feedback:  Mapper → Normalizer → Parser
Dream:     Mapper sleep → Normalizer sleep → Parser sleep
```

Mapper первым приводит в порядок свои mapping profiles, потому что именно downstream задаёт требования к представлению результата. Затем Normalizer использует актуализированные требования Mapper, а Parser последним учитывает уже консолидированные потребности обоих последующих слоёв. Dream в обратном runtime порядке не означает применение несогласованных изменений: после всех трёх фаз выполняется один согласованный replay всей цепи.

Изменения публикуются согласованно, чтобы parser, normalization и mapping не оказались на несовместимых версиях. Replay проверяет всю цепь, а не каждый слой изолированно. Обязательны cycle detection, дедупликация сигналов по root cause, `accepted_no_change` и запрет бесконечных взаимных правок. Итоговая цель — стабильный результат при повторном прогоне всей цепи без модели.

## Первый acceptance-срез

Только `solaris.sshd.accepted_publickey`:

- прямые `username`, `source_ip`, `source_port`;
- `service_name=sshd`;
- `outcome=success`, `auth_method=publickey`;
- `protocol=ssh`, `protocol_version=2`;
- описание и lineage каждого поля;
- исходный parser replay остаётся 66/66;
- normalized Evidence проходит;
- runtime без модели.

Затем добавить `failed_password` и проверить reuse FieldDefinition и отличие `outcome=failure`. До принятия этого среза не расширять агента на весь corpus.

## Порядок реализации

1. Контракты FieldDefinition, ValueSet, Lookup, Transform, MappingRule, Profile, Provenance и Evidence.
2. Детерминированный runtime и тесты конфликтов/контекста/идемпотентности.
3. Один parser end-to-end.
4. Tools агента и локальная рабочая копия.
5. UI normalization и Field Registry.
6. Второй parser и reuse.
7. Feedback → Dream → согласованный replay.
8. Расширение corpus только после доказанной ценности и приемлемой стоимости.


## Реализованный vertical slice

Реализация отделена от parser-агента и parser-only `FieldSpec`:

- `normalization_schemas.py` — `FieldDefinition`, `ValueSet`/`SemanticValue`, `LookupDefinition`, `TransformDefinition`, `NormalizationComponent`/`ComponentBinding`, `NormalizationContext`, `MappingRule`, `NormalizationProfile`, `NormalizationEvidence`, `Provenance` и `NormalizationResult`;
- `normalization_transforms.py` — закрытый реестр чистых реализаций `to_integer_v1`, `bsd_timestamp_no_year_v1`; произвольный Python не исполняется. Разлагающая `ssh_version_v1` удалена из реестра, чтобы Normalizer не мог обойти Parser boundary;
- `normalization_runtime.py` — JSON Pointer, все пять source kinds, типы и ValueSet, required/allowed fields, conditions, priority/conflict policies, unused captures и lineage;
- `normalization_agent.py` — отдельный ReAct-агент со scoped tools, локальной work и обязательным post-preview;
- `normalization_workbench.py` — inspect одного parser, exact/semantic Field Registry search, preview, validation и существующие save/publish gates.

`RegistrySnapshot` parser и `NormalizationSnapshot` являются независимыми моделями с разными content hash и версиями. Normalization Registry хранит `normalization_fields`, `value_sets`, `lookups`, `transforms` и `normalization_profiles` в собственных таблицах `normalization_metadata`, `normalization_releases` и `normalization_drafts`. Каждый профиль содержит `parser_id + parser_release + parser_schema_version`; runtime и publish отклоняют `parser_release_mismatch`, `parser_schema_version_required`, `parser_schema_version_mismatch` и `stale_parser_release`. Schema hash вычисляется из versioned ParserOutputContract, а Dream создаёт отдельный read-only кандидат `stale_parser_schema` без автоматического re-pin. Два профиля с одним `parser_id` запрещены: runtime и publish validation возвращают `duplicate_normalization_profile` вместо выбора первого. Parser collections, grammar, captures, parser-only quality `not_in_raw`, parser content hash и parser releases не изменяются. `validate_snapshot` остаётся parser-only; `validate_normalization` и normalization release gates выполняются отдельно.

### Доказанный parser context и идемпотентность

`normalize` всегда детерминированно исполняет указанный parser на RAW. Если captures или trace переданы извне, они должны совпасть с фактическим результатом рекурсивно и с точными типами; Python `True == 1` не считается совпадением. Иначе возвращаются `captures_parser_mismatch` или `parser_trace_mismatch`. Поэтому профиль нельзя применить к другой parser-ветке путём подмены captures. После ужесточения границы Normalizer вообще не читает RAW: computed Transform принимает только capture JSON Pointer, а `$raw` отклоняется схемой MappingRule. Тот же обязательный `$.…`/`$` contract применяется к NormalizationCondition.source, поэтому условие не может интерпретировать невалидный source как весь captures object. Parser metadata ограничен механическим allowlist `parser_id`, `family`, `parser_release`; `layers`, `required_fields`, `description` и `$raw` отклоняются схемой, поэтому грамматику нельзя протащить в normalized result через metadata.

Результат сохраняет RAW, исходные captures и parser trace. `renormalize` повторяет нормализацию с сохранённым явным Context и возвращает равный `NormalizationResult`, не накапливая поля или lineage. JSON constants и lookup values копируются перед выдачей, поэтому мутация результата вызывающим кодом не изменяет профиль или следующий replay. Неиспользованные captures возвращаются отдельно и не считаются ошибкой. Учёт идёт по полному JSON Pointer: при mapping `$.event/payload` соседний `event.code` сохраняется в unused. Для pointer внутрь list используется консервативное сохранение всего list, чтобы соседние элементы не терялись.

`NormalizationEvidence.exact=true` по умолчанию запрещает неожиданные normalized facts. Каждое mapped field должно встретиться в expected хотя бы одного positive Evidence. SemanticValue не проверяется parser-only правилом `not_in_raw`.

### Context и Transform

Каждый Provenance дополнительно содержит `input_type`, `output_type` и `coercion=coerce_type`; UI показывает их отдельной строкой рядом с source/normalized values, поэтому приведение типов видно без чтения runtime-кода.

Timestamp без года реализован как `bsd_timestamp_no_year_v1`. Он требует timezone-aware `reference_time` и IANA `timezone`; текущее время не читается. `timestamp_rollover=past|future|nearest` выбирает год относительно reference time. Отсутствие Context возвращает `missing_context:reference_time` или `missing_context:timezone` и не создаёт normalized timestamp.

Для Cisco BSD timestamp с явным годом зарегистрирован отдельный `bsd_timestamp_with_year_v1`: он требует только IANA `timezone`, валидирует календарную дату через `datetime` и выдаёт ISO-8601 с offset. `reference_time` и текущее время не используются.

Для SSH Parser release 51 синтаксически разбирает токен: Composite `SSH_PROTOCOL` сохраняет `protocol_token=ssh2` и извлекает `protocol_revision=2`. Normalizer не разбирает токен: lookup `ssh_protocol` отображает `ssh2 → ssh`, а direct capture `protocol_revision` даёт integer `protocol_version=2`. Старый Transform `ssh_version_v1` удалён из закрытого реестра: разложение токена относится к Parser, а Normalizer может получить только semantic protocol через lookup.

### Solaris acceptance

`fixtures/normalization/solaris_release.json` — неизменённая test-fixture release 50. `examples/solaris_normalization.py` детерминированно создаёт parser release 51 с новым синтаксическим protocol capture и отдельный NormalizationSnapshot. Accepted и failed используют одни восемь `FieldDefinition` с русскими описаниями. Регрессия проверяет все прежние captures и новые protocol_token/protocol_revision. После локализации localization-кандидатов нет; Dream дополнительно находит общие accepted/failed rules и предлагает `component_candidate` для review.

- `solaris.sshd.accepted_publickey`: direct username/source IP/source port/service, `outcome=success`, `auth_method=publickey`, `protocol=ssh`, `protocol_version=2` (integer); два positive Evidence;
- `solaris.sshd.failed_password`: те же определения, `outcome=failure`, `auth_method=password`; два positive Evidence и отсутствие success/publickey;
- объединённый release gate проходит; исходный parser replay подтверждён 66/66 с теми же captures и без модели;
- parser snapshot содержит 64 сохранённых positive Evidence, поэтому `validate_snapshot.evidence=64`, а replay corpus отдельно равен 66/66; эти числа не смешиваются.

### Agent, Feedback и UI

Agent получает `inspect_parser`, `execute_parser`, `search_fields`, локальные `upsert_field`, `upsert_lookup`, `upsert_transform`, `upsert_profile`, `upsert_mapping`, `preview_normalization`, `validate_draft`, `request_extraction` и `report_capability_feedback`. Save/publish появляются только при явных разрешениях вызывающей стороны; publish ограничен draft, созданным той же сессией, и повторяет существующий release gate. UI предоставляет агенту только чтение и локальные изменения, без save/publish.

Capability Feedback поддерживает `missing_tool`, `overbroad_tool`, `unclear_tool_contract`, `missing_context`, `missing_evidence`, `unsupported_transform`, `validation_loop` и записывается в существующий Feedback/Dream transport. Код и tools динамически не меняются.

Добавлены `POST /api/normalization/preview`, `POST /api/normalization/suggest`, `GET /api/normalization/fields` и самостоятельные `/api/normalization/drafts/*`. Отдельная страница «Нормализация» использует готовый ParserDefinition только как read-only источник captures и Evidence и показывает normalized values, описание, тип, источник, lineage и unused captures. Parser editor не содержит normalization state или payload. Context вводится явно. Save/diff/validate/publish выполняются только в Normalization Registry и не меняют parser releases. Field Registry показывает список, exact/semantic/hybrid поиск и parser usage.

### Ограничения среза

Mapper не реализован. Runtime и будущая консолидация сохраняют порядок Runtime `Parser → Normalizer → Mapper`, Feedback `Mapper → Normalizer → Parser`, Dream `Mapper → Normalizer → Parser`.

Пока нет общей канонической схемы, автоматической генерации новых Transform implementations, автономной публикации и обязательного mapping каждого capture. Field Registry semantic/hybrid search реализован локальным lexical scoring и не создаёт embeddings; normalization runtime/replay не вызывает LLM или embedding provider. Расширение на остальные parser families требует отдельных Evidence и оценки стоимости. Исторические profiles, всё ещё использующие удалённую `ssh_version_v1`, должны быть явно переписаны через Parser `protocol_revision` + Normalizer lookup и заново опубликованы; автоматической миграции нет.


## Переиспользуемые NormalizationComponent

`NormalizationComponent` — составной блок с описанием, typed абстрактными inputs и MappingRule templates. `ComponentBinding` в NormalizationProfile связывает inputs с реальными capture JSON Pointers и фиксирует `component_hash`. Runtime детерминированно разворачивает блок в `BoundMappingRule`; Provenance сохраняет component и component_instance. Набор inputs, ссылки и hashes проверяются до Evidence и publish. Профиль по-прежнему содержит Evidence для результата и может сочетать прямые rules и несколько блоков. Это не глобальная обязательная схема.

Agent получает `search_components` и `upsert_component`; перед дублированием группы rules системный prompt требует поиск блока. Dream добавляет `component_candidate` для повторяющихся групп, а также duplicate/unused/stale component candidates. Изменения остаются read-only до обычного normalization draft/review. UI Field Registry показывает inputs, output fields, hash и parser usage.


## Независимые Dream и Feedback

Parser и Normalizer имеют разные продуктовые зоны в навигации. Parser сохраняет свой `DREAM-*` report, а Normalization Registry использует `NDREAM-*` и не включает в анализ parser components или grammar.

`normalization_dream.py` формирует read-only кандидаты по:

- одинаковым и неиспользуемым FieldDefinition, ValueSet, LookupDefinition и TransformDefinition;
- конфликтам aliases, включая alias одного поля, совпадающий с canonical name другого;
- stale `parser_release` и `parser_schema_version`;
- mapped fields без expected Evidence;
- английским описаниям без русской локализации.

`GET /api/normalization/dream/report` не вызывает модель и ничего не меняет. Evidence execution кэшируется внутри каждого профиля по `(RAW, Context)`: повторные direct/lookup/computed rules используют один и тот же детерминированный результат вместо повторного parser execution. `POST /api/normalization/dream/suggest` вызывает normalization-agent только при наличии scoped `parser_id`; кандидат без parser scope не приводит к широкому чтению Registry. Предложение агента не применяется автоматически и требует отдельного normalization draft/review.

Feedback хранится в общем транспорте `parser_feedback`, но имеет структурированные `agent`, `proposed_contract` и `details`. Категория свободная. Parser tools передают `agent=parser`, normalization Capability Feedback — `agent=normalization`. Дедупликация выполняется по agent/category/summary, повторные сигналы накапливают occurrences и Evidence без создания шумных дублей.

Отдельные Parser Feedback и Normalizer Feedback страницы поддерживают фильтры agent/status/category/query, просмотр Evidence и structured context, предложение минимального контракта и закрытие человеком с обязательным resolution. Сигнал не изменяет код, tools или active releases автоматически. Изменение кода остаётся отдельной задачей разработчика с tests/review.


## Requirements Normalizer → Parser и стоимость agent

`feedback.normalization_to_parser` создаёт адресный сигнал с `agent=normalization`, `target_agent=parser`, parser_id, Evidence и предлагаемым минимальным контрактом. Normalization-agent использует `request_extraction`, а Normalizer Dream — `/api/normalization/dream/send-to-parser`. Parser agent и Parser Feedback видят такие требования в inbox. Сигнал не создаёт parser draft и не меняет grammar; следующее действие выполняет человек или Parser через отдельный review/replay.

Для уменьшения повторных операций normalization-agent имеет `upsert_profile`: весь профиль со всеми правилами, required/allowed fields и positive/negative Evidence создаётся атомарно. `upsert_mapping` остаётся для точечных исправлений и также принимает `negative_evidence`. Точечный upsert атомарен: копия профиля валидируется целиком до замены, поэтому ошибочное Evidence или rule не оставляет частичной mutation в локальной work. Sidebar раздельно показывает Parser и Normalizer releases. Normalization workspace разрешает произвольный RAW, блокирует validation несохранённых изменений и не даёт опубликовать пустой профиль.


### Измеренная оптимизация live accepted_password

| Прогон | Model calls | Input tokens | Output tokens | Total tokens | Изменения work |
|---|---:|---:|---:|---:|---|
| До batch contract | 23 | 531,745 | 16,783 | 548,528 | 17 upsert_mapping, protocol/version как constants |
| `upsert_profile` | 9 | 157,839 | 5,660 | 163,499 | 1 upsert_profile, protocol/version через `ssh_version` |

Сокращение: 60.9% model calls и 70.2% total tokens. Оба профиля валидны, но улучшенный дополнительно содержит один явный negative Evidence и использует Transform для protocol/version. Replay публикации выполняется без LLM и embeddings.


### Подтверждённый live/deterministic acceptance

Улучшенный `accepted_password` профиль прошёл `save_work` и `publish_work` как Normalization release 1 в `parser_test`: 2 positive Evidence и 1 negative Evidence, 8 reused FieldDefinition, computed lineage `ssh_version`. Повторное выполнение дало ожидаемые значения для `vmuser` и `devuser`; negative RAW не создал normalized fields. Исходный parser replay — 66/66 с прежними captures, `model_calls=0`, `total_tokens=0`.

Исторический browser acceptance подтвердил раздельные группы навигации и transport Normalizer → Parser на синтетическом `NDREAM-002`. После уточнения границ такой `missing_evidence` candidate больше не передаётся Parser: API возвращает `not_parser_responsibility`. Актуальный handoff допустим только как typed extraction_requirement с Evidence/golden tests и полным lifecycle.


## Механические границы и Extraction Requirements

`execute_parser` возвращает total result: `status=parsed` или `status=rejected`, исходный RAW, captures и причину отказа. `execute_observation`, публичный `/api/execute` и parser tool без явного parser_id дополнительно различают `dispatch_status=covered|unknown|ambiguous`; ambiguous тоже является rejected и не выбирает ветку произвольно. `registry_contracts.py` производит versioned `ParserOutputContract` со schema hash, именами, типами, required/nullable и Evidence coverage. Тот же контракт виден Normalizer как read-only вход.

`extraction_requirements.py` определяет typed `ExtractionRequirement`: family_id, parser_id, field, expected_contract, sample rows, coverage, golden tests, impact, base/current parser release, revision и transition history. Pre-gate без LLM проверяет parser/family/release, отсутствие поля в текущей схеме, coverage ≥ 0.8, impact и наличие ожидаемого значения в RAW. Семантические class/facets запрещены схемой. Для разложения существующего capture expected_contract дополнительно содержит `source_capture`, декларативную `grammar` и обязательный `keep_raw=true`; implementation gate проверяет тип нового поля и сохранение исходного capture. Например, Parser может извлечь revision `2` из `ssh2`, тогда как semantic `protocol=ssh` остаётся lookup Normalizer.

Lifecycle механически исполняется через `proposed → evidence_validated → accepted → implemented → regression_passed → active`. Implementation требует нового parser release и поля в output contract; regression требует полного parser validation и golden tests; active требует совпадения parser release. Каждый переход увеличивает revision, конфликты версий отклоняются. Storage дополнительно проверяет allowlist переходов, ровно один соответствующий history event и неизменность contract/Evidence/golden tests/impact: нельзя выполнить shortcut в active или подменить доказательства между gates.

UI `/api/normalization/requirements` показывает создание, фильтры, golden tests, history и разрешённые следующие действия. Parser Feedback содержит `requirement_id`, но требование не меняет parser автоматически. Dream candidates вроде `missing_evidence` и `localization` не являются Parser requests. Оба Dream имеют отдельный regression replay с `changed=false`.


### Strict-boundary live run и validation исправление

Новый live `accepted_password` на Parser release 51 использует 8 reused FieldDefinition, lookup `ssh_protocol`, direct `protocol_revision`, 2 positive и 1 negative Evidence. Профиль не содержит `$raw` и не использует `ssh_version`. Метрики: 11 model calls, 210,456 input tokens, 6,210 output tokens, 216,666 total tokens.

Во время прогона parser scope обнаружил `invalid_identity_or_dependency_pins`: body hashes изменились, а root composite pins остались старыми. Fixture исправлен транзитивным обновлением pins. Дополнительно `normalization_agent.suggest` теперь требует успешный полный `validate_draft` для итогового `ok=true`; normalization-only успех больше не маскирует parser structure failure. Публикация выполняется после повторной полной validation и replay без модели.


### Utility и целостность impact

`RequirementImpact` дополнительно содержит обязательный `consumer`, например `detection.count_required`. Parser не должен получать спекулятивные поля без известного потребителя. `blocked_records <= family_volume` проверяется схемой; coverage, impact и consumer видны в Requirements UI. Это не запускает будущий Mapper и не переносит семантическую классификацию в Parser.


### Объяснимость отказов

`reject_requirement` требует непустую причину и сохраняет её в versioned transition history. `accepted_no_change` — допустимый результат, если consumer отозвал потребность или pre-gate больше не подтверждает пользу. Requirements UI требует комментарий для отклонения и позволяет сохранять его для остальных lifecycle gates.


### Dream → typed extraction requirement

Normalizer Dream исполняет profile Evidence и распознаёт доказанный `missing_source_path`. Для direct/lookup/computed rule он формирует `extraction_requirement` с parser/family, исходным capture field, типом normalized FieldDefinition, RAW samples, golden tests, coverage, impact и consumer `normalization_profile:<parser>:<field>`. Ожидаемое значение обязано присутствовать в RAW.

Кнопка «Передать Parser» доступна только такому candidate. `dream_send_to_parser` вызывает обычный deterministic pre-gate и создаёт versioned requirement с linked Parser Feedback. Internal candidates (`missing_evidence`, localization, dedup) получают `not_parser_responsibility`. Parser content hash и grammar не меняются.


### Browser falsification-check Dream → Parser

В acceptance Evidence accepted_publickey специально ссылался на отсутствующий `$.missing`. Dream создал `NDREAM-001` с typed requirement для syntactic field `missing`, golden tests и consumer `normalization_profile:...:username`. Первый browser click выявил UI mismatch: backend возвращал `feedback_id`, frontend ожидал `id`. Контракт исправлен, mock обновлён; повторный handoff показал `Передано Parser · #1`. Это подтверждает, что UI принимает именно typed requirement, а не generic Dream feedback.


### Stale requirements в UI

Requirements API добавляет `current_parser_release`, `stale` и `stale_active`. Если Parser изменился после принятия или активации требования, карточка показывает расхождение версий. Сам активный артефакт не переписывается и не переоткрывается автоматически: повторная проверка и новый transition выполняются только через существующий lifecycle.


### Повторное открытие rejected requirements

Повторное предложение ранее отклонённого requirement не создаёт конфликт primary key и не стирает историю. После новых deterministic pre-gates существующая запись получает `rejected → evidence_validated`, новый revision и текущий base parser release. Для действующих/неотклонённых требований сохраняется обычная дедупликация без новых drafts или parser changes. Dedup key включает только `parser_id + field`: если при неизменном объекте отличаются grammar, Evidence или base release, сохранение возвращает `requirement_conflict` и не перезаписывает существующий артефакт.


### Compact scoped inspect

`inspect_parser` сохраняет Layers, applicability, Evidence, типы, required, static values и непустые conditional constraints, но исключает research-поля `sources`, `confidence`, `role` и пустые условия. Это уменьшает повторяющийся prompt context, не меняя сохранённый ParserDefinition или output contract. Отдельный live run сравнивается с 11 calls / 216,666 tokens до компактизации; acceptance требует полный validate_draft и отсутствие `$raw`.


### Результат compact live run

После compact `inspect_parser` accepted_password снова прошёл полный validation: 8 reused полей, lookup/direct protocol mapping, integer revision и отсутствие `$raw`. Метрики: 9 model calls, 175,171 input tokens, 6,335 output tokens, 181,506 total tokens. Относительно предыдущего strict-boundary run это на 16.2% меньше tokens; wall time уменьшилось примерно со 126 до 80 секунд. Временный live-файл не входит в Registry и удаляется после фиксации метрик.


### Structured recovery при ошибках tools

Normalization-agent использует собственный `handle_normalization_tool_errors` middleware. Неожиданное исключение превращается в `ToolMessage(status=error, error=tool_execution_failed)` с recovery и одновременно создаёт Capability Feedback с tool name, аргументами/repro и предложением добавить regression test. Это не parser middleware и не самоизменение кода. Модель обязана исправить аргументы или остановиться, а не повторять неизменённый вызов.

Agent invoke дополнительно ограничен явным `recursion_limit=50`. `GraphRecursionError` превращается в `ok=false`, `agent_recursion_limit`, `budget.exceeded=true` и Feedback `validation_loop`; служебный stop-text не создаёт AIMessage и не завышает model metrics.


### Range checks после type coercion

Pre-gate extraction requirements применяет `minimum`/`maximum` к значению после `coerce_type`, а не к исходному Python type. Поэтому numeric strings получают те же ограничения, что и int/float. Например, `"70000"` при maximum 65535 отклоняется как `expected_value_above_maximum`; отсутствие значения в RAW и несоответствие типа остаются отдельными ошибками.


### Typed RAW literals

`raw_literal` используется pre-gate и Dream golden tests: boolean записываются как `true`/`false`, JSON — компактно и детерминированно, строки — без изменений. Это исключает ложный mismatch Python `True` против RAW `true`, сохраняя case-sensitive доказательство присутствия значения.


### Revalidation активных requirements

Если active requirement стал stale из-за смены parser release, UI предлагает `revalidate`. Выполняется versioned `active → accepted`, после чего заново обязательны implementation, полный regression и activation на текущем release. Повторная проверка не создаёт новый PK и не переписывает историю; она добавляет revisions. Это закрывает lifecycle при drift без автоматического reopen confirmed знания.


### Resource limits в write-path

Pre-gate ограничивает requirement: максимум 10,000 символов в каждом golden RAW и каждом Evidence sample, 100 golden tests и 1000 sample rows. Превышение возвращает явные ошибки без записи. Это не заменяет parser execution limits, а не позволяет обходить их через новый inter-agent contract.


### Total observation path в corpus

`execute_observation` дополняет parser runtime: `status=parsed|rejected`, исходный RAW и причина отказа, а `dispatch_status` сохраняет legacy covered/unknown/ambiguous. Corpus использует этот wrapper в обоих проходах, включая verification. Parsed result сохраняет прежний nested `result` для совместимости с progress/replay. Unknown и ambiguity становятся rejected без потери RAW. Diagnosis ordering трактует `failed_stage=None` как ранний resource rejection, поэтому несколько parsers не вызывают TypeError на oversized RAW. Полный Cisco replay после изменения проходит без модели.

### Итоговая фиксация проверок

Финальная реализация проходит полный pytest `219 passed`, UI API `17 passed`, TypeScript/Vite production build и `git diff --check`. Browser acceptance на production UI подтверждает accepted_publickey с 8 normalized fields и lineage, раздельные Parser/Normalizer навигацию, Field Registry и Requirements. Solaris replay остаётся 66/66; deterministic replay использует `model_calls=0`, `total_tokens=0`. После проверок `parser_test` очищен, основная БД и исходные corpus/research logs не изменяются.

### Batch normalization и известные ограничения

`normalization_batch.py` строит очередь parsers с missing/stale profiles, поддерживает family filter и вызывает агента с фиксированным generic `BATCH_NORMALIZATION_TASK`. Успешные scoped work объединяются через `build_normalization_snapshot`, чтобы предыдущие profiles и reusable components не терялись. Ошибки одного parser записываются и не останавливают остальные. `save_draft=True` создаёт один consolidated draft через полный `save_work` gate; publish отсутствует.

Реальный Cisco batch охватил 16 parsers, но не завершился полным покрытием: в двух проходах хотя бы один `ok` получили 8 parsers, а финальный draft содержит 6 профилей. Причины failed — внешние 502/connection errors, recursion limits и timestamp Evidence errors. Измеренная стоимость двух проходов — 182 model calls и 6,930,311 tokens. Это не production acceptance, а diagnostic result.

Semantic quality остаётся ограничением: validation Evidence не заменяет независимый human golden set, агенты могут создавать pass-through mappings и не обязаны выбирать существующие NormalizationComponent. В итоговом Cisco draft не оказалось component bindings, поэтому фактический reuse агентом не доказан. Перед публикацией нужны semantic review, снижение model budget и повторное покрытие failed parsers.
