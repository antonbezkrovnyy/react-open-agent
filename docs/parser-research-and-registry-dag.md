# Parser Research and Registry DAG

Статус: согласованный целевой контракт исследования и навигации. Это не описание уже реализованного runtime.

Документ дополняет `parser-bricks-spec.md`. Он определяет два разных аспекта:

- **Interpretation / ResearchReport** — что агент понял из RAW и что собирается извлекать;
- **Registry DAG** — какие знания уже существуют и как осознанно изменить их.

## 1. Два DAG

### Execution DAG

Определяет обработку данных внутри ParserDefinition:

```text
RAW → syslog → JSON → XML на конкретной ветке
```

Он исполняется на Observation и возвращает ParseResult.

### Registry DAG

Определяет состав и переиспользование знаний:

```text
Family
  → ParserDefinition
    → Layer
      → Composite
        → Atom / Literal
```

Registry DAG не исполняет RAW. Он отвечает:

- какие знания уже существуют;
- к какой Family может относиться Observation;
- какой компонент уже совпал;
- где произошёл mismatch;
- что можно переиспользовать;
- каких потребителей затронет изменение.

Связи `Family → ParserDefinition` являются смысловой группировкой, а не execution edges. Исполняются только ParserDefinitions и их Layers.

## 2. Interpretation / ResearchReport

До создания regex и Composites агент формирует интерпретацию Observation. ResearchReport является исследовательской гипотезой и метаданными: он не исполняется и не заменяет ParserDefinition.

Целевой состав основан на R010 и последующих сохранённых Responses:

```text
essence
structure[]
strategy[]
record_schema[]
format_features[]
pitfalls[]
uncertainties[]
```

ResearchReport отвечает:

- Что это за запись?
- Какие вложенные представления в ней есть?
- Что именно происходит?
- Какие значения нужно извлечь?
- Что означает каждое значение?
- Какие поля обязательны?
- Какие значения постоянны, а какие меняются?
- Какие решения приняты и почему?
- Где есть неоднозначность?
- Какие предположения нельзя считать фактами?

### 2.1. Подтверждённая эволюция контракта

| Этап | Что изменилось | Решение для целевого контракта |
|---|---|---|
| R006 | `essence / strategy / record_schema / format_features / pitfalls / integration`; 52 поля | Integration и taxonomy не переносим |
| R007 | Добавлены `structure.path / format / role / transform / confidence`; схема сокращена | Берём path/format/transform/confidence, старое жёсткое role убираем |
| R010 | Сформировался минимальный parser-ready контракт из 17 полей | Используем как базовый каркас |
| R011–R014 | В Response добавлен executable `parser.patterns/layers`; Responses сохраняются в SQLite `research_results.response_json` | Не смешиваем ResearchReport и executable parser |
| R020 | В parser добавлены `constraints`; появился gate `record_schema.source ∈ structure.path` | Сохраняем constraints и cross-block проверку |
| R034–R045 | Появились `kind/stages`, optional parser=null и saved-parser reference | Это эволюция executable representation, а не ResearchReport |
| R041 | `ResearchReport(response, decision)` предложен, но остался нереализованным draft | Не ссылаемся на него как на работающую схему |
| Текущий runtime | `ParserResponse = decision / parser_id / log_description / reason` в `parser_research.response` | Decision и saved parser reference отделяем от ResearchReport |

Проверка SQLite подтвердила:

- R014, R016, R018, R020, R027, R028, R034, R039 и R045 сохраняют шесть основных блоков R010;
- `structure` имеет `path / format / role / transform / confidence`;
- `record_schema` имеет `name / category / type / required / source`;
- `format_features` имеет `property / implication`;
- `pitfalls` имеет `name / mechanism / remediation`;
- executable `parser` менялся от `patterns/layers` до `constraints/kind/stages`;
- typed `decision` в этих Responses отсутствовал и нередко оставался прозой внутри `essence`.

Вывод: исследовательский каркас оказался устойчивым, а встроенный executable parser и decision — нет. Поэтому они разделены в целевой модели.

### 2.2. Структура ResearchReport

