# R045 — Промежуточный отчёт о гипотезах дорогих parser-траекторий

> Дата: 2026-12-01. Это не отчёт о завершённом исправлении. Здесь фиксируются конкурирующие объяснения и эксперименты, которые могут их опровергнуть. Прогоны остановлены; новые механики не внедряются.

## 1. Исходные наблюдения

- Завершённые Cisco/Symantec/Unix проходят coverage, replay и flat/DAG parity.
- Cisco R044 дешевле R043 на 49,2% tokens и R041 на 9,2%; структура также компактнее.
- На новых corpus отдельные observations стоят 0,5–2,4 млн tokens и 10–30 model calls.
- В compact log CommuniGate 13 были 7 `execute_grok` и 36 `execute_grok_parser` до сохранения результата.
- Частые repairs: `parser_not_persisted`, `contract_source_mismatch`, `invalid_response`, Grok validation.
- Полной исходной trace с аргументами failed attempts нет. Phoenix/Arize и LangSmith tracing не настроены.
- Warmed trace CommuniGate 13 с уже сохранённой Family стоил 5 calls / 248 576 tokens и не воспроизводит исходную проблему.

Следовательно, сейчас можно ранжировать гипотезы, но нельзя честно объявить единственную первопричину.

## 2. H1 — Недостаточная локализация следующего действия

**Гипотеза.** После failed execution модель получает отрицательный результат, но недостаточно конкретный переход к failed layer/atom и следующему минимальному эксперименту. Поэтому она изменяет parser вслепую.

**За.**

- Промпт уже требует `diagnose_parser`, но длинные переборы всё равно происходят; одной инструкции недостаточно.
- `execute_parser_revision` и `execute_grok_parser` возвращают execution/validation, но не вызывают diagnosis автоматически.
- Diagnosis существует отдельным tool, поэтому связь зависит от выбора модели.

**Против / альтернативы.**

- В исходной строке мог быть вызван `diagnose_parser`, а его результата было недостаточно.
- Проблема может быть в качестве matched/residual, sibling attempts или candidate ranking, а не в отсутствии вызова.
- Модель может игнорировать уже точную diagnosis.

**Проверка.** На чистой pre-line-13 Registry восстановить последовательность: был ли diagnosis вызван, что именно он вернул, менялся ли после него только failed layer. Если точная diagnosis была в контексте, а модель продолжила менять unrelated layers, H1 в формулировке «не хватало информации» опровергается; остаётся проблема следования информации.

**Приоритет / уверенность.** Высокий приоритет проверки; средняя уверенность.

## 3. H2 — Whole-parser API провоцирует пересборку вместо атомарного изменения

**Гипотеза.** `execute_grok_parser(layers, patterns, raw)` требует полный parser в каждом вызове. Для модели это делает естественной траекторию «пересобрать всё и проверить», а не «изменить один атом и проверить его в известном composition».

**За.**

- Стоимость и сложность каждого tool call растут с размером layers/patterns.
- В R044 уже добавлен компактный `execute_parser_revision` для saved parser, но нет симметричного execution draft revision по ID.
- Пользовательская модель строит сложное из атомов; whole-parser retry не отражает эту модель явно.

**Против / альтернативы.**

- Полный parser необходим для финальной проверки; API само по себе не заставляет вызывать его 36 раз.
- Модель могла менять только один pattern внутри полного JSON — тогда механика уже атомарна по смыслу, хотя и не по представлению.

**Проверка.** Сравнить аргументы последовательных `execute_grok_parser`: сколько layers/patterns реально изменилось. Если большинство retries переписывает несколько слоёв или одни и те же аргументы, H2 усиливается. Если меняется один failed atom, первопричину надо искать в качестве diagnosis или regex решении.

**Приоритет / уверенность.** Высокий приоритет; средняя уверенность.

## 4. H3 — Дублирование parser JSON в Response создаёт repairs

**Гипотеза.** Модель сохраняет правильный parser, затем заново генерирует его в финальном Response с небольшими отличиями. Exact persistence check отклоняет Response и вызывает дополнительный model cycle.

**За.**

