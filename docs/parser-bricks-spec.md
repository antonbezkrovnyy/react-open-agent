# Parser Bricks: Literal, Atom, Composite

Статус: согласованный целевой контракт и требования к publication gates.

Это не описание уже реализованного runtime. Отдельный `Literal`, структурный executor Composite с tree diagnosis и часть ограничений ниже ещё не реализованы. Текущий parser-only contract находится в `docs/dag-v1-spec.md`.

## 1. Модель

Система состоит из трёх типов кирпичиков:

| Тип | Назначение | Содержимое |
|---|---|---|
| `Literal` | Фиксированная лексема или перечисление фиксированных лексем | Точные строки, без regex |
| `Atom` | Распознаватель одного неделимого lexical token | Безопасный regex, без ссылок и внутренней композиции |
| `Composite` | Грамматика из других кирпичиков | Ссылки и structural operators |

Общие правила:

- Все три типа имеют уникальное имя в одном namespace.
- Модель работает с каждым кирпичиком через `fullmatch`.
- Модель не передаёт offsets, не нарезает вход и не вычисляет spans.
- Capture назначается в месте использования: `%{NAME:capture}`.
- Поиск, segmentation, backtracking и spans выполняет только детерминированный executor.
- Пустое совпадение компонента запрещено.
- Atom не содержит самостоятельные lexical components и literal-разделители между ними; такая структура требует Composite.
- Изменение компонента проверяется на всём транзитивном наборе потребителей.

Пример использования:

```text
%{ARROW}
%{IPV4:src_ip}
%{FLOW:flow}
```

`%{NAME}` — generic reference на `Literal`, `Atom` или `Composite`. Executor определяет тип по имени.

## 2. Literal

### 2.1. Определение

`Literal` принимает одну или несколько точных строк. Он не содержит regex и не требует escaping специальных символов.

```text
Literal
├── name
├── values: list[str]
├── description
└── negative_examples
```

Один литерал:

```text
name: ARROW
values: ["->"]
description: Разделитель source и destination в grammar flow.
negative_examples: ["=>", "-", "-> "]
```

Перечисление:

```text
name: ASA_ACTION
values: ["denied", "permitted"]
description: Допустимые действия в наблюдаемых ASA ACL-сообщениях.
negative_examples: ["deny", "Denied", "blocked", "denied "]
```

### 2.2. Execution

```text
input ∈ values → ok=true
иначе          → ok=false, literal_mismatch
```

Сравнение полное и case-sensitive. Positive examples не дублируются: они автоматически равны `values`.

При неуспехе executor может вернуть точные expected values. У Literal нет внутреннего `failed_stage` или внутреннего trace.

### 2.3. Требования

- `values` содержит минимум одну строку.
- Все values непустые и уникальные.
- `negative_examples` содержит минимум один near-miss.
- Ни один negative example не входит в `values`.
- Positive examples, то есть все values, принимаются через `fullmatch`.
- Все negative examples отклоняются через `fullmatch`.

## 3. Atom

### 3.1. Определение

`Atom` — минимальный именованный распознаватель одного неделимого lexical token.

```text
Atom
├── name
├── pattern
├── description
├── positive_examples
└── negative_examples
```

Примеры имён:

```text
OCTET
PRI_VALUE
PORT
INT
HOUR
MINUTE
IFACE
HEX_DIGITS
```

Atom не содержит:

- ссылок на другие компоненты;
- собственных capture-имён;
- Stage или Family;
- внутреннего дерева исполнения;
- модельных или Registry-вызовов во время execution.

### 3.2. Execution

Базовая операция:

```text
fullmatch(input) → ok=true
fullmatch(input) → ok=false, atom_mismatch
```

Atom принимает или отклоняет весь переданный вход. Внутри Atom нет matched prefix, `failed_stage` и внутреннего `failing_path`: атом является неделимой lexical границей.

Capture назначается только снаружи:

```text
%{IFACE:src_iface}
%{IFACE:dst_iface}
%{OCTET:first_octet}
```

Один Atom может использоваться в разных смысловых полях, потому что он не знает их семантики.

### 3.3. Правило атомарности

