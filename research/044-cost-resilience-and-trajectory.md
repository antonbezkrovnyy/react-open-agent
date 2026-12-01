# R044 — Стоимость исследования, устойчивость corpus и анализ траекторий

> Дата: 2026-12-01. Работа остановлена пользователем для анализа. Новые прогоны и дальнейшие изменения не выполняются.

## 1. Текущее состояние

- Активных background tasks и старых `corpus.py` процессов нет.
- Полностью проверены Cisco, Symantec, Juniper и Unix.
- Solaris и CommuniGate остановлены до завершения; их результаты не являются acceptance.
- Изменения R044 не закоммичены. `qwen.md` и ранее созданные визуализации не изменялись этой работой.
- Финальный полный тестовый suite: **92 passed**.

Главный вывод: сохранённые parsers исполняются корректно и дешево, а полный Cisco стал заметно дешевле. Первичное исследование незнакомых сообщений остаётся дорогим. Первопричина длинных циклов пока не доказана: полной trace исходного failed trajectory без последующих изменений Registry нет.

## 2. Реализованные изменения

### Semantic и execution path

- `semantic_search_grok_patterns` возвращает top-5, semantic Family/parser search — top-3, вместе с `total_candidates`.
- На Cisco Registry размер одного semantic Grok output сократился со 160 521 до 33 510 символов (**−79%**).
- Добавлен `execute_parser_revision(family_id, revision, raw)`: execution сохранённого parser по ID без повторной передачи patterns/layers и с schema/constraints/quality checks.
- Промпт направляет сначала на execution кандидата, полный `get_parser_family` — только при подтверждённой необходимости.
- Для одинакового message ID предпочтение отдаётся revision существующей Family.

### Устойчивость corpus runner

- Ошибки matching, diagnosis, model observation и verification записываются в `feedback` и progress; обработка продолжается со следующей строки.
- Для failed observation сохраняются model calls и tokens.
- При последующем успешном покрытии строки прежние runner feedback закрываются как recovered.
- Summary записывается до итогового исключения и содержит `ok`, uncovered, ambiguous, failures, Grok Registry и DAG adapter issues.
- Ненулевой exit сохраняется при невыполненном acceptance, но происходит после `COMPLETE` и записи summary.
- Invalid draft bundles не мешают исполнению valid published bundles; adapter issues всё равно делают acceptance неуспешным.

### Parser quality

- Исправлен `KeyError: 'input'` при diagnosis pipeline compatibility trace.
- Compatibility bundle теперь передаёт исходные codec stages в extraction quality checks.
- Значение, уже извлеченное CSV/KV/CEF codec, не считается скрытым CSV/KV/CEF только из-за разделителей в тексте.
- Проверки вложенного JSON, `ip_port`, `via_suffix` и broad terminal capture сохранены.

Regression coverage включает продолжение после model/dispatch error, recovered feedback, valid bundles при invalid draft, quoted delimiters и запрет вложенного JSON.

## 3. Завершённые acceptance runs

| Corpus | Coverage | Families | Revisions | Grok | Research | Model calls | Tokens | Initial, с | Replay без модели |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Cisco R044 clean-2 | 1763/1763 | 3 | 10 | 24 | 10 | 141 | 8 195 811 | 1837,199 | 1763/1763, 60,321 с |
| Symantec clean-3 | 997/997 | 3 | 6 | 3 | 6 | 106 | 5 959 365 | 1480,871 | 997/997, 8,609 с |
| Unix clean-1 | 143/143 | 11 | 13 | 36 | 12 | 159 | 7 959 480 | 1636,618 | 143/143, 1,477 с |
| Juniper clean-1 | 26/26 | 1 | 1 | 18 | 1 | 18 | 891 472 | 257,514 | 26/26, 0,202 с |
| Cisco prefix-35 | 35/35 | 2 | 4 | 23 | 4 | 57 | 2 984 147 | 764,387 | 35/35, 0,246 с |

Для Cisco, Symantec и Unix независимо подтверждено:

- `ok=true`, uncovered=0, ambiguous=0;
- flat/DAG captures and residual mismatch=0;
- extraction quality issues=0;
- DAG adapter issues=0, Grok Registry issues=0;
- open feedback=0, blocking feedback=0;
- replay выполнен без model calls и с нулём tokens.