- Это самый частный resolved feedback в Cisco, Unix, Solaris и CommuniGate.
- Validator сравнивает patterns/layers/stages/record_schema/constraints с SQLite буквально.
- Saved-parser reference устранил бы целый класс расхождений по представлению.

**Против / альтернативы.**

- `parser_not_persisted` может означать, что модель вообще не сохранила parser или сохранила другую revision.
- `contract_source_mismatch` относится к structure ↔ record_schema и не исчезнет только от parser reference.
- `invalid_response` и Grok validation потребуют отдельных исправлений.

**Проверка.** Для существующих feedback сравнить Response и saved revision по `persistence_details`: отличие только в JSON drift, отсутствующий save или реально другой parser. Затем на одинаковых observations сравнить full JSON и reference. Если большинство mismatches возникает до save или меняет исполнение, H3 объясняет лишь меньшую часть repairs.

**Приоритет / уверенность.** Высокий приоритет; высокая уверенность в механизме для части случаев, не во всех.

## 5. H4 — Semantic retrieval не всегда ставит правильного кандидата первым

**Гипотеза.** Модель тратит циклы на неправильную ближайшую Family/Grok, а правильный кандидат либо ниже в top-k, либо отсутствует. Neighborhood увеличивает контекст, но не всегда улучшает выбор.

**За.**

- Semantic search — первый шаг минимальной траектории; ошибка здесь распространяется на все последующие actions.
- Neighborhood содержит много похожих constructions и descriptions.
- Top-k сократил output, но не доказал precision ранжирования.

**Против / альтернативы.**

- Для действительно новой строки правильной Family ещё нет; долгий new-family research тогда ожидаем.
- Модель может получить правильного кандидата первым, но не использовать его из-за слишком строгого fullmatch.
- Warmed trace показывает быстрый reuse, когда Family уже существует и найдена.

**Проверка.** Для каждой дорогой observation записать rank правильной Family, порядок executions и score. Метрики: correct-family rank, number of wrong candidates tried, tokens до первого правильного execution. Если правильный кандидат первый, H4 не объясняет основную стоимость.

**Приоритет / уверенность.** Средний приоритет; низкая/средняя уверенность.

## 6. H5 — Каждая lexical-вариация исследуется без достаточного sibling context

**Гипотеза.** Новый observation начинается с одной RAW и Registry, но без компактного сравнения с evidence предыдущих revisions. Поэтому optional tail, TLS или другой outcome приводит к полному исследованию и новой revision с нуля.

**За.**

- CommuniGate login получил несколько revisions для TLS/no TLS и разных failure tails.
- Промпт поддерживает revision существующей Family, но не формирует diff новой RAW против sibling evidence автоматически.
- Новый `run_observation` получает новый message history; предыдущая model trajectory не переиспользуется.

**Против / альтернативы.**

- Некоторые строки действительно имеют разную грамматику и требуют отдельной revision/Family.
- Передача большого числа sibling evidence может увеличить tokens вместо сокращения.
- Diagnosis уже содержит часть structural context.

**Проверка.** Для одинаковой новой вариации сравнить текущий prompt и компактный sibling diff: matched prefix, новый suffix, изменения captures, минимальный набор positive/negative evidence. Acceptance: меньше model calls без catch-all и без потери прежней Evidence.

**Приоритет / уверенность.** Высокий приоритет для revision cost; средняя уверенность.

## 7. H6 — Длинная trajectory деградирует следование контракту

**Гипотеза.** С ростом числа model/tool cycles увеличивается вероятность malformed Response, потери saved revision и повторения уже испробованных аргументов. Возникает положительная обратная связь стоимости: ошибка → repair → больше контекста → ещё ошибки.

**За.**

- Repairs и длинные observations сосуществуют.
- Model tokens учитывают накопленный контекст каждого следующего call, поэтому поздние циклы особенно дороги.
- Повторные tool names видны в дорогих runs.

**Против / альтернативы.**

- Сложные строки одновременно вызывают и больше вызовов, и больше ошибок; корреляция не доказывает деградацию.
- Без per-call messages нельзя отличить деградацию от исходной сложности.
- Temperature=0 не исключает variability длинного контекста.