Atom описывает один неделимый lexical token. Если внутри значения есть самостоятельные компоненты со своими lexical contracts или literal-разделители между ними, требуется Composite.

Наличие capture только на всё значение не делает его атомарным. Например, timestamp может быть нужен как один `timestamp` capture, но месяц, день, час и минута всё равно имеют самостоятельные правила и должны диагностироваться отдельно.

Поэтому timestamp является Composite:

```text
MONTH  — Literal
DAY    — Atom
HOUR   — Atom
MINUTE — Atom
COLON  — Literal
SPACE  — Literal

CLOCK = %{HOUR}%{COLON}%{MINUTE}
SYSLOG_TIMESTAMP = %{MONTH}%{SPACE}%{DAY}%{SPACE}%{CLOCK}
```

Весь Composite можно захватить снаружи как одно значение:

```text
%{SYSLOG_TIMESTAMP:timestamp}
```

При этом mismatch локализуется до конкретного компонента:

```text
SYSLOG_TIMESTAMP → CLOCK → MINUTE
```

#### Проверка `atomicity_violation`

Publication gate анализирует AST regex и отклоняет Atom с literal-разделителями между value-producing частями. К разделителям относятся whitespace, `\s` и punctuation вроде `:`, `.`, `/`, `<`, `>`, `-`, когда они находятся вне character class и разделяют самостоятельные значения.

Пример отказа:

```json
{
  "ok": false,
  "error": "atomicity_violation",
  "component": "SYSLOG_TIMESTAMP",
  "reason": "Atom contains independent values separated by literal delimiters",
  "required_action": "decompose_into_composite"
}
```

Проверка консервативна: лучше потребовать лишний Composite, чем разрешить монолитный Atom. Успешная компиляция и проходящие examples не отменяют `atomicity_violation`.

То же правило применяется ко всем компонентам без исключений. Поэтому `IPV4` и `SYSLOG_PRI` являются Composites:

```text
OCTET — Atom
DOT   — Literal
IPV4  = %{OCTET}%{DOT}%{OCTET}%{DOT}%{OCTET}%{DOT}%{OCTET}

PRI_VALUE — Atom
LANGLE    — Literal "<"
RANGLE    — Literal ">"
SYSLOG_PRI = %{LANGLE}%{PRI_VALUE}%{RANGLE}
```

Машинная проверка не доказывает атомарность в общем случае: фиксированные alphanumeric prefixes и спорные смысловые границы требуют review. Domain invariant применяется и там, где conservative AST gate не смог обнаружить нарушение.

Текущие детерминированные gates отклоняют:

- `static_atom_should_be_literal` — статический regex вместо Literal;
- `composite_atom_pattern` — независимые компоненты и literal-разделители внутри Atom;
- `atom_contains_component_reference` — `%{...}` внутри Atom;
- `implicit_composite_syntax` — неявно подставленный `syntax`, который обязан быть задан явно.

`validate_snapshot` возвращает отдельные `architecture`, `execution`, `semantic` и `documentation` scopes, а также `not_checked`, чтобы общий `ok` не выдавался за независимый golden или доказательство общности. `FieldSpec.type=timestamp` проверяет реальную календарную дату/время, включая BSD-форму с годом и без года; простого соответствия строки недостаточно.

### 3.4. Безопасный regex subset

По умолчанию разрешены:

- escaped literals, если они не нарушают правило атомарности;
- character classes;
- non-capturing groups `(?:...)`;
- alternation;
- `?`;
- bounded quantifiers `{m,n}`.

По умолчанию запрещены:

| Конструкция | Причина |
|---|---|
| `^`, `$` | `fullmatch` уже задан executor |
| `(?P<name>...)` и другие capturing groups | Capture назначается снаружи |
| `.*`, `.+` и эквиваленты | Непрозрачный catch-all |
| `*`, `+`, `{m,}` | Неограниченное повторение |
| Backreferences | Усложнение execution и диагностики |
| Lookaround | Не входит в базовый безопасный subset |
| Recursive constructs | Не входит в базовый безопасный subset |
| Inline code/callouts | Недетерминированный и небезопасный execution |