Артефакты initial runs сохранены с суффиксом `-initial.summary.json` / `-initial.progress.jsonl`; текущие `.summary.json` и `.progress.jsonl` относятся к replay.

## 4. Стоимость Cisco

| Метрика | R041 | R043 | R044 clean-2 |
|---|---:|---:|---:|
| Families | 3 | 4 | 3 |
| Parser revisions | 11 | 12 | 10 |
| Grok constructions | 31 | 35 | 24 |
| Research | 11 | 12 | 10 |
| Model calls | 157 | 180 | 141 |
| Total tokens | 9 028 850 | 16 148 661 | 8 195 811 |
| Initial duration | 1974,171 с | 2567,470 с | 1837,199 с |
| Replay | 13,454 с | 18,299 с | 60,321 с |

Против R043:

- tokens **−49,2%**;
- duration **−28,4%**;
- model calls **−21,7%**;
- Families 4 → 3, revisions 12 → 10, Grok 35 → 24.

Против более дешёвого R041:

- tokens **−9,2%**;
- duration **−6,9%**;
- model calls **−10,2%**;
- revisions 11 → 10, Grok 31 → 24.

Это подтверждённое улучшение структуры и стоимости Cisco. При этом replay R044 медленнее R041/R043; текущие quality checks и dispatch требуют отдельной оптимизации, если replay latency важен.

## 5. Feedback в завершённых runs

### Cisco

9 runner feedback, все resolved: 7 `parser_not_persisted`, 1 `contract_source_mismatch`, 1 `invalid_response`. Открытого model feedback нет.

### Symantec

- 2 runner blocking (`invalid_response`, `parser_validation_failed`) resolved после независимой проверки Response.
- 1 model `ambiguous_semantics` переведён в `accepted_uncertainty`, non-blocking: смысл трёх позиционных колонок не доказан одной RAW; значения сохранены дословно, гипотеза и ограничения зафиксированы.

Ложная модельная жалоба на quoted-text gate из failed clean-2 была воспроизведена и исправлена. В accepted clean-3 она не повторилась.

### Unix

9 runner feedback, все resolved: `parser_not_persisted`, `invalid_response`, `grok_pattern_validation_failed`. Открытого model feedback нет.

Частые resolved repairs — подтверждённый источник дополнительных model calls. Утверждение, что все они вызваны именно повторным конструированием parser в Response, пока является правдоподобной гипотезой, а не доказанной первопричиной.

## 6. Остановленные незавершённые runs

Метрики ниже собраны из initial + resumed progress, а не из финального summary. Файлы не прошли acceptance и не должны выдаваться за завершённые.

| Corpus | Последняя progress line | Covered lines | Researched lines | Families | Revisions | Grok | Model calls | Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Solaris | 30/66 | 13 | 17 | 14 | 18 | 30 | 218 | 11 929 781 |
| CommuniGate | 15/24 | 3 | 12 | 8 | 13 | 51 | 211 | 14 588 925 |

### Solaris

- Остановлен после строки 30; следующая для продолжения — 31.
- В progress нет failed line events.
- Есть 1 open blocking `parser_not_persisted`, оставшийся из-за остановки во время repair.
- Resolved: 9 `parser_not_persisted`, 3 Grok validation, 1 source mismatch.
- `.summary.json` отсутствует.

### CommuniGate

- Остановлен после строки 15; следующая для продолжения — 16.
- В progress нет failed line events.
- 12 runner feedback resolved, open/blocking=0 на момент остановки.
- `.summary.json` отсутствует.

Первоначальные процессы были остановлены внешним 30-минутным wall-clock timeout, хотя активно работали. Это была ошибка конфигурации запуска, не зависание и не parser failure. Последующая остановка выполнена намеренно из-за высокой стоимости и отсутствия полной исходной trace.

## 7. Где подтверждена высокая стоимость

| Observation | Model calls | Tokens | Доля соответствующего initial run |
|---|---:|---:|---:|
| Symantec 928 | 30 | 2 395 957 | 40,2% |
| Cisco 1760 | 23 | 1 719 947 | 21,0% |
| Cisco 853 | 21 | 1 247 784 | 15,2% |
| CommuniGate 10 | 18 | 1 553 803 | partial run |
| CommuniGate 4 | 18 | 1 126 691 | partial run |
| Unix 121 | 15 | 937 982 | 11,8% |
| Unix 124 | 16 | 913 279 | 11,5% |