**Проверка.** Сохранять per-call sequence и аргументы. Измерить duplicate-call rate и Response/repair rate по номеру model call. Сравнить одинаковую задачу с компактным и полным контекстом. Если ошибки равномерны с первого вызова, H6 не является основной причиной.

**Приоритет / уверенность.** Средний приоритет; низкая уверенность до traces.

## 8. H7 — Модель использует execution как search из-за отсутствия промежуточной памяти о попытках

**Гипотеза.** Даже внутри одного observation модель не имеет компактного machine-readable state: что уже испробовано, чем attempts отличаются и почему отклонены. Она повторяет похожие попытки вместо сужения пространства.

**За.**

- Длинные серии одного tool совместимы с отсутствием явного attempt state.
- История messages содержит все результаты, но не обязательно доступную модели сводку различий.
- Простой список `failed atom → tried definition → result` мог бы быть дешевле полного контекста.

**Против / альтернативы.**

- Полная history формально уже содержит attempts; дополнительная память может их лишь дублировать.
- Повторы могут иметь разные аргументы и быть рациональным поиском.
- Ограничение attempts без улучшения state может просто увеличить uncovered.

**Проверка.** Вычислить exact/near-duplicate arguments и отсутствие новой диагностической информации между attempts. Затем сравнить trajectory с компактным attempt ledger. Если attempts уже уникальны и сужают residual, H7 слабая.

**Приоритет / уверенность.** Средний приоритет; низкая/средняя уверенность.

## 9. Антигипотеза — «просто ограничить число попыток»

Это не решение первопричины. На CommuniGate 13 успешный parser появился после длинной серии calls; жёсткий лимит на 3–5 attempts мог бы оставить строку непокрытой.

Ограничение допустимо позже как защита бюджета с явным failed feedback и продолжением corpus, но только после того, как trace покажет, какие attempts действительно бесполезны. Оно не должно подменять diagnosis, revision mechanics или saved-parser contract.

## 10. Минимальная программа проверки

Никакие эксперименты сейчас не запущены.

### Этап A — сначала наблюдаемость

- Сохранять полную JSONL trace каждого observation: messages, tool args/results, diagnosis, response, repairs и tokens.
- Восстановить чистый pre-line-13 Registry только во временной копии.
- Проверить отсутствие последующих Families и embeddings, иначе reproduction будет warmed.

### Этап B — одна чистая causal trace

Для CommuniGate 13 записать:

- semantic candidates и их ranks;
- каждый execution и diff аргументов;
- наличие и содержимое diagnosis;
- первый failed layer и эволюцию matched/residual;
- момент появления правильного атома и причину последующих retries;
- save и финальный Response diff.

Этого достаточно, чтобы отбросить часть H1/H2/H4/H7, не меняя систему вслепую.

### Этап C — минимальные контролируемые сравнения

После первопричины выбрать одну механику за раз и проверять на одной и той же чистой выборке:

1. execution → diagnosis linkage;
2. compact sibling diff для minimal revision;
3. saved-parser reference;
4. per-tool cost/duplicate metrics.

Для каждого сравнения фиксировать coverage, Families/revisions/Grok, model calls, tokens, repairs и replay parity. Улучшение только tokens при росте uncovered или catch-all не считается успехом.

## 11. Текущая рабочая последовательность после проверки

Предварительная, не утверждённая как исправление:

`search → execute closest → inspect exact failure → diagnose if needed → minimal revision → validate old+new evidence → save → execute saved revision → return saved reference`

Эта последовательность сохраняет простые блоки и композицию. Какие связи между блоками нужно сделать детерминированными, а какие оставить модели, следует решить по чистой trace, а не по количеству tool names в compact log.


## 12. Подтверждённые результаты реализации

Этот раздел содержит фактические результаты после гипотез и не отменяет необходимость полного S0/S1/P2 comparison.

### Causal trace и baseline

Чистая pre-line-13 trace `9b7735540d38477d8c371c3f6cfcce3d` показала:

- правильный parser был построен с первого `execute_grok_parser`;
- `evaluate_candidate` затем проверил прежнюю `account_login` Family по schema новой IMAP failure Family;
- пустой `baseline.record_schema` молча подставил candidate schema и вызвал ложные `missing_required_field: service/session_id/domain`;
- финальный Response дополнительно отличился от сохранённых pattern descriptions и вызвал `parser_not_persisted`.

