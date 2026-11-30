# R041 — Иерархические Parser DAG и versioned Grok DAG

> Статус: **реализация и эксперименты завершены по основным acceptance**. Иерархическая композиция подтверждает reuse, immutable bundles, compatibility и failed-layer diagnosis при сохранении единого ReAct-цикла. Структура принята; эффективность по времени и токенам требует дальнейшей оптимизации и сравнения на новых источниках.

## 1. Исходный контекст

R039 показал, что один и тот же плоский ReAct может создать как рабочий, так и пересекающийся Registry. R040 добавил save-time examples/evidence/baseline checks, двусторонние cross-family checks, uniqueness на verify и полный Registry audit. В R040 clean-1 получен 4/4 и повтор без модели, а сохранённые Grok dependencies уже поддерживаются.

Оставшаяся структурная проблема:

- `parser_families` смешивает SemanticFamily, ParserNode и ParserBundle;
- envelope копируется в каждую полную Family;
- candidate сравнивается с другими как parser всей RAW;
- Grok dependencies уже исполняются, но пока остаются ссылками по имени, а не неизменным versioned DAG;
- нет явной композиции «несколько envelope roots → один payload/message leaf».

R041 проверяет архитектуру, которая устраняет причину ambiguity вместо добавления новых проверок поверх плоской модели.

## 2. Исследовательские вопросы

1. Можно ли представить разбор как иерархию envelope → payload owner → message, не разделяя ReAct на независимые LLM-этапы?
2. Можно ли переиспользовать один payload/message leaf под несколькими envelope roots без изменения его revision?
3. Дают ли pinned GrokRevision dependencies воспроизводимость и локальную регрессию только затронутых descendants?
4. Сохранятся ли captures, покрытие и повтор без модели относительно принятого R040 baseline?

Гипотезы:

- **H1:** sibling-scoped dispatch устраняет cross-family ambiguity лучше, чем глобальное сравнение полных parsers.
- **H2:** отдельные composition edges позволяют нескольким корням вести к одному листу без дублирования grammar.
- **H3:** immutable GrokRevision DAG предотвращает скрытые изменения уже опубликованных bundles.
- **H4:** исследование только failed layer уменьшает лишнюю работу модели без потери captures.

## 3. Целевые сущности

| Сущность | Обязательный смысл |
|---|---|
| `Observation` | RAW и внешние source/line/sample metadata |
| `ResearchReport` | Результат рассуждения ReAct и предложенный candidate; не является опубликованным parser |
| `GrokRevision` | Неизменная лексическая конструкция с definition, pinned dependencies, examples и revision ID |
| `ParserNode` | Стабильная структурная роль: envelope, payload owner или message |
| `ParserRevision` | Исполняемая версия узла с точными GrokRevisions, schema, constraints и evidence |
| `SemanticFamily` | Смысл события и его границы; не полный parser RAW |
| `DispatchRule` | Sibling-scoped выбор следующего узла по stable identifier/constraints |
| `ParserBundle` | Неизменная композиция точных ParserRevisions и полного Grok closure со статусом draft/validated/published/deprecated |
| `Evidence / ValidationResult` | Вход, parent context, captures, spans/provenance и issues |
| `Feedback / CorpusRun` | Ограничения и фактические acceptance-метрики |

`Registry` — сервис хранения и выбора этих сущностей, а не плоский список полных regex.

Корень — `generic_envelope`/`EnvelopeNode`, а не `generic_event`. `generic_event`, если потребуется, является результатом разбора, а не корнем.

## 4. Обязательные invariants

