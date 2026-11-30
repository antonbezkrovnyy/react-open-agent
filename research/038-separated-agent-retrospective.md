# R038 — Разделённый parser-агент против исходного ReAct: причины неуспеха и переносимые механизмы

> Итоговая ретроспектива экспериментов с поэтапным и unified parser-агентами. Основной вывод: исходный единый ReAct-исследователь оказался функционально сильнее новых оркестраций. Production-гарантии новой версии полезны, но должны применяться снаружи исследовательского цикла, а не дробить его.
>
> Репозиторий агента: [antonbezkrovnyy/react-open-agent](https://github.com/antonbezkrovnyy/react-open-agent/tree/baseline), ветка `baseline`.

## 1. Исходная задача и базовый результат

Требовалось довести исходный parser-агент до production-ready состояния: сохранить автономное исследование телеметрии, добавить надёжные проверки, ограничить расход токенов и обеспечить повторяемое сохранение ревизий.

Главный функциональный baseline — исходный агент, который уже умел обрабатывать Cisco corpus целиком. Повторный контрольный запуск на `fixtures/axelnac/raw.log` подтвердил:

- 4/4 записи покрыты, `uncovered=0`;
- одна Family `radius_nas_login_result`, три ревизии;
- 17 Grok-конструкций;
- первый прогон — 564 секунды;
- повторный прогон — 0,054 секунды, все записи покрыты без модели.

Проверенные captures включают PRI, timestamp, hostname, app/PID, request/session id, `Login OK` / `Login incorrect`, причину `bad password`, username, client, port, MAC и `transport=TLS tunnel`.

## 2. Что было сделано в разделённой версии

Была построена новая оркестрация на Temporal и LangChain:

```text
interpretation
→ search
→ execution
→ coverage.bind
→ decision
→ research/specification/construction
→ verification
→ independent review
→ revision/save
```

Дополнительно реализованы:

- typed Pydantic contracts с `extra="forbid"`;
- Temporal retries, heartbeat и terminal failures;
- content-addressed `revision_id`;
- evidence ledger;
- cross-family negative checks;
- capture spans и source maps;
- extraction-quality gates;
- payload anchor coherence;
- focused toolsets;
- Phoenix tracing;
- Ruff, строгий mypy и 100% line/branch coverage.

Позднее был добавлен отдельный UnifiedResearchWorkflow с одним ReAct-исследователем, но с сохранением большого составного ответа и последующих независимых проверок.

## 3. Фактические результаты экспериментов

### Cisco

Последовательный runner исполнял существующие parser на оставшихся строках и передавал в исследование только первую непокрытую RAW.

Итог последнего прогона:

- 1755/1763 покрыто;
- 3 Family, 11 revisions, 32 Grok-конструкции;
- последняя исследованная строка завершилась `invalid_model_response`;
- 8 записей остались непокрытыми.

Успешные фрагменты:

- `%ASA-4-106100` и `%ASA-5-106100` покрыты;
- ICMP-вариант `106023@2` добавил 40 записей;
- protocol 47 создан как специализированная `106023@3`;
- PIX-варианты добавили сотни записей;
- `%ASA-6-106100` получил отдельные ревизии.

Эти успехи доказывают работоспособность отдельных механизмов, но не всей исследовательской цепочки.

### AxelNAC через разделённого агента

- 3/4 покрыто;
- 1 Family, 2 revisions, 4 Grok-конструкции;
- TLS-вариант не получил валидный ResearchProposal;
- время — около 23,5 минут;
- всего — 3 161 816 tokens, из них 2 080 556 на `research.run`.

### AxelNAC через UnifiedResearchWorkflow

После серии prompt- и contract-исправлений была создана только одна ревизия из четырёх необходимых. Дальнейшие исследования были остановлены как непродуктивные.

Обнаруженные по очереди проблемы:

1. prose вместо exact structure paths;
2. повторяющиеся `locate_value`;
3. отсутствие payload anchor constraints;
4. отсутствие negative Grok examples;
5. stable event key, ошибочно объявленный dynamic.

### AxelNAC через исходного агента

- 4/4 покрыто;
- все captures прошли независимую валидацию без issues;
- повторный прогон полностью без модели.

Сравнение не является строгим бенчмарком: модельные запуски недетерминированы, а окружение и состояние Registry различались. Но функциональный вывод очевиден — исходный контур завершил задачу, новые контуры её усложнили и не завершили.

## 4. Основные причины неуспеха

### 4.1. Разрыв исследовательского состояния

Формальные inputs/outputs не передают ход рассуждения: какие baseline уже отклонены, какие границы parser проверены, какие гипотезы остались.

Старый агент работал циклом:

```text
исследование → tool calls → Response → проверка → ошибка в тот же диалог → исправление
```

Разделённая версия заменила это последовательностью независимых модельных этапов. Каждый заново строил рассуждение и повторял tool calls.

### 4.2. Чрезмерно сложный ResearchProposal

От модели требовались одновременно analysis, decision, baseline reference, SemanticSpecification и ParserCandidate. Это увеличивало вероятность структурных и семантических ошибок вместо простого Response с описанием и parser.

### 4.3. Раздутие контекста

В ReAct попадали:

- все revisions вместо latest;
- полные CandidateEvidence с traces/spans;
- повторяющиеся RAW и descriptions;
- полные baseline/specification/candidate/verification;
- широкие registry tools.

На каждом следующем шаге history отправлялась снова. Примеры фактического расхода:

- 972 139 tokens на один research workflow;
- 683 301 tokens на другой research workflow;
- 3 161 816 tokens на три AxelNAC-исследования.

### 4.4. Ошибки регрессионной семантики

Сначала baseline содержал evidence только предыдущей ревизии. Затем была ошибочно введена проверка нового candidate на всей истории Family для всех случаев.

Правильная семантика:

- `extend_layer` — candidate обязан пройти всю историю;
- `new_variant` — candidate проверяется на новых observations, а прежний parser — на evidence выбранной ревизии;
- специализированные ревизии объединяются через historical fallback.

### 4.5. Промпты не соответствовали независимым проверкам

Проверки требовали:

- exact structure paths;
- stable identifier dispatch и constraints;
- positive/negative Grok examples;
- static/dynamic classification;
- optional-field repair;
- ограничение повторяющихся tool calls.

Не все эти требования изначально присутствовали в промптах, поэтому модель сначала строила разумный parser, а затем получала отказ на одном из последующих этапов.

### 4.6. Ограничения tools и качество данных

Местами tools были чрезмерно ограничены, поэтому модели было трудно получить точную ревизию и проверить её целиком.

Одновременно существовали проблемы данных:

- fragmented Families;
- неточные descriptions;
- optional-поля без captures;
- пустые `stable_identifiers`;
- incomplete baseline evidence;
- невалидные synthetic fixtures.

Формально большой CandidateEvidence не гарантировал наличие полезной grammar и причин отказов.

### 4.7. Тесты не отражали реальную модельную надёжность

100% line/branch coverage проверяет покрытие кода, но не способность модели построить валидный parser. Маленький реальный fixture на четырёх строках оказался информативнее большого количества синтетических проверок.

## 5. Что оказалось полезным

Следующие механизмы стоит сохранить и перенести в исходного агента:

1. Независимые verification и independent review без save tools.
2. Capture provenance: абсолютные character/UTF-8 spans, source maps через вложенность и transforms, проверки overlap/duplicate/missing spans.
3. Extraction-quality gates: opaque analysis, broad capture без роли, structured-terminal bypass, payload anchor coherence.
4. Content-addressed `revision_id` и идемпотентное сохранение.
5. Полный evidence ledger и baseline ограниченный 100 samples.
6. Cross-family negative checks.
7. `coverage.bind` с проверкой exact/contains/decomposes по фактическим record values.
8. Расширенные codecs и лимиты размера, глубины, полей, regex и времени разбора.
9. Temporal только для retries, recovery, heartbeat, timeouts и progress.
10. Phoenix с фактическими token counts в приватном контуре.
11. Ruff, строгий mypy и 100% branch coverage в CI.
12. Security: локальные bindings, web opt-in через SearXNG, запрет RAW в web query, HTTP timeouts.

## 6. Что переносить не следует

- Разделённые LLM-этапы и большой ResearchProposal.
- Static-token и highest-score выбор baseline.
- Полные CandidateEvidence с дублированием traces.
- Требование проходить всю историю для специализированного `new_variant`.
- Сложные repair-циклы между разными моделями.
- Ограниченные toolsets, мешающие исследованию и самопроверке.

## 7. Рекомендуемая архитектура

```text
RAW
→ детерминированный latest + historical dispatch
→ только первая непокрытая RAW
→ один связный ReAct-исследователь со всеми research tools
→ Response
→ независимая verification
→ regression по типу extend/new_variant
→ provenance
→ cross-family checks
→ independent review
→ content-addressed revision + evidence
```

Temporal управляет retries, recovery, timeouts, progress и persistence, но не дробит исследование на отдельные модельные этапы.

## 8. План внедрения

1. Сохранить исходный ReAct-цикл без переписывания.
2. Добавить независимую verification и проверить 4 строки.
3. Подключить regression/cross-family/provenance и повторить проверку.
4. Подключить independent review и повторить проверку.
5. Измерить tokens и оптимизировать только доказанные источники расхода.
6. После AxelNAC выполнить Cisco corpus и сравнить результат с исходным baseline.

Критерии приёмки:

- AxelNAC: 4/4 и повторный прогон без модели;
- Cisco: latest + historical fallback, исследование только непокрытых строк;
- отсутствие дублей и невалидных revisions;
- Ruff, mypy и полный pytest с 100% coverage;
- снижение tokens относительно разделённой версии без потери captures и acceptance-инвариантов.

## 9. Итоговый вывод

Разделённая версия полезна как источник production-гарантий, но не как исследовательская архитектура. Основная ошибка была не в tools или модели, а в разрыве работающего ReAct-цикла, усложнении его контракта и раздувании контекста.

Правильный путь — **исходный единый ReAct-исследователь с новыми независимыми проверками снаружи**, а не дальнейшее наращивание оркестрации.