Исправления:

- `ParserBaseline.family_id + revision` загружает прежние parser, schema, constraints и Evidence из Registry;
- `Response.parser = {family_id, revision}` после saved execution подставляет точные parser и record_schema вместо повторной генерации;
- полная JSONL trace сохраняет model/tool messages, arguments/results, repairs, response и per-tool metrics.

Regression tests подтверждают разные schemas у candidate и saved baseline, hydration saved parser и отсутствие missing-reference acceptance.

### Fixed CommuniGate 13

Run после fixes: `6f560e003ba244df931b078c01185aba`.

- `runner_feedback=[]`;
- `evaluate_candidate`: 1 вместо 2;
- `save_parser_family`: 2 вместо 3;
- ложного baseline regression и `parser_not_persisted` нет;
- исследование завершено и сохранено.

Стоимость не улучшилась: 21 model call / 1 594 535 tokens против исходных 18 / 1 470 103. Модель сделала 14 `execute_grok`. Исправление repairs доказано, снижение tokens на этом run не доказано.

### Checkpoint

После каждых 10 tool calls `before_model` middleware добавляет attempt ledger и требует блок `MEMORY`: текущий parser, failed layer, отклонённые attempts, новая информация и следующее минимальное действие. Отдельный model call не создаётся. Событие записывается в trace. На lifecycle P2 модель действительно записала MEMORY после `TRAJECTORY_CHECKPOINT:10`.

### Coordinator и dispatch-driven grouping

Реализованы isolated worker DB, candidates, durable manifest, attempts/resume, coordinator-only merge, Grok dedup/remap, global revisions, scoped feedback, semantic indexing и global replay.

Drain3 удалён после подтверждённой фрагментации. Холодный старт использует structural fingerprint с нормализацией timestamp/values и сохранением message IDs. После каждого merge pending lines заново проходят global dispatch и regroup; started groups и их metrics не перетасовываются.

Smoke runs S1 и P2 на lifecycle завершились с `ok=true`, но выявили и подтвердили стоимость плохой статической группировки. Эти runs не используются как cost baseline.

### Текущий Cisco S1 — промежуточно

Первые две large groups завершились:

| Метрика | Group 1 | Group 2 |
|---|---:|---:|
| Строк | 772 | 744 |
| Model calls | 17 | 17 |
| Tokens | 702 140 | 693 856 |
| Research per group | 1 | 1 |

После merges очередь сократилась от 19 до 15 groups. На том же начальном участке sequential S0 уже использовал 43 calls / 1 839 189 tokens на 3 исследования. S1 на этих двух groups использовал 34 calls / 1 395 996 tokens. Это промежуточные данные, не acceptance и не доказательство итоговой экономии.


## 13. Cisco S0 — завершённый baseline R045

Sequential R045 (`research/r045-cisco-s0.db`) завершён и проверен:

- 1763/1763, `ok=true`, replay 1763/1763 без model calls;
- 3 Families, 9 revisions, 19 Grok, 9 research;
- 119 model calls, 5 758 747 tokens, 1325,529 с initial;
- replay 29,673 с;
- flat/DAG captures and residual mismatch=0;
- quality/adapter/Registry issues=0, open/blocking feedback=0.

Против R044 clean-2: tokens −29,7%, revisions 10 → 9, Grok 24 → 19, research 10 → 9. Это новый сильный baseline для оценки S1/P2, а не R043.

Initial summary/progress сохранены с суффиксом `-initial`; текущие summary/progress относятся к replay. Полные observation traces находятся в `research/r045-cisco-s0.traces.jsonl`.

S1 и P2 продолжаются, их итоговые acceptance и cost comparison ещё не готовы.


## 14. Verified merge и envelope recovery

Последующие acceptance checks выявили два независимых дефекта:

1. Coordinator сначала не выполнял global ambiguity gate после каждого merge. Добавлены backup, полный dispatch и rollback при `ambiguous_global_dispatch`; regression test подтверждает восстановление Registry.
2. `reuse_envelope` проверял только payload capture и мог заменить envelope с полем `host` на envelope с `hostname`. В результате DAG publication получал `missing_required_field:host`. Теперь reuse требует сохранения **всех captures исходного envelope**. Regression test запрещает reuse с потерей любого capture.