На ранней траектории CommuniGate 13 в compact log было видно 7 `execute_grok` и 36 `execute_grok_parser` до сохранения результата. Это подтверждает дорогой цикл проб, но сам по себе не объясняет, почему модель выбирала каждую следующую попытку: аргументы и результаты тех вызовов не сохранялись.

Symantec 928 включал 6 `execute_pipeline_parser`, 2 evaluate и save новой revision. Cisco 1760 и CommuniGate 10 также требовали большого числа model/tool cycles. Каждый цикл увеличивает контекст последующего model call, поэтому главная стоимость связана не только с размером отдельных tool outputs, но и с количеством итераций.

## 8. Phoenix/Arize и trace status

Проверено:

- глобальный `px` не установлен; CLI доступен через `npx @arizeai/phoenix-cli`;
- `PHOENIX_ENDPOINT` и `PHOENIX_PROJECT` не заданы;
- CLI использует default `http://localhost:6006`, но `project list` завершается `fetch failed`;
- LangChain/LangSmith tracing variables и API keys не заданы;
- Phoenix/OpenInference instrumentation в проекте не найдена.

Следовательно, существующих Arize/Phoenix traces для анализа нет. Server-side open-coding notes не записывались. Для будущего анализа выбрана единица **trace: одна RAW → tool calls → saved parser/Response** и identifier `coding-run:parser-trajectory-r044-2026-12-01`.

## 9. Что показала полная trace CommuniGate 13

Выполнен отдельный instrumented run на копии текущего Registry с `compact_tools=False`:

- полные tool arguments/results и Response сохранены в `research/r044-communigate-line13-warmed-trace.log`;
- DB: `.tmp_logicore/r044-communigate-line13-trace.db`;
- результат: `execute_parser_revision(syslog_mail_imap_secure_accept_failure@1)` сразу успешен;
- 5 model calls, **248 576 tokens**, около 86 секунд.

Это **warmed trace**: остановленное ранее исследование уже успело сохранить Family для строки 13. Поэтому run доказывает эффективность reuse существующей Family, но не воспроизводит исходный перебор и не раскрывает его первопричину. Использовать его как доказательство исправления нельзя.

## 10. Что пока известно и что не доказано

Подтверждено:

- acceptance и replay завершённых corpus работают;
- Cisco стал дешевле и структурно компактнее;
- ошибки отдельных строк больше не обрывают corpus;
- дорогие observations содержат много model/tool cycles и repair cycles;
- reuse уже сохранённой Family резко сокращает исследование;
- полной исходной trace с аргументами failed attempts не было.

Не доказано:

- что причиной перебора является отсутствие diagnosis, а не ошибочные/неполные tool results, неверный candidate, качество модели или другой фактор;
- что saved-parser reference устранит большинство repairs;
- что ограничение числа попыток улучшит результат, а не просто оставит больше uncovered;
- что текущая структура минимальна для Solaris и CommuniGate;
- что исправления сохранят стоимость и coverage на чистом повторном run.

## 11. Следующие решения — после обсуждения

Никакие действия из этого списка сейчас не выполняются.

1. Перед новыми production runs сохранять полную JSONL trace каждого observation: model messages, tool arguments/results, diagnosis, failures, tokens и response.
2. Восстановить чистый pre-line-13 Registry во временной копии и повторить CommuniGate 13 без последующих Families. Только после этого формулировать первопричину.
3. По фактическим trace решить, как связать `execute_parser_revision` с `diagnose_parser`: failed layer, exact input, matched/residual и следующий обоснованный action.
4. Рассмотреть saved-parser reference (`family_id + revision`) вместо повторного parser JSON в Response и оценить влияние на repairs.
5. Добавить per-tool counts и повторы аргументов в observation metrics; ограничения попыток обсуждать только после анализа причины.
6. После regression tests и чистых spot runs решить, продолжать ли Solaris со строки 31 и CommuniGate со строки 16 с сохранённых Registries или начать новые clean runs для сопоставимой стоимости.