Regex обязан компилироваться, не принимать пустую строку и исполняться с timeout. Timeout является runtime-защитой, а не доказательством качества regex.

Если базового subset недостаточно, требуется отдельное архитектурное решение. Нельзя незаметно расширять разрешённые возможности через произвольный regex, предложенный моделью.

### 3.5. Examples

`positive_examples` и `negative_examples` обязательны и содержат минимум один элемент.

Positive examples должны включать:

- обычное значение;
- границы диапазона;
- пример для каждой alternation-ветки.

Negative examples должны включать близкие ошибки:

- выход за диапазон;
- неверный символ;
- недостающую часть;
- unexpected prefix или suffix;
- похожий, но другой формат.

Пример для `PRI_VALUE`:

```text
positive_examples: ["0", "9", "99", "190", "191"]
negative_examples: ["192", "-1", "1.5", "13x", "132 ", "<132>"]
```

Недостаточно использовать только очевидный мусор вроде `"abc"` или `""`.

## 4. Composite

### 4.1. Определение

`Composite` — именованная grammar из ссылок на другие компоненты и structural operators.

```text
Composite
├── name
├── pattern
├── syntax = tree | grok (legacy compatibility)
├── dependencies
├── description
├── positive_examples
└── negative_examples
```

Dependencies вычисляет код из `%{NAME}`-ссылок. Модель не назначает dependency IDs, offsets или hashes.

Допустимые structural operators:

```text
sequence
alternative
optional
bounded repetition
capture
```

Fixed lexemes выносятся в `Literal`, variable lexical values — в `Atom`. Composite не содержит новый самостоятельный regex вне structural operators и не объявляет named regex groups.

Пример:

```text
FLOW = %{ENDPOINT}%{SPACE}%{ARROW}%{SPACE}%{ENDPOINT}
```

Здесь:

- `SPACE` и `ARROW` — Literals;
- `ENDPOINT` и `IPV4` — Composites;
- внутри `ENDPOINT` используются Atoms `IFACE`, `OCTET` и `PORT`.

### 4.2. Captures

Без capture:

```text
%{IPV4}
```

С capture всего совпадения:

```text
%{IPV4:src_ip}
```

Composite может назначать captures внутри своей grammar:

```text
ASA_TAG = %{ASA_PREFIX}%{ASA_SEVERITY:severity}%{DASH}%{ASA_MSG_ID:msg_id}
```

`ASA_PREFIX` и `DASH` — Literals.

После разбора `%ASA-4-106100`:

```json
{
  "severity": "4",
  "msg_id": "106100"
}
```

Composite также может быть захвачен целиком снаружи:

```text
%{ASA_TAG:tag}
```

Capture-имена должны быть уникальны в рамках итогового parser path. Повторное использование Composite не должно создавать capture collision.

### 4.3. Execution и дерево

Базовая операция для модели:

```text
fullmatch(input) → ok=true + captures
fullmatch(input) → ok=false + composite_mismatch
```

Composite может ссылаться на другие Composites. Переиспользование образует DAG. Циклы, неизвестные dependencies и совпадающие имена компонентов запрещены.

Для диагностики executor сохраняет дерево grammar и фактические попытки узлов:

```text
Sequence    → дети исполняются слева направо
Alternative → сохраняются попытки веток
Reference   → исполняется указанный Literal, Atom или Composite
Capture     → сохраняется точный совпавший фрагмент
```

Успешный fast path может использовать скомпилированный `fullmatch`. После mismatch запускается tree diagnosis. Оба пути обязаны следовать одной grammar.

### 4.4. Mismatch diagnosis

Из дерева попыток получаются:

| Поле | Источник |
|---|---|
| `failing_path` | Стек references от Composite к failed node |
| `matched_prefix` | Вход, подтверждённый успешными узлами выбранного пути |
| `failed_input` | Фрагмент, переданный failed node |
| `remaining_input` | Остаток после подтверждённого prefix |
| `trace` | Фактические попытки узлов |
| `confidence` | Надёжность локализации |

Пример:

```text
FLOW
├── ENDPOINT(left) ✓
├── ARROW ✓
└── ENDPOINT(right)
    └── IPV4
        └── OCTET(first) ✗
```