Дополнительно:

- transient merge errors повторяются до 3 раз с backoff без нового model research;
- resume различает transient merge error и cross-family/contract error;
- `research_failed` закрывается только после фактического global coverage;
- suite: **110 passed**.

### P2 после recovery

- 1763/1763, `ok=true`, ambiguous=0, uncovered=0;
- replay 1763/1763 без модели, 29,372 с;
- flat/DAG captures and residual mismatch=0;
- quality/adapter/Registry issues=0, open/blocking feedback=0.

При этом структура не минимальна: 10 Families, 14 revisions, 131 Grok и 16 531 549 tokens против R044 3 / 10 / 24 и 8 195 811 tokens. Поэтому P2 проходит correctness acceptance, но не acceptance минимальной структуры/стоимости.

S1 требует дополнительной revision для overlap и последних uncovered variants и ещё не завершён.


## 15. Финальное сравнение S0 / S1 / P2 и статус acceptance

| Метрика | R044 | S0 sequential R045 | S1 coordinator 1 worker | P2 coordinator 2 workers |
|---|---:|---:|---:|---:|
| Coverage | 1763/1763 | 1763/1763 | 1763/1763 | 1763/1763 |
| Families | 3 | 3 | 11 | 10 |
| Parser revisions | 10 | 9 | 14 | 14 |
| Grok constructions | 24 | 19 | 116 | 131 |
| Model calls | 141 | 119 | 362 | 364 |
| Total tokens | 8 195 811 | 5 758 747 | 16 409 817 | 16 531 549 |
| Replay без модели | 60,321 с | 29,673 с | 28,452 с | 29,372 с |
| Flat/DAG mismatch | 0 | 0 | 0 | 0 |
| Quality/adapter issues | 0 | 0 | 0 | 0 |
| Open/blocking feedback | 0 | 0 | 0 | 0 |

### Что подтверждено

- S0 — лучший результат: минимальная структура и минимальная стоимость исследования.
- S1 и P2 прошли correctness acceptance: coverage, replay, parity, Registry/quality/feedback checks.
- P2 против S1: **+0,74% tokens**, то есть ограничение P2 <= S1 +20% выполнено.
- Полный тестовый suite: **110 passed**.
- CommuniGate 13 покрывается без ложного baseline regression и `parser_not_persisted`.
- Полная trace, per-tool metrics и checkpoint MEMORY реализованы.
- Coordinator, isolated DB, durable manifest, merge, recovery и global ambiguity rollback реализованы.

### Что не выполнено

Acceptance «без роста Families/Grok относительно R044» не выполнен. S1 даёт 11 Families / 116 Grok, P2 — 10 / 131 вместо 3 / 24. Tokens S1/P2 также примерно в два раза выше R044 и почти в три раза выше S0.

Set cover по фактическому execution показал, что удаление candidates не решает проблему: для полного coverage нужно около десяти разных Families. Все 116/131 Grok definitions уникальны, поэтому точная дедупликация имён тоже не помогает. Основная причина — создание новых Families для вариантов одного message ID вместо минимальных revisions и слишком специфичные атомы.

Длительности runs нельзя честно сравнивать как wall-time speedup: S1/P2 проходили остановки, retries и verified recovery. Поэтому параллельное ускорение не доказано, хотя P2 действительно выполнял независимые groups одновременно.

### Итог

Correctness и восстановление после ошибок работают. Минимальная структура и стоимость — нет. Следующий этап должен менять саму модель формирования Families: canonical dispatch по stable message ID, revisions вместо новых Families и объединение близких атомов, а не дальнейший retry существующих candidates.


## 16. Merge-time prevention и границы post-hoc recovery

После исходного S0/S1/P2 comparison были проверены два дополнительных направления. Их результаты не меняют исходные research token metrics.

### Post-hoc recovery

Acceptance-driven dedup был исправлен: явная база, свежий DAG, обновление dependencies, rollback одной замены, durable resume и сравнение captures/residual всего corpus.

