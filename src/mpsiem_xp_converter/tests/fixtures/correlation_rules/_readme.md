# Фикстуры корреляционных правил
Каталог содержит выгрузки реальных правил корреляции MPSIEM в текстовом
DSL-формате: события `event <name>: { key: ... filter { ... } }`, запросы
`query <name>(...args) from <table> { ... }` и итоговое правило
`rule <name>: ...`.

## Где проверяются

`tests/correlation_rules/test_correlation_rules.py`

Фикстура `mpsiem_corr_rule` параметризована по всем `.txt`-файлам этого
каталога, поэтому каждый файл — отдельный кейс теста
`test_parse_correlation_rule`. Для каждого файла проверяется ровно две вещи
(обе — из `src/mpsiem_xp_converter/converter.py`):

1. `_get_correlation_formula_blocks(text, _RE_EVENT_FILTER)` находит **хотя бы
   один** блок `filter { ... }` (регулярка `_RE_EVENT_FILTER`);
2. `_RE_EVENT_NAME.findall(text)` находит **хотя бы одно** событие вида
   `event <name>:` (регулярка `_RE_EVENT_NAME`).

Точный результат трансляции правила здесь **не** сравнивается — это
smoke-проверка разбора формулы на блоках, а не golden-тест (в отличие от
`tests/fixtures/normalization_rules/test_norm_rules.yml`).

## Что за файлы

- `JS_Attack_Detected_From_External_Host.txt` — правило с двумя событиями
  (`Attack_detected_PTAF`, `Attack_detected_KSC`) и итоговым `rule ...`.
- `JS_Attack_Detected_From_External_Host_TEST.txt` — тестовый вариант того же
  правила (переименованная сущность/эмит), используется для отладки.
- `Possible_Golden_Ticket_usage.txt` — правило с несколькими событиями
  (`Groups_4627`, `Revoked_4769`, `KDC_failed_to_issue_ticket`).
- `ZVirt_Multiple_Storage_Remove.txt` — правило, где filter записан **без
  пробела**: `filter{`. Регрессия для `_RE_EVENT_FILTER` (учёт `\s*`).
- `slash_tests.txt` — минимальный кейс с экранированием кавычек и обратных
  слэшей внутри строк; проверяет корректный подсчёт скобок и обработку
  строк в `_get_correlation_formula_blocks`.

## Замечания

- Файл `_readme.md` (этот) в прогон **не** попадает: фикстура фильтрует
  только `*.txt`. Если добавить сюда не-`.txt` файл, он будет проигнорирован.
- Чтобы добавить кейс, достаточно положить новый `.txt` с корректным
  синтаксисом — тест подхватит его автоматически (параметризация по каталогу).