1. Маршрутизация конкретной RAW является деревом выбора; переиспользование узлов образует DAG.
2. У листа может быть несколько входящих composition edges. Одиночный `parent_id` недостаточен.
3. SemanticFamily не равна полному parser всей RAW.
4. ParserRevision ссылается только на конкретные GrokRevision, а не на изменяемое «latest» по имени.
5. Опубликованные GrokRevision и ParserBundle неизменны.
6. Изменение листа создаёт новую ревизию листа; переход родителя на неё — новую ревизию родителя.
7. Новый envelope с тем же payload contract создаёт новый bundle, но не новую revision payload/message leaf.
8. Изменение только composition/source mapping не меняет grammar листа.
9. Cross-family negative checks выполняются между siblings соответствующего уровня; полный RAW uniqueness остаётся финальным acceptance.
10. В dispatch попадают только published bundles, прошедшие end-to-end evidence.
11. ReAct остаётся единым диалогом; runner передаёт failed layer и parent context, а не запускает независимые LLM-этапы.
12. Grok DAG ацикличен; unknown dependencies и cycles отклоняются до публикации.

## 5. Примеры для проверки

### AxelNAC

```text
syslog_rfc3164
└── freeradius_auth
    └── login_result
        ├── базовая revision
        ├── revision с optional reason/client fields
        └── revision с TLS tunnel
```

`Login OK` и `Login incorrect` — одна SemanticFamily с dynamic `action`. TLS и optional fields — ParserRevisions, а не новые SemanticFamilies.

### Несколько корней к одному листу

```text
syslog_rfc3164@2 ─┐
                  ├─→ freeradius_auth@1 ─→ login_result@3
syslog_rfc5424@1 ─┘
```

Ожидание: два разных ParserBundle, одна SemanticFamily и тот же `login_result@3`. Дополнительный envelope должен быть явно помечен как synthetic fixture, а не как наблюдённый production-формат AxelNAC.

### Изменение Grok-листа

```text
NAS_CLIENT_TYPE@1 → NAS_CLIENT_TYPE@2
```

Старый bundle остаётся на `@1`. Для использования `@2` создаётся новая ParserRevision родителя и новый bundle; старый исполняемый результат не меняется.

### Cisco

Проверить иерархию `syslog → cisco_asa → message_id → variant`, включая siblings `106023` и `106100` и historical fallback специализированных revisions.

## 6. Этапы работ

### Этап 0. Зафиксировать исходную точку

- Не изменять артефакты R039/R040.
- Использовать завершённый R040 baseline и его captures как сравнительную точку.
- Зафиксировать текущие tests, Registry, summary и model metrics.
- Если clean-прогоны R040 ещё активны, не мешать им и не использовать незавершённые результаты как baseline.

### Этап 1. Специфицировать модель до изменения runner

Описать schemas для ParserNode, CompositionEdge, ParserRevision, GrokRevision, ParserBundle и Evidence. Отдельно зафиксировать input/output contract каждого узла и различие leaf evidence от full RAW bundle evidence.

### Этап 2. Добавить compatibility adapter

Существующие flat Families должны исполняться как compatibility bundles без миграции SQLite. Полная миграция старого Registry не входит в первый прототип.

### Этап 3. Реализовать composition runner

Выполнить envelope → payload owner → message с проверкой единственного выбора на каждом уровне, source maps и передачей payload/provenance. Исследованию подлежит только failed layer.

### Этап 4. Реализовать versioned Grok DAG

Привязать dependencies к конкретным revisions, добавить topological validation, явный cycle/unknown dependency error и revision hash от собственного definition и dependency revision IDs. Исправление metadata не должно молча менять executable definition.

### Этап 5. Перенести gates на уровни

- Собственное evidence узла до сохранения.
- Sibling negative checks в обе стороны.
- Descendant regression при изменении envelope.
- End-to-end validation перед `published`.
- Полный Registry audit и отсутствие open blocking feedback при acceptance.

Сохранить уже работающие R040 checks, не заменяя их только финальным coverage.

### Этап 6. Провести эксперименты

A. Те же четыре AxelNAC RAW через иерархический bundle.
B. Второй synthetic envelope с общим leaf и разными bundle IDs.
C. Изменение Grok-листа без изменения старого bundle.
D. Cycle и unknown dependency rejection.
E. Cross-sibling overlap rejection и разрешённый disjoint dispatch.
F. Три независимых AxelNAC clean run с повтором каждого.
G. Cisco regression через compatibility adapter, затем scoped message-level проверка.