| Recovery snapshot | Families | Revisions | Grok | Coverage/replay | Flat/DAG mismatch |
|---|---:|---:|---:|---:|---:|
| S1 compact | 3 | 11 | 34 | 1763/1763 без модели | 0 |
| P2 compact | 3 | 10 | 19 | 1763/1763 без модели | 0 |

P2 проходит порог R044=24 Grok, S1 не проходит. Replay занял 12,918 с и 13,476 с соответственно; Registry/adapter/ambiguity/blocking issues отсутствуют.

Это **не снижение стоимости исследования**: S1/P2 уже потратили 16 409 817 и 16 531 549 tokens. Длительный pairwise search остановлен и не должен заменять исправление research/merge trajectory.

### Merge-time prevention

`merge_candidate` теперь:

- выбирает revisions до импорта Grok;
- проверяет существующие global revisions на candidate evidence;
- переиспользует revision при совпадающих schema/constraints и captures/residual;
- импортирует Grok только для действительно новой revision.

Offline replay сохранённых candidates без модели дал:

| Offline merge | Families | Revisions | Grok | Coverage |
|---|---:|---:|---:|---:|
| S1 cold mergefix | 3 | 11 | 92 | 1763/1763 |
| P2 cold mergefix | 3 | 10 | 106 | 1763/1763 |

Ранее canonical-base содержал 116/131 Grok. Исправление устраняет импорт недостижимых constructions, но equivalent saved revisions в этих холодных merges не найдено. Снижение research tokens этим изменением не доказано.

### Итоговая оценка

- Полный suite: **121 passed**.
- P2 <= S1 +20% tokens выполнен для исходных runs: +0,74%.
- CommuniGate 13, traces, tool metrics, Response reference и baseline hydration остаются исправленными.
- S0 остаётся лучшим исследовательским результатом: 3 Families / 9 revisions / 19 Grok / 5 758 747 tokens.
- Общий acceptance R045 по минимальности обоих coordinator runs не выполнен: post-hoc S1 содержит 34 Grok, а холодный mergefix — 92.
- Следующая работа должна сокращать model research и создавать правильные revisions до merge, а не продолжать бесконечный post-hoc regex-перебор.


## 17. Compact sibling diff до model research

Проверка worker context подтвердила H5: worker передавал `NodeDiagnosis`, но не передавал компактное сравнение новой RAW с Evidence предыдущих revisions. Поэтому lexical variation могла запускать полное исследование без явного minimal-revision контекста.

`run_observation` теперь детерминированно добавляет `sibling_evidence_diff`:

- Family/revision берутся из `diagnosis.bundle_id`;
- выбираются до двух Evidence с максимальным общим prefix/suffix;
- в prompt передаются эталонные RAW, длины общих affixes, только `raw_change/evidence_change` и missing/additional captures;
- prompt требует сначала проверить minimal revision существующей Family и не считать одну lexical variation основанием для new_family;
- diff сохраняется в `observation_start` полной trace.

Механика общая для sequential S0 и coordinator workers, отдельного model call не создаёт. Lifecycle test подтверждает выделение ` via TLS tunnel` как изменённого suffix; prompt integration test подтверждает передачу diff в том же HumanMessage. Полный suite: **122 passed**.

Снижение tokens пока не заявляется: для него нужно контролируемое сравнение одинаковых чистых observations с diff и без diff с метриками calls/tokens, revisions/Grok, coverage и regression. Дорогой Cisco run в этом этапе не запускался.


## 18. Controlled A/B sibling diff — отрицательный cost result

A/B выполнен на одинаковых копиях Registry с `login_result@1` и Evidence `<34>alpha`. Новый RAW: `<34>alpha via TLS tunnel`; diagnosis depth=2, failed layer=`login_result`, sibling span=` via TLS tunnel`.

Первые попытки были прерваны перезапуском VPN и не включены в сравнение. В `ChatDeepSeek` добавлен штатный SDK `max_retries=5`; неподдерживаемый `RunnableRetry` wrapper удалён, поскольку он не имеет `bind_tools`.