Результат:

```json
{
  "ok": false,
  "error": "composite_mismatch",
  "failing_path": ["FLOW", "ENDPOINT(right)", "IPV4", "OCTET(first)"],
  "matched_prefix": "Outside/131.9.85.43(14015) -> PUB_DMZ/",
  "failed_input": "999",
  "remaining_input": "999.189.210.52(22)"
}
```

Если alternation или backtracking оставляют несколько возможных путей, диагностика обязана быть `candidate`, а не `confirmed`. Если точная локализация невозможна, возвращается обычный `composite_mismatch` без выдуманного offset или виноватого Atom.

### 4.5. Examples

Positive examples обязаны:

- приниматься через `fullmatch`;
- покрывать каждую alternation-ветку;
- покрывать optional-present и optional-absent формы;
- покрывать минимум и максимум bounded repetition;
- содержать exact expected captures, если Composite создаёт captures.

Пример:

```json
{
  "input": "%ASA-4-106100",
  "expected": {
    "severity": "4",
    "msg_id": "106100"
  }
}
```

Negative examples обязаны отклоняться и должны включать применимые классы:

- missing required child;
- unexpected middle;
- unexpected suffix;
- wrong literal;
- invalid value внутри конкретного child;
- near-miss соседней grammar-ветки.

## 5. Имена и описания

### 5.1. Имена компонентов

```regex
^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$
```

Правильно:

```text
SYSLOG_PRI
IPV4_OR_IPV6
ASA_ACTION
ASA_ACL_VERDICT
```

Запрещены:

- имена capture вроде `SRC_IP`;
- суффиксы `V2`, `NEW`, `FINAL`, `FIXED`;
- неинформативные `MESSAGE`, `DATA`, `TEXT`, `ANY`;
- совпадающие имена компонентов любых типов.

### 5.2. Имена captures

```regex
^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$
```

Примеры: `src_ip`, `dst_port`, `msg_id`, `action`.

### 5.3. Описания

Описание обязательно и должно отвечать:

1. Что компонент принимает?
2. Какие важные формы он не принимает?

Пример:

```text
IPv4 в dotted-decimal форме, каждый octet 0..255.
Не принимает CIDR, порт, brackets и IPv6.
```

Недопустимы пустые и шаблонные описания вроде `Common grok`, `Message payload`, `Useful pattern`. Машина проверяет наличие и минимальную полноту описания; его смысловая правильность подтверждается examples и независимым review.

## 6. Запрет ослабления проверок

Examples и Evidence нельзя удалять или смягчать ради публикации.

Запрещено:

- удалить старый positive example, потому что parser перестал его принимать;
- удалить negative example, потому что parser начал его принимать;
- заменить точную проверку более слабой;
- скрыть regression через catch-all grammar.

Новые examples добавляются append-only. Исправление ошибочного example требует явной причины и review.

## 7. Изменение компонентов

При изменении `Literal`, `Atom` или `Composite` проверяются:

```text
собственные examples компонента
→ все прямые и транзитивные родительские Composites
→ все зависимые ParserDefinitions
→ вся их positive/negative Evidence
→ global dispatch и ambiguity checks
```

Несовместимое изменение требует нового имени компонента или отдельной parser-ветки. Нельзя молча менять общий кирпичик для всех потребителей.

Пример безопасного разделения:

```text
IPV4          — Composite из OCTET и DOT
IPV6          — Composite из lexical components и COLON
IPV4_OR_IPV6  — Composite-альтернатива из двух ссылок
```

Нельзя расширять `IPV4` до IPv6, сохраняя прежний контракт имени.

## 8. Ambiguity: создание, публикация и runtime

Основная защита от ambiguity выполняется до production. Runtime dispatch является последним барьером, а не местом основной проверки.

### 8.1. Создание Composite

Для каждого positive example executor запускает все применимые grammar-ветки, а не только первую. Если более одной ветки принимают один и тот же вход, возвращается `local_branch_ambiguity`.

Пример корректного разделения:

```text
TIMESTAMP_ANY = (?:%{TIMESTAMP_WITH_YEAR}|%{TIMESTAMP_WITHOUT_YEAR})

"2026 Feb 12 14:01"
  TIMESTAMP_WITH_YEAR    → true
  TIMESTAMP_WITHOUT_YEAR → false
```

Composite сам по себе ещё не является dispatch route. Глобальная parser ambiguity проверяется, когда Composite используется хотя бы одним ParserDefinition.

### 8.2. Создание и публикация ParserDefinition

В draft выполняются двусторонние проверки:

```text
candidate на всех active Evidence
все active parsers на Evidence candidate
```

Если два ParserDefinitions принимают одну RAW, публикация блокируется как `parser_overlap` / `global_dispatch_ambiguity`. Active release остаётся неизменным.

Если Composite создан, но ещё не используется ни одним ParserDefinition, глобального parser конфликта пока нет. Проверка обязана выполниться при появлении такого ParserDefinition.

### 8.3. Runtime dispatch

Runtime — страховка для старого невалидного Registry, новой формы вне Evidence и пересечений, которые не удалось обнаружить заранее.

```text
0 подходящих parsers  → unknown
1 подходящий parser   → covered
2 и более             → ambiguous + Feedback
```

Нельзя выбирать первый, последний, самый длинный или наиболее semantic-близкий parser. Новая пересекающаяся RAW добавляется в Evidence, после чего пересечение устраняется через draft.

## 9. Недостижимые компоненты

### 9.1. Определение

Компонент считается **reachable**, если хотя бы один ParserDefinition, предлагаемый к публикации, использует его прямо или транзитивно через Composites.

Компонент без такого пути называется `unreachable_component` или orphan. Это относится к `Literal`, `Atom` и `Composite`.

Orphans возникают естественно: агент создал кирпичик, затем выбрал другую grammar, заменил ветку или не завершил исследование.

### 9.2. Политика draft

В draft недостижимые компоненты разрешены как временное состояние исследования. Они отображаются отдельным warning и не считаются частью production parser.

Нельзя автоматически удалять компонент при каждом `save_draft`: он может понадобиться на следующем шаге того же исследования.

Агент обязан перед публикацией:

- подключить нужный компонент к ParserDefinition; или
- явно удалить ненужный компонент из draft; или
- выполнить явный `prune_unreachable` для draft.

### 9.3. Публикация

Active release не должен превращаться в склад неиспользуемых кирпичиков. Публикация блокируется, если release содержит хотя бы один `unreachable_component`.

Разрешённые варианты:

```text
подключить компонент к parser
удалить его из draft
явно очистить draft через prune_unreachable
```

Автоматическое удаление из active release и старых releases запрещено. Старые releases остаются неизменными и воспроизводимыми. История исследования и причина удаления сохраняются в draft/research history.

Компонент, предназначенный для переиспользования, всё равно должен иметь хотя бы одного потребителя в текущем release. Сам по себе статус «полезный на будущее» не является основанием для публикации.

## 10. Publication gates

Компонент допускается к публикации только при выполнении всех применимых проверок:

1. Имя валидно и уникально в общем namespace.
2. Description заполнено и не является шаблонной заглушкой.
3. Содержимое соответствует типу компонента.
4. Atom не содержит независимые lexical components и literal-разделители между ними; нарушение возвращает `atomicity_violation`.
5. Regex безопасен, компилируется и не принимает пустую строку.
6. Catch-all и неограниченные повторения отсутствуют.
7. Dependencies существуют и ацикличны.
8. Captures валидны и не создают collisions.
9. Positive examples принимаются через `fullmatch`.
10. Negative examples отклоняются через `fullmatch`.
11. Expected captures совпадают с фактическими.
12. Каждая positive RAW выбирает ровно одну grammar-ветку внутри Composite; нарушение возвращает `local_branch_ambiguity`.
13. Candidate и active parsers проходят двусторонние cross-parser checks без `parser_overlap`.
14. Все зависимые Composites и parsers проходят regression.
15. Release не содержит `unreachable_component`.
16. Global dispatch не возвращает ambiguity.
17. Tree diagnosis не выдаёт предположение за подтверждённую локализацию.

Ошибка оставляет active release неизменным. Самооценка модели не является основанием для публикации.