## 7. Acceptance criteria

- Все новые unit/integration tests и существующий pytest проходят.
- Каждый уровень dispatch даёт не более одного маршрута либо явную диагностированную ошибку.
- В новых иерархических узлах envelope grammar не дублируется.
- Общий leaf сохраняет node/revision identity под разными корнями; bundle IDs различаются.
- Старый bundle остаётся исполняемым и неизменным после создания новых dependency revisions.
- Captures канонического AxelNAC не теряются и не меняют смысл; любые различия показаны явно.
- Три clean run дают 4/4, повтор каждого — 4/4 без model calls, без ambiguous и Registry issues.
- Cisco сохраняет 1763/1763 без модели через compatibility path; scoped captures сравниваются с R040 baseline.
- Open blocking feedback отсутствует; model calls, tokens и длительность записаны фактически.
- Негативные и незавершённые прогоны сохраняются и не заменяются выводом об успехе.

## 8. Non-goals

- WebUI, MP SIEM normalization/mapping, Rust и Temporal-оркестрация.
- Универсальный parser `generic_event` для всех источников.
- Полная миграция всех старых Registries в первом прототипе.
- Объявление production-готовности только по покрытию corpus.
- Перенос исследования в раздельные LLM-стадии.

## 9. Ожидаемые результаты

- Schemas и compatibility adapter.
- Composition runner и versioned Grok DAG.
- Набор unit/integration tests и fixtures AxelNAC/Cisco.
- Три clean-run summaries с повторами и фактическими метриками.
- Сравнение flat baseline и DAG по captures, ambiguity, revisions и model usage.
- Итоговое решение: принять, доработать или отклонить модель с указанием tradeoffs.

## 10. Готовый промпт для исполнителя

```text
Работай в react-open-agent/main с исследованием R041. Сначала прочти research/038-separated-agent-retrospective.md,
research/039-react-core-baseline.md, research/040-parser-quality-gates.md и этот протокол.
Не изменяй артефакты R039/R040 и не выдавай желаемый результат за фактический.

Задача: проверить иерархическую модель envelope → payload owner → message и versioned Grok DAG
при сохранении единого ReAct-цикла. Не переноси WebUI, MP SIEM, Rust или Temporal и не разделяй
исследование на независимые LLM-стадии.

Начни не с полного переписывания, а с минимального AxelNAC-прототипа и compatibility adapter
для существующих flat Families. До runner зафиксируй schemas и invariants из R041. Обязательно
поддержи несколько входящих edges к одному leaf и pinned GrokRevision dependencies.

Соблюдай порядок:
1. Baseline и characterization tests.
2. Compatibility adapter.
3. Composition runner с source maps.
4. Versioned Grok DAG с topological cycle/unknown checks.
5. Sibling/save/descendant/end-to-end gates.
6. Unit/integration experiments A–E из R041.
7. Только после зелёных tests — три AxelNAC clean run с повтором каждого и Cisco regression.

Для каждого clean run используй новую пустую БД. После первого прогона сохрани initial summary/progress,
затем повтори тот же Registry отдельно. Записывай model calls, input/output/total tokens, duration,
families, parser revisions, Grok count, Registry issues, open/blocking feedback и captures. Если token
usage недоступен, укажи это явно. Не удаляй и не скрывай failed attempts.

Критерий завершения: tests зелёные, три раза 4/4 и три повтора 4/4 без модели, ноль ambiguous и
Registry issues, Cisco 1763/1763 через compatibility path, общий leaf переиспользуется без новой
revision, старый bundle неизменен. Если критерий не выполнен, оформи отрицательный результат и
точную причину вместо объявления успеха.

Результат оформи в research/041-hierarchical-parser-dag-research.md: фактическая архитектура,
изменённые файлы, тесты, метрики, negative results, сравнение с R040 и решение принять/доработать/
отклонить модель. Обнови research/README.md только фактически полученными результатами.
```