| Вариант | Model calls | Total tokens | Tools/результат |
|---|---:|---:|---|
| Без sibling diff | 8 | **247 600** | Правильный optional `TRANSPORT` с первого candidate |
| Sibling diff v1 | 9 | **280 714** | +13,4%; та же грамматика, дополнительные old-Evidence и negative probes |
| Sibling diff v2 | 10 | **322 949** | +30,4%; другая, более общая грамматика `PROTOCOL/CHANNEL` |

Все варианты создали `login_result@2` и покрывают старую и новую RAW без ambiguity/open feedback. `plain TCP` не покрывается. При этом v2 не сохранил точную структуру контрольной грамматики: literal `TRANSPORT=TLS tunnel` был заменён на более общие `PROTOCOL/CHANNEL`, поэтому результат нельзя считать эквивалентным улучшением.

Trace v1 показал не blind retries, а дополнительные регрессионные проверки. Попытка убрать повторный old-Evidence execution через prompt v2 увеличила траекторию ещё сильнее. Дальнейшая подгонка prompt по одному synthetic observation остановлена.

Выводы:

- один A/B не доказывает общий вред механики, но **не даёт основания включать её в cost-critical production trajectory**;
- sibling diff переведён в opt-in `PARSER_SIBLING_DIFF=1`, по умолчанию отключён;
- diff не создаётся при `depth=0` без captures/matched, чтобы не подставлять Evidence случайной Family при полном envelope mismatch;
- lifecycle и prompt integration tests сохранены; полный suite: **123 passed**;
- дальнейшая оценка sibling diff возможна только как отдельный controlled experiment на боевых variants, не как предполагаемая гарантия экономии.


## 19. Grok-weighted set cover на исходных Cisco candidates

Критерий `disjoint_cover` изменён с минимума revisions на минимум уникальных Grok definitions; число revisions используется как tie-breaker. Regression test проверяет выбор двух revisions с общим Grok вместо одной revision с двумя уникальными Grok.

Offline merge исходных candidates на всех 1763 Cisco RAW:

| Run | Families | Revisions | Grok | Coverage/ambiguity |
|---|---:|---:|---:|---:|
| S1 | 3 | 11 | 92 | 1763/1763, ambiguity=0 |
| P2 | 3 | 10 | 106 | 1763/1763, ambiguity=0 |

Counts совпали с прежним mergefix: среди фактических candidates не нашлось альтернативного disjoint cover с меньшим числом Grok. Изменение критерия корректно по acceptance, но не является самостоятельным улучшением этих snapshots.

## 20. Cisco line 201 A/B sibling diff

Для боевого A/B восстановлен pre-line-201 Registry из S0 revisions строк 1, 21, 25, 31 и 104: 5 revisions, 17 Grok. Более поздние revisions отсутствуют; RAW line 201 (`Deny protocol 47...`) не покрывается. Diagnosis depth=2, failed node=`acl_deny`.

| Вариант | Model calls | Total tokens | Saved revision |
|---|---:|---:|---|
| Без sibling diff | 15 | **797 473** | `106023@4` |
| С sibling diff | 13 | **636 994** | `106023@4` |

Sibling diff дал **−20,1% tokens и −2 model calls**. Ветка без diff использовала `probe_format`, два `try_parse` и два `save_parser_family`; ветка с diff обошлась одним save и не уходила в codec pipeline.

Качество проверено отдельно: у обеих веток layers, Grok definitions и record_schema совпали с исходной S0 `106023@4`; constraints различаются только описаниями. Replay строк 1–201: uncovered=[], ambiguity=[], open feedback=0 в обеих ветках.

Это боевой spot result, но ещё не corpus-wide экономия. Запущен отдельный полный sequential Cisco S0 с `PARSER_SIBLING_DIFF=1`; до его завершения механика остаётся opt-in. Полный suite перед run: **124 passed**.


## 21. Полный Cisco S0 sibling run — итоговое сравнение

Завершён независимый sequential run `research/r045-cisco-s0-sibling.db` с `PARSER_SIBLING_DIFF=1`. Initial metrics сохранены в `r045-cisco-s0-sibling-initial.{summary.json,progress.jsonl}`; текущий summary относится к replay без модели.

