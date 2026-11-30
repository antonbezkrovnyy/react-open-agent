# R040 — Save-time, cross-family и registry acceptance gates единого ReAct

> Исследование выполняется после независимого разбора R039: canonical AxelNAC Registry повторялся без модели, но содержал невалидный Grok metadata, а preflight создавал пересекающиеся Families. Цель R040 — закрыть именно эти алгоритмические пробелы без разделения единого ReAct-цикла.

## 1. Перенесённые проверки

Коммит `e6b14c1 Add parser registry quality gates`.

### Grok metadata

- `storage.save_grok` исполняет dependencies и positive/negative examples до записи.
- Невалидная конструкция не попадает в SQLite.
- При неизменном definition разрешено исправление description и examples со статусом `updated`.
- Изменение definition по-прежнему отклоняется и требует нового имени.
- При сохранении Family валидные metadata кандидата синхронизируются с глобальным Registry.

### Evidence и baseline

- `save_parser_family` вызывает `grok.evaluate_candidate` до записи.
- `save_pipeline_family` использует `pipeline.evaluate_candidate` и также принимает optional baseline.
- Candidate не сохраняется при failed evidence или failed supplied baseline.

### Cross-family negative checks

`registry_quality.cross_family_issues` проверяет обе стороны для всех research revisions других Families, с выборкой до трёх evidence на revision:

1. candidate на evidence существующей Family;
2. существующий parser на evidence candidate.

Совпадение любой стороны возвращает `cross_family_overlap`, и Family не сохраняется. Пересечения revisions внутри одной Family разрешены для historical fallback; пересечения разных Families запрещены.

### Corpus acceptance

- Verify отклоняет не только uncovered, но и несколько разных Families на одну RAW.
- Перед `COMPLETE` все сохранённые Grok проходят независимый аудит examples/dependencies.
- Open blocking feedback запрещает acceptance.
- `resolve_feedback` позволяет модели явно закрыть устранённую проблему или зафиксировать обоснованную `accepted_uncertainty`.
- Prompt объясняет save gates, metadata repair, baseline и обязательное разрешение cross-family overlaps в том же ReAct-диалоге.

## 2. Regression tests

Полный набор: **43 passed**.

Добавлены проверки:

- invalid Grok examples не сохраняются;
- valid metadata repair работает при неизменном definition;
- dependencies разрешаются через уже сохранённый Registry при save (`d6564d0`) и execute/evaluate (`3eadd50`);
- failed evidence и failed baseline блокируют Family save;
- cross-family overlap блокируется в обоих направлениях;
- disjoint `equals` constraints разрешают разные Families;
- полный Registry audit находит legacy invalid examples;
- verify отклоняет ambiguous dispatch;
- open blocking feedback запрещает acceptance;
- archived tools и non-research target остаются отключёнными.

## 3. Cisco regression

Запуск на отдельной копии R020 Registry с новыми gates:

| Метрика | Результат |
|---|---:|
| RAW | 1763 |
| Покрыто | 1763 |
| Model calls | 0 |
| Uncovered / ambiguous | 0 / 0 |
| Families | 3 |
| Parser revisions | 12 |
| Grok constructions | 49 |
| Registry issues | 0 |
| Blocking feedback | 0 |
| Длительность | 41,425 с |

Артефакты: `research/r040-cisco-gates.db`, `research/r040-cisco-gates.progress.jsonl`, `research/r040-cisco-gates.summary.json`.

## 4. Negative legacy rejection

Копия канонического R039 Registry с известным невалидным `NAS_CLIENT_TYPE` прошла все четыре RAW без ambiguous, но была отклонена новым acceptance:

```text
Grok Registry validation failed:
positive_example_failed:NAS_CLIENT_TYPE:'wlan-1':no_match
```

Это подтверждает, что coverage 4/4 больше не маскирует невалидный Registry. Артефакт: `research/r040-axelnac-legacy-reject.db`.

## 5. AxelNAC clean runs

### Clean-1

Registry: `research/r040-axelnac-clean-1-retry-2.db`.

| Метрика | Первый прогон | Повтор |
|---|---:|---:|
| Покрыто | 4/4 | 4/4 |
| Families | 1 | 1 |
| Parser revisions | 3 | 3 |
| Grok constructions | 17 | 17 |
| Model calls | 50 | 0 |
| Input tokens | 1 902 033 | 0 |
| Output tokens | 85 112 | 0 |
| Total tokens | 1 987 145 | 0 |
| Длительность | 449,645 с | 0,077 с |
| Registry issues | 0 | 0 |
| Ambiguous | 0 | 0 |
| Blocking feedback | 0 | 0 |

Первый прогон использовал `freeradius_auth_login_result@3` для всех строк при повторе. Оставшийся non-blocking feedback выявил отсутствие global dependencies при standalone Grok save; это исправлено коммитом `d6564d0` и покрыто отдельным тестом.

### Clean-2

Выполняется на `research/r040-axelnac-clean-2.db`; результат и повтор будут добавлены после завершения. Clean-3 будет выполнен после clean-2 с исправлением global dependencies.