## 11. Фактическая реализация

Коммиты `50ab29b Add hierarchical parser DAG prototype`, `94261bd Add legacy compatibility bundles`, `5f4e328 Reuse compatible envelopes in DAG adapter`, `226fec3 Honor bundle constraints in sibling checks`, `7d9b281 Add failed-layer diagnosis to ReAct`, `b25b26d Add Grok revision diagnosis` и `4af5852 Add parser lifecycle fixtures and tests`.

Добавлены:

- `dag_schemas.py` — `GrokRevision`, `ParserNode`, `ParserRevision`, `CompositionEdge`, `ParserBundle`, `Evidence` и связанные контракты;
- `dag_registry.py` — content-hash identity, pinned dependency closure, unknown/cycle rejection, immutable bundles и structural neighborhood;
- `dag_runner.py` — исполнение точной revision path, source maps, latest + historical fallback, sibling negative checks и end-to-end publication;
- `dag_adapter.py` — преобразование flat Families без миграции SQLite и compatibility bundles для pipeline/legacy без examples;
- `corpus.py --dispatch dag` — opt-in DAG dispatch; прежний `flat` остаётся по умолчанию;
- `get_parser_neighborhood` и `get_grok_neighborhood`, а также neighborhood в semantic/substring search;
- prompt, который использует parents/children/siblings/bundles для решений reuse вместо оценки одного имени или score.

Двухслойный flat Grok исполняется как `envelope → identity payload owner → message`. Pipeline и legacy Families с пустыми historical examples исполняются через compatibility bundle без миграции исходной БД.

## 12. Unit/integration эксперименты A–E

Полный набор после добавления DAG: **72 passed**.

Подтверждено:

- четыре AxelNAC RAW через adapter сохраняют captures R040 и source maps `envelope → payload → message`;
- два разных envelope roots используют один leaf revision при разных bundle IDs;
- опубликованный bundle не меняется после создания новой GrokRevision;
- unknown и cyclic dependencies отклоняются;
- cross-sibling overlap отклоняется, disjoint dispatch разрешён;
- revisions одной SemanticFamily не блокируются sibling gate и работают через latest + historical fallback;
- neighborhood показывает parents, descendants, siblings, variants и связанные bundles, включая transitive dependencies;
- legacy Family без examples исполняется через compatibility path;
- на всех 12 Cisco revisions 34/34 evidence совпадают с flat execution по captures и `ok`, без message-level mismatches;
- adapter сначала переиспользует подходящий envelope с требуемым source capture и только затем создаёт новую revision;
- identity payload-owner не участвует в overlap comparison, а итоговые captures ограничены `capture_fields` исходных layers и `record_schema`, без потери intermediate captures.

## 13. Проверенные compatibility результаты

### AxelNAC R040 repeat через DAG

Копия R040 clean-1 Registry: **4/4**, 0 model calls, 0 ambiguous, 0 Registry issues, длительность **0,053 с**. Captures совпадают с flat execution.

Артефакты: `research/r041-axelnac-repeat.db` и соответствующие progress/summary.

### Cisco через DAG

| Метрика | Результат |
|---|---:|
| RAW | 1763 |
| Покрыто | 1763 |
| Model calls | 0 |
| Ambiguous / Registry issues | 0 / 0 |
| Families | 3 |
| Parser revisions | 12 |
| Grok constructions | 49 |
| Длительность | 25,47 с |

Cisco прошёл через mixed compatibility/hierarchical path. Legacy Family с пустыми historical examples не потребовала миграции.

Артефакты: `research/r041-cisco-dag.db`, `research/r041-cisco-dag.progress.jsonl`, `research/r041-cisco-dag.summary.json`.

## 14. Clean runs

### AxelNAC clean-1

Registry: `research/r041-axelnac-clean-1.db`.