| Метрика | S0 | S0 + sibling diff | Изменение |
|---|---:|---:|---:|
| Coverage | 1763/1763 | 1763/1763 | равно |
| Research observations | 9 | 10 | +1 |
| Families | 3 | 3 | равно |
| Parser revisions | 9 | 11 | +2 |
| Grok | 19 | 19 | равно |
| Model calls | 119 | 122 | +2,5% |
| Total tokens | **5 758 747** | **6 924 054** | **+20,2%** |
| Initial duration | 1325,529 с | 1348,061 с | +1,7% |
| Replay без модели | 29,673 с | 16,786 с | −43,4% |
| Flat/DAG mismatch | 0 | 0 | равно |

У sibling run uncovered=[], ambiguity=[], Registry/adapter issues=[], open/blocking feedback=0.

Структурные различия важнее быстрого replay:

- line 25 создала две revisions вместо одной и стоила 739 291 tokens против 523 103;
- line 201 в full run стоила 816 236 tokens против 578 107, хотя отдельный A/B давал 636 994 против 797 473;
- появилось дополнительное исследование line 1748 и `106023@7`;
- line 853 стоила 914 920 против 543 487;
- line 104 была дешевле: 622 699 против 760 856, но локальные выигрыши не перекрыли рост остальных траекторий.

Trace line 25 показал wrong-family sibling: diagnosis выбрал 106100 при RAW 106023. После запуска добавлен `stable_dispatch_mismatch`: явный `%VENDOR-severity-msg_id` должен совпадать с `constraints.msg_id`, иначе diff подавляется. Этот guard **не использовался** в завершённом full run и требует отдельной оценки; regression tests добавлены.

Итог: исходный sibling diff нельзя включать как production improvement. Он увеличил tokens и revisions, несмотря на положительный spot A/B и более быстрый replay. Default остаётся выключенным; S0 остаётся лучшим research baseline. Полный suite: **125 passed**.


## 22. Финальная acceptance matrix R045

После composite-only recovery S1 дополнительно объединил exact duplicate `ASA_IPV4__a390940e`, затем эквивалентные по полному Cisco execution composite constructions и удалил недостижимые patterns. Итог: **22 Grok** вместо 34. Каждая замена проверялась на всех 1763 RAW с captures/residual equality и rollback при отличии.

| Критерий | Финальное доказательство | Статус |
|---|---|---|
| Все тесты | Полный suite **125 passed** | Выполнено |
| CommuniGate 13 | Ложный baseline regression и `parser_not_persisted` устранены; runner_feedback=[] в fixed run | Выполнено |
| S1 coverage/replay | 1763/1763, replay без модели 12,526 с | Выполнено |
| P2 coverage/replay | 1763/1763, replay без модели 13,476 с | Выполнено |
| Ambiguity/quality/adapter/Registry/blocking | Пусто/0 для обоих compact snapshots; flat/DAG mismatch=0 | Выполнено |
| Families/Grok не выше R044 | R044: 3/24; **S1 compact: 3/22; P2 compact: 3/19** | Выполнено для recovery snapshots |
| P2 tokens <= S1 +20% | Исходные research runs: 16 531 549 против 16 409 817, **+0,74%** | Выполнено |
| Результаты и ограничения | R045 sections 16–22, R046 | Зафиксировано |

### Обязательные ограничения интерпретации

- Выполненный структурный acceptance относится к **post-hoc compact snapshots**, а не к исходным cold S1/P2 Registries (11/10 Families, 116/131 Grok) и не к холодному mergefix (92/106 Grok).
- Recovery не уменьшает уже потраченные research tokens. S1/P2 остаются примерно в три раза дороже S0; параллельное ускорение wall time не доказано.
- S1 compact имеет 11 revisions против 10 у R044; критерий ограничивал Families/Grok, а не число revisions.
- Полный Cisco sibling experiment увеличил tokens на 20,2% и revisions с 9 до 11; sibling diff остаётся выключенным по умолчанию. Wrong-family guard добавлен после run и отдельно не оценивался.
- Semantic index compact snapshots не обновлялся во время offline acceptance; перед production promotion его нужно перестроить.
- Исходный S0 остаётся лучшим исследовательским результатом: 3 Families, 9 revisions, 19 Grok, 5 758 747 tokens.