#### `essence`

Краткое содержательное описание наблюдения без security-домыслов и неподтверждённых рекомендаций.

#### `structure[]`

```text
path
format
transform?  — предлагаемая операция разбора, если она нужна
confidence = observed | inferred | hypothesis | unknown
```

Пример:

```json
{
  "path": "$.message.body.src_endpoint",
  "format": "IFACE/ADDR(PORT) — вложенная конструкция",
  "transform": "parse_endpoint",
  "confidence": "observed"
}
```

Старое `role=envelope/payload/message` не используется. `transform` является исследовательским решением вроде `parse_endpoint`, `parse_json`, `split_tag`, а не скрытой normalization.

#### `strategy[]`

Список коротких решений без эссе:

```text
Выделять Family по стабильному коду 106100.
Severity хранить отдельно от msg_id.
Разбирать endpoint как вложенную конструкцию.
Не применять JSON/XML без наблюдаемого слоя.
Не подменять отсутствие нулём.
```

#### `record_schema[]`

```text
name
category = static | dynamic
type
required / required_when
source
role = terminal | intermediate
description
confidence
sources
constraints
```

#### `format_features[]`

```text
property
implication
confidence
```

Пример:

```json
{
  "property": "Endpoint записан как IFACE/ADDR(PORT).",
  "implication": "Разбирать endpoint как вложенную конструкцию.",
  "confidence": "observed"
}
```

Связь `property → implication` показывает, как наблюдение влияет на parser. Уровень уверенности находится в отдельном поле, а не в текстовом префиксе.

#### `pitfalls[]`

```text
name
mechanism
remediation
```

Пример:

```json
{
  "name": "Двоеточия в timestamp и теге",
  "mechanism": "Деление по первому двоеточию ломает timestamp.",
  "remediation": "Сначала разбирать header, затем искать ASA tag."
}
```

#### `uncertainties[]`

```text
field / claim
confidence
required_context
sources
```

Для спорных claims сохраняются URL, цитата и условие пересмотра. Opaque-значение можно извлечь без выдумывания его назначения.

### 2.3. Граница с ParserDefinition и ParserResponse

ResearchReport не содержит executable `patterns/layers/stages`. Это устраняет повторную генерацию сохранённого parser JSON и связанные с ней persistence mismatches.

После исследования и публикации возвращается отдельный ParserResponse:

```text
decision
parser_id
log_description
reason
```

Связь `ResearchReport → ParserDefinition` сохраняется через идентификаторы, а не через вложенный executable parser.

## 3. RecordSchema и cross-block правила

Для каждого значимого значения агент описывает не только схему, но и смысл, обязательность и доказательность.

Пример:

```text
pri          — Syslog PRI, dynamic, required
host         — отправитель syslog, dynamic, optional
msg_id       — идентификатор сообщения, static=106100, required
action       — решение ACL, dynamic, required
protocol     — транспортный протокол, dynamic, required
src_ip/port  — источник трафика, dynamic, required для TCP/UDP
packet_hash  — opaque-значение, смысл не установлен
```

Обязательные правила:

- `raw`, если присутствует в схеме, является `dynamic + required`.
- `msg_id` конкретной Family является `static + required`.
- `severity`, `action`, `protocol` являются dynamic и не входят в stable dispatch key.
- Dispatch key не может быть `required=false`.
- Каждый `record_schema.source` должен существовать в `structure.path`.
- Каждое dynamic поле должно иметь наблюдаемый или обоснованный source.
- `static` не назначается по одному совпавшему значению.
- `required` не назначается только потому, что поле присутствует в текущем примере.
- Обязательность других вариантов Family проверяется отдельной Evidence.
- Тип не уточняется чрезмерно по одному наблюдению: один IPv4 не доказывает, что все варианты поля всегда IPv4.
- `0` не является отсутствием значения.
- Отсутствие поля и пустое значение различаются.

## 4. Качество интерпретации

### Полнота

Для каждой значимой части RAW есть решение:

```text
terminal capture
intermediate capture
structural Literal
static value
осознанно пропущено с причиной
unknown
```