| Метрика | Первый прогон | Повтор |
|---|---:|---:|
| Покрыто | 4/4 | 4/4 |
| Families | 1 | 1 |
| Parser revisions | 4 | 4 |
| Grok constructions | 19 | 19 |
| Model calls | 54 | 0 |
| Input tokens | 2 582 423 | 0 |
| Output tokens | 102 737 | 0 |
| Total tokens | 2 685 160 | 0 |
| Длительность | 499,71 с | 0,079 с |
| Open / blocking feedback | 0 / 0 | 0 / 0 |
| Ambiguous / Registry issues | 0 / 0 | 0 / 0 |

Повтор использовал `syslog_radius_login_result@4` для всех строк.

### AxelNAC clean-2

Registry: `research/r041-axelnac-clean-2.db`.

| Метрика | Первый прогон | Повтор |
|---|---:|---:|
| Покрыто | 4/4 | 4/4 |
| Families | 1 | 1 |
| Parser revisions | 4 | 4 |
| Grok constructions | 14 | 14 |
| Model calls | 57 | 0 |
| Input tokens | 2 586 612 | 0 |
| Output tokens | 149 541 | 0 |
| Total tokens | 2 736 153 | 0 |
| Длительность | 718,552 с | 0,056 с |
| Open / blocking feedback | 0 / 0 | 0 / 0 |
| Ambiguous / Registry issues | 0 / 0 | 0 / 0 |

Повтор использовал historical fallback: revisions `@1`, `@2`, `@3` и `@4` для соответствующих строк.

### AxelNAC clean-3

Registry: `research/r041-axelnac-clean-3.db`.

| Метрика | Первый прогон | Повтор |
|---|---:|---:|
| Покрыто | 4/4 | 4/4 |
| Families | 1 | 1 |
| Parser revisions | 3 | 3 |
| Grok constructions | 17 | 17 |
| Model calls | 42 | 0 |
| Input tokens | 1 648 798 | 0 |
| Output tokens | 83 524 | 0 |
| Total tokens | 1 732 322 | 0 |
| Длительность | 434,714 с | 0,058 с |
| Open / blocking feedback | 0 / 0 | 0 / 0 |
| Ambiguous / Registry issues | 0 / 0 | 0 / 0 |

Повтор использовал `syslog_radiusd_auth_result@3` для всех строк.

### Параллельные runs

Полный ASA clean-1 первоначально остановился после 25/1763: sibling gate отклонил пересекающийся envelope новой SemanticFamily вместо его переиспользования. Это оформлено как отрицательный adapter result и исправлено в `5f4e328`: сначала выполняется envelope reuse, затем publication. Исходный failed Registry `research/r041-cisco-clean-1.db` сохранён. Повторная адаптация исходного failed Registry после исправления даёт `issues=[]`: все четыре bundle используют один envelope revision. Следующий ASA retry выявил, что sibling comparison также обязан учитывать bundle constraints (`msg_id=106100` против `106023`), а не только grammar узла. Это исправлено в `226fec3`: sibling checks исполняют bundle с полным parent context и constraints. Повторная адаптация обоих failed Registries даёт `issues=[]`. Финальный полный прогон выполняется на `research/r041-cisco-clean-1-final.db`; все предыдущие failed Registries сохранены.

Первые clean runs проверяли DAG execution и compatibility adapter: ReAct получал полный RAW и формировал flat `Response`, который затем раскладывался в DAG. В `7d9b281` добавлен `NodeDiagnosis`: deepest failed node, input, parent captures, sibling attempts и matched prefix/residual. Corpus передаёт его в тот же HumanMessage, а tool `diagnose_parser` доступен модели напрямую. Отдельный clean-4 проверяет этот контракт на живой модели; его результат ещё не считается подтверждённым до завершения и повтора.

## 15. Feedback и response recovery

Коммит `e38a31d Improve ReAct response recovery`.

Независимый разбор model/runner feedback показал:

- модель полезно сообщает не только о логах, но и об ограничениях tools: immutable metadata, unresolved dependencies, невозможность исправить examples;
- `invalid_response` на AxelNAC часто означал не повреждённый JSON, а внешний ```json fence, который требовал лишнего model call;
- `parser_not_persisted` был слишком малоинформативным и не позволял понять, какая Family и какое поле отличаются;
- latest-only persistence ошибочно отклонял legitimate historical reuse.

Внесены изменения:

- внешний Markdown fence детерминированно снимается, после чего Pydantic выполняет прежнюю строгую валидацию;
- persistence проверяет все revisions;
- `parser_not_persisted` возвращает до трёх ближайших Families и ограниченные `stored/received` diffs для `patterns`, `layers`, `record_schema` и `constraints`;
- single и batch fenced responses покрыты тестами.

Полный regression suite после изменений: **56 passed**.

В AxelNAC runs также видно, что модель правильно выбирает `new_variant`, сохраняет baseline и не ослабляет работающие слои. Runner errors не следует путать с неправильной семантикой: многие из них — contract/repair работа, а не неудачная стратегия исследования.

## 16. Полный ASA clean и повтор

Registry: `research/r041-cisco-clean-1-final.db`.

| Метрика | Clean-1 | Повтор |
|---|---:|---:|
| Покрыто | 1763/1763 | 1763/1763 |
| Research текущего запуска | 11 | 0 |
| Model calls | 157 | 0 |
| Input tokens | 8 592 488 | 0 |
| Output tokens | 436 362 | 0 |
| Total tokens | 9 028 850 | 0 |
| Families | 3 | 3 |
| Parser revisions | 11 | 11 |
| Grok constructions | 31 | 31 |
| Registry issues | 0 | 0 |
| Ambiguous | 0 | 0 |
| Open / blocking feedback | 0 / 0 | 0 / 0 |
| Длительность | 1974,171 с | 13,454 с |

Дополнительно выполнено сравнение flat и DAG execution на всех **1763 RAW**: `mismatch_count=0` по `ok` и фактическим captures. Таким образом, DAG не меняет результат разбора на текущем Registry.

## 17. Clean-4 с failed-layer diagnosis

| Метрика | Clean-4 | Повтор |
|---|---:|---:|
| Покрыто | 4/4 | 4/4 |
| Families | 1 | 1 |
| Parser revisions | 3 | 3 |
| Grok constructions | 17 | 17 |
| Model calls | 37 | 0 |
| Input tokens | 1 596 960 | 0 |
| Output tokens | 84 632 | 0 |
| Total tokens | 1 681 592 | 0 |
| Длительность | 409,718 с | 0,061 с |
| Open / blocking feedback | 0 / 0 | 0 / 0 |
| Ambiguous / Registry issues | 0 / 0 | 0 / 0 |

Повтор использовал `syslog_nas_auth_login_verdict@3` для всех строк. Это подтверждает работоспособность `NodeDiagnosis` на живой модели, а не только unit tests.

## 18. Эффективность: главная приёмка

### Cisco против R020

| Метрика | R020 | R041 clean-1 | Изменение |
|---|---:|---:|---:|
| Families | 3 | 3 | 0 |
| Parser revisions | 12 | 11 | -1 |
| Grok constructions | 49 | 31 | -18 |
| Research с моделью | 10 | 11 | +1 |
| Длительность | 2321,44 с | 1974,171 с | **-15,0%** |
| Token usage | недоступен | 9 028 850 | Сравнение невозможно |

Структурный результат лучше: меньше ревизий и Grok при том же числе Families. По времени также есть улучшение. Но дополнительное исследование и большой расход токенов не позволяют назвать алгоритм оптимальным. У R020 token usage отсутствует, поэтому **победа по токенам не доказана**.

### AxelNAC H4 против R040 clean-1

| Метрика | R040 | R041 clean-4 | Изменение |
|---|---:|---:|---:|
| Families | 1 | 1 | 0 |
| Parser revisions | 3 | 3 | 0 |
| Grok constructions | 17 | 17 | 0 |
| Research с моделью | 3 | 3 | 0 |
| Model calls | 50 | 37 | **-26,0%** |
| Total tokens | 1 987 145 | 1 681 592 | **-15,4%** |
| Длительность | 449,645 с | 409,718 с | **-8,9%** |

Clean-3 также оказался лучше R040: model calls -16%, tokens -12,8%, duration -3,3%. Но clean-1 и clean-2 были дороже по ряду метрик, поэтому variance между модельными запусками остаётся существенной. Нельзя объявлять стабильное уменьшение стоимости только по лучшему run.

## 19. Решение

**Структуру принять, эффективность доработать.**

Доказано:

- совместимость и capture parity;
- переиспользование envelope и shared leaf без новой revision;
- immutable bundles и pinned Grok dependencies;
- sibling dispatch с учётом constraints;
- neighborhood для reuse decisions;
- failed-layer diagnosis с parent context и matched prefix/residual;
- три AxelNAC clean run и clean-4 с повторами без модели;
- полный ASA clean и повтор без модели с нулём mismatches.

Не доказано:

- оптимальность по времени и токенам для всех запусков;
- стабильное уменьшение числа исследований при той же минимальной структуре;
- универсальная минимальность Families/revisions/Grok для других источников.

Следующий приоритет — не новые абстракции, а анализ стоимости каждого исследования: где возникают лишние revisions, повторные tool calls и repair cycles, и как `NodeDiagnosis` позволяет сократить их без потери captures.

## 20. GrokRevision diagnosis и synthetic fixtures

Коммит `b25b26d Add Grok revision diagnosis`.

Добавлен последний уровень диагностики:

```text
Family diagnosis
→ NodeDiagnosis
→ GrokRevision diagnosis
```

`diagnose_grok` и связанный `grok` block в `NodeDiagnosis` возвращают:

- `failing_path` от составной GrokRevision к атому;
- input и residual конкретной ревизии;
- `confidence=confirmed` для exact atomic failure;
- `confidence=candidate`, если можно предположить только composition mismatch, но нельзя честно изолировать атом.

Специально ограничен false-positive режим: если нет matched prefix, сложный составной node не обвиняет все свои атомы. На реальном R040 `Login incorrect` после исправления `grok_failures=0`, тогда как exact single-Grok node продолжает возвращать `confirmed`.

Добавлены независимые synthetic fixtures:

- `fixtures/dag/grok_cases.json` — matched/failed atomic IPv4, matched/failed composite `COMPOSITE_ACTION_IP → IPV4`;
- `fixtures/dag/composition_cases.json` — два envelope с общим leaf и payload suffix mismatch.

Полный regression suite после добавления этих fixtures и atom diagnosis: **66 passed**.

## 21. Lifecycle fixtures: поиск, сохранение, проверка и расширение

Коммит `4af5852 Add parser lifecycle fixtures and tests`.

Добавлен `fixtures/dag/lifecycle_cases.json` и `tests/test_lifecycle.py`. Они проверяют механики одной связной цепочкой:

1. Сохранение Grok и Family с исполняемыми examples и evidence.
2. Поиск Grok/Family и получение structural neighborhood.
3. Отклонение invalid positive examples, failed evidence и failed baseline.
4. Отклонение cross-family overlap и разрешение disjoint Families.
5. Диагностика matched prefix и residual перед расширением.
6. Создание новой revision с optional `transport` вместо изменения старой.
7. Latest dispatch для нового варианта и historical fallback для прежнего.
8. Atomic `confirmed` failure для невалидного IPv4.
9. Полный corpus acceptance без модели: 3 RAW, 2 Families, 3 revisions, 0 ambiguous, 0 Registry issues и 0 blocking feedback.

Полный regression suite после добавления lifecycle: **72 passed**.
