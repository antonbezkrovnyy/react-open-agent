# Parser Traversal Strategies

Статус: согласованный целевой контракт диагностических стратегий. Это не описание уже реализованного runtime.

Документ относится к компонентам из `docs/parser-bricks-spec.md`, но не изменяет их базовый контракт.

## 1. Стандарт исполнения

**LTR (left-to-right) — единственный стандарт полного parsing и publication acceptance.**

Остальные направления являются диагностическими стратегиями:

- RTL (right-to-left);
- center-out;
- outside-in.

Они помогают находить кандидатов, доказывать пригодность отдельных узлов и локализовать неизвестные области. Они не меняют grammar и не создают второй стандарт результата.

Финальный `covered` всегда подтверждается стандартным LTR-исполнением полного parser path.

## 2. Общие правила

- Направление применяется к узлам Composite.
- Atom продолжает выполнять только `fullmatch` выделенного executor фрагмента.
- Literal продолжает выполнять точный `fullmatch` выделенного фрагмента.
- Модель не передаёт offsets и не управляет backtracking.
- Executor выбирает стратегию, кандидатов и границы попыток.
- Независимо совпавшие фрагменты не считаются автоматически согласованным parser path.
- Нельзя сканировать все возможные подстроки вслепую: нужны parser candidates, anchors или уже доказанные границы.
- Если локализация неоднозначна, результат имеет `confidence=candidate`, а не `confirmed`.

## 3. Fullmatch и probe

### Fullmatch

```text
fullmatch(component, input)
```

Проверяет, что component принимает весь переданный вход. Это операция parsing.

### Probe

```text
probe(component, raw) → candidate occurrences + spans
```

Проверяет наличие component в некотором фрагменте RAW. Это операция поиска и диагностики.

`probe` может использоваться для:

- поиска ближайших parser candidates;
- определения envelope/payload boundaries;
- выбора anchor для center-out;
- выбора suffix для RTL;
- независимой проверки части grammar.

**Найденный через `probe` Composite не означает `covered`.** Доказан только конкретный фрагмент и конкретный узел.

## 4. LTR — left-to-right

### Назначение

Стандартное последовательное исполнение grammar слева направо.

```text
RAW
├── подтверждённый prefix
└── место сбоя + remaining input
```

### Результат mismatch

```text
strategy = ltr
matched_prefix
failing_path
failed_input
remaining_input
confidence
```

`matched_prefix` формируется успешно завершёнными узлами выбранного пути, а не предположением модели.

### Статус

LTR используется:

- для обычного deterministic parsing;
- для positive/negative examples;
- для regression;
- для global dispatch;
- для publication;
- для финального `covered`.

## 5. RTL — right-to-left

### Назначение

Диагностика с устойчивого правого края или известного suffix.

```text
RAW
├── remaining prefix + место сбоя
└── подтверждённый suffix
```

### Результат mismatch

```text
strategy = rtl
matched_suffix
failing_path
failed_input
remaining_prefix
confidence
```

### Применение

RTL полезен, когда:

- envelope повреждён или неизвестен;
- payload или завершающая grammar сохранилась;
- нужно доказать пригодность правой ветки без повторного исследования всей RAW.

Начальная точка обязана быть обоснованной: известный suffix, Literal, stable anchor или ближайший parser candidate. Произвольный поиск справа налево по всем подстрокам запрещён.

Успешный suffix не отменяет неизвестную левую область и не даёт `covered`.

## 6. Center-out

### Назначение

Диагностика от устойчивого anchor в обе стороны.

```text
RAW
├── left remainder
├── anchor
└── right remainder
```

Пример anchor:

```text
%ASA-4-106100:
```

После подтверждения anchor executor независимо расширяет совпадение:

```text
влево  → envelope
вправо → payload
```

### Результат

```text
strategy = center_out
anchor
anchor_span
matched_left
matched_right
remaining_left
remaining_right
failing_path_left
failing_path_right
confidence
```

### Применение

Center-out полезен для:

- выбора Family по stable message ID;
- независимой проверки payload при повреждённом envelope;
- локализации дефекта слева или справа от известной конструкции;
- ограничения исследования только непокрытой области.

Anchor должен быть достаточно специфичным. При нескольких допустимых anchors или несогласованных границах результат остаётся `candidate`.

## 7. Outside-in

### Назначение

Диагностика одновременно с двух сторон: prefix слева и suffix справа.

```text
matched prefix + неизвестная середина + matched suffix
```

Пример:

```text
<123>Feb 12 ??? 14:01
```

Возможный результат:

```text
matched_prefix = <123>Feb 12
matched_suffix = 14:01
unparsed_middle = ???
```

### Результат

```text
strategy = outside_in
matched_prefix
matched_suffix
unparsed_middle
failing_path_left
failing_path_right
confidence
```

### Применение

Outside-in полезен для:

- неожиданной середины;
- одновременного доказательства envelope и завершающей grammar;
- сужения неизвестной области без исследования всей RAW;
- сравнения LTR и RTL-диагностики одного candidate.

Наличие prefix и suffix не даёт права игнорировать `unparsed_middle`.

## 8. Комбинирование стратегий

Стратегии могут дополнять друг друга:

```text
LTR mismatch
→ probe устойчивых candidates
→ center-out от stable anchor
→ outside-in для сужения неизвестной области
→ минимальное исправление grammar
→ обязательная повторная LTR-проверка
```

RTL и center-out также могут запускаться независимо, если заранее известны подходящие candidates и anchors.

Диагностические стратегии не должны порождать новую grammar автоматически. Их результат — доказательства и ограничения для исследования.

## 9. Согласование фрагментов

Диагностические совпадения считаются единым candidate path только если:

1. Spans не пересекаются, кроме явно разрешённой вложенности.
2. Порядок узлов соответствует grammar.
3. Границы фрагментов согласованы.
4. Captures не конфликтуют.
5. Используется один допустимый parser route.
6. Нет альтернативной сборки с теми же доказательствами, которую executor ошибочно выбрал как единственную.

Если осталась неизвестная область, результат является диагностированным неуспехом, а не частичным `covered`.

## 10. Acceptance

Для любого изменения grammar обязательны:

- стандартное LTR-исполнение всех positive examples;
- LTR-отклонение negative examples;
- regression всех зависимых parsers;
- отсутствие global ambiguity;
- повторный LTR `covered` после публикации.

Дополнительные стратегии проверяются отдельно:

- их spans соответствуют фактическим совпадениям;
- они не выдают `candidate` за `confirmed`;
- они не превращают частичное покрытие в успех;
- они не меняют captures или смысл parser path;
- их диагностика воспроизводима без модели.

**Итог:** LTR остаётся стандартом parsing. RTL, center-out и outside-in расширяют только поиск и диагностику, а финальное доказательство разбора всегда возвращается к единому LTR-результату.