Нельзя скрывать значимую структуру в общий `message`, `body` или другой opaque capture.

### Корректность ролей

Не перепутаны:

- источник трафика и отправитель syslog;
- static и dynamic;
- required и просто наблюдаемое;
- message ID и severity;
- значение и предполагаемый смысл.

### Честность неопределённости

Для нетривиальных claims используется:

```text
observed   — видно непосредственно из RAW
inferred   — следует из структуры или документации
hypothesis — предположение модели
unknown    — смысл не установлен
```

Unknown является валидным состоянием. Единый числовой quality score не используется: он создаёт ложную точность.

### Проверяемость

Интерпретация должна превращаться в:

- RecordSchema;
- expected captures;
- components и Layers;
- positive/negative Evidence;
- capture provenance.

Execution проверяет, удалось ли исполнить задуманное. Независимый review и внешние источники проверяют, правильно ли агент задумал.

Каждая заявленная grammar-ветка требует собственной независимой Evidence. Ошибка R012 с interval показала, что execution одной RAW может подтвердить самосогласованность неправильной grammar и неверной проверки модели.

## 5. Навигация по Registry DAG

Для новой Observation:

```text
Observation + первичная Interpretation
  → semantic search по Families / ParserDefinitions / components
  → probe устойчивых Literals и Composites
  → LTR наиболее подходящих ParserDefinitions
  → matched regions и failing_path
  → выбор минимальной точки изменения
```

Semantic search только ранжирует candidates. Подтверждение выполняется через probe и execution.

Обратные dependencies показывают:

- каких Composites затронет изменение;
- какие ParserDefinitions зависят от компонента;
- какую Evidence нужно повторить;
- где появится риск ambiguity или unreachable components.

## 6. Траектория минимального изменения

Пример: `%ASA-4-106100` и payload известны, но изменился timestamp.

```text
Family уже известна
payload менять не нужно
проблема ограничена SYSLOG_TIMESTAMP
```

Траектория:

```text
добавить YEAR
→ добавить SYSLOG_TIMESTAMP_WITH_YEAR
→ добавить parser-ветку в ту же Family
→ проверить всех потребителей timestamp
→ выполнить старую и новую Evidence
→ проверить global ambiguity и reachable closure
```

Registry DAG позволяет менять только необходимый узел, а не создавать новый parser с нуля.

## 7. Semantic search

Semantic search используется для:

- поиска существующего компонента перед созданием нового;
- поиска ближайшего ParserDefinition после mismatch;
- обнаружения смысловых дублей;
- получения прежнего ResearchReport;
- выбора candidates для probe.

Требования:

- embeddings являются rebuildable derived index;
- индекс обновляется после publication и prune;
- score не является acceptance;
- dispatch и replay не зависят от embeddings или сети.

## 8. SearXNG и внешний контекст

SearXNG используется только для семантических вопросов:

- неизвестный message ID;
- непонятное назначение поля;
- неизвестные units;
- неизвестное enum value;
- static/dynamic неоднозначность;
- vendor-specific grammar требует подтверждения.

Он не используется для написания regex, обработки каждой RAW или replay.

Ограничения:

1. RAW не отправляется в web query.
2. Запрос содержит только обезличенные идентификаторы: vendor, product, message ID, field name.
3. Официальная документация и RFC имеют приоритет.
4. Snippet недостаточен: сохраняются URL и цитата из полного источника.
5. Источник привязывается к конкретному claim/field.
6. Отсутствие подтверждения приводит к `unknown`, а не к выдуманной трактовке.
7. Research artifacts и источники кэшируются для воспроизводимости.

## 9. Итоговый контур

```text
Observation
  → Interpretation: понять строку и что извлекать
  → Registry DAG: найти существующие знания и ближайший путь
  → минимальная траектория изменения компонентов
  → ParserDefinition
  → deterministic execution и Evidence
  → независимая проверка смысла и полноты
  → DispatchResult
```

Качество начинается с правильной интерпретации, продолжается осознанным изменением Registry DAG и заканчивается доказанными execution, captures и воспроизводимым replay.
