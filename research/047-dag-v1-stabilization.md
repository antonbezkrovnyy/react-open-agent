# R047 — доказательная ревизия и контракт DAG-native 1.0.0

> **Финальное уточнение реализации:** исследовательский DAG runtime впоследствии заменён простой Parser Registry из общих кирпичиков с одним versioned Registry Release в PostgreSQL + SQLAlchemy ORM. Публичные numeric revisions Grok/nodes/bundles удалены; legacy Registries не мигрируются. Разделы ниже сохранены как историческая ревизия; актуальные документы — `docs/dag-v1-spec.md` и `docs/dag-v1-guide.md`.

> Срез: `main@b096490`. Код не изменялся; model/API research, coordinator runs и новые эксперименты не запускались. Выполнен только чтение кода, git history, SQLite в `mode=ro`, сохранённых JSON/JSONL/traces и офлайн `uv run pytest -q`: **125 passed, 17 warnings, 28,33 s**. Этот результат проверяет текущие тесты, а не заново доказывает модельные прогоны.

## Executive summary

1. **Доказана воспроизводимая correctness конкретных сохранённых Registries**, а не универсальная правильность парсинга. На принятых Cisco runs достигнуто 1763/1763, пустой residual у выбранных parsers, повтор без модели, отсутствие открытых blocking feedback и заявленный flat/DAG parity. Независимого golden-набора для всех captures нет.
2. **S0 — лучший наблюдаемый research baseline для Cisco:** 3 Families / 9 parser revisions / 19 Grok, 119 model calls, **5 758 747 tokens**, 9 исследований; replay 1763/1763 без модели за 29,673 s. Это минимум среди сохранённых сопоставимых runs, не доказанный теоретический минимум и не статистически устойчивая оценка.
3. **Превосходство DAG над flat по research cost не доказывалось контролируемым A/B.** R020 не имеет token usage; R041/R043/R044/R045 одновременно меняли prompts, tools, gates и Registry. Принятие DAG 1.0.0 — архитектурное решение по композиции, pinned dependencies и диагностике, не доказанная экономия.
4. **Coordinator correctness работает, экономия — нет.** Исходные S1/P2 начали с пустых base DB и закончили 1763/1763, но потратили 16 409 817 / 16 531 549 tokens и создали 11/10 Families и 116/131 Grok. P2 дороже S1 на **0,7418%**. Параллельное wall-time ускорение не доказано: runs имели retries, recovery и несопоставимые границы таймера.
5. **Compact S1/P2 — только post-hoc recovery:** 3/11/22 и 3/10/19, replay без модели. Они не отменяют исходные research tokens и не являются успешным холодным coordinator research. Холодный offline mergefix дал 92/106 Grok, тоже не холодный model run.
6. **Sibling diff не входит в 1.0.0.** Spot A/B на Cisco line 201 был положительным, synthetic A/B — отрицательным, а полный Cisco run стал хуже: **6 924 054 против 5 758 747 tokens (+20,235%)**, 11 revisions против 9. Wrong-family guard добавлен после этого run и отдельно на corpus не оценён.
7. **Главный release blocker — не исследование, а persistence.** Сейчас источник истины — изменяемые flat tables `grok_patterns` и `parser_families`; `DAGRegistry` строится из них в памяти через `dag_adapter` (`storage.py:21`, `dag_adapter.py:236`, `dag_adapter.py:262`). Независимого durable DAG-formata нет.
8. **1.0.0 должен иметь один DAG source of truth в SQLite**, immutable executable revisions с content hash, append-only Evidence и отдельный lifecycle. Flat допустим только как read-only import/migration/export и regression oracle; dual-write и два независимо изменяемых Registry запрещены.
9. В стабильный runtime входят единый ReAct, DAG execution/diagnosis/replay, structured codecs, Evidence/baseline, quality/ambiguity gates, saved-parser reference, traces и обычные retries. Coordinator/workers, sibling diff, pairwise dedup и post-hoc optimizations остаются вне него.
10. Для выпуска нужны **миграция и детерминированные регрессии на существующих артефактах**, а не новые исследовательские гипотезы или новые дорогие corpus runs.

## 0. Метод и границы доказательств

### 0.1. Иерархия источников

- **Первичное:** текущий код и тесты, `git log`/`git show`, SQLite counts, initial/replay summaries, progress, manifests, candidates и JSONL traces.
- **Вторичное:** выводы R001–R046. Они используются для условий и интерпретации, но не заменяют проверку доступных первичных артефактов.
- **Недоступное:** внешний разделённый агент R038 имеет в этом репозитории отчёт, но не полный набор своих исходных run-артефактов; Phoenix/LangSmith traces старых runs отсутствуют (`research/044-cost-resilience-and-trajectory.md:154`). Полные per-line flat/DAG parity-выгрузки для всех поздних runs не найдены; найдены отчётные итоги, summary и тесты. Это ограничение отмечено ниже, а не восполнено выдуманными данными.
- В текущем дереве и доступной git history **R013 не найден**. Нумерация переходит с R012 на R014; отсутствие не следует скрывать.
- `research/README.md` устарел: индекс заканчивается R043, а раздел «текущий baseline» всё ещё указывает R023/R032–R034 (`research/README.md:45`, `research/README.md:76`). Для релиза его надо привести к R046/R047.

### 0.2. Термины, которые нельзя смешивать

| Термин | Что означает в этом отчёте |
|---|---|
| Correctness | Конкретный parser исполняется на заданных RAW, даёт ожидаемые/совместимые captures, пустой residual, проходит constraints и не создаёт запрещённую ambiguity. Не равно смысловой истинности каждого поля. |
| Minimality | Число Families/revisions/Grok меньше в конкретном snapshot. Не доказывает глобально минимальный cover и не измеряет research cost. |
| Research cost | Model calls, input/output tokens и время холодного исследования. Post-hoc удаление patterns его не уменьшает. |
| Cold research | Модель создаёт знание при отсутствии нужного saved parser. Восстановленный prefix может быть чистым относительно тестовой строки, но не равен полному запуску с пустого Registry. |
| Warmed/replay | Parser уже сохранён. Replay проверяет execution без модели; он не проверяет способность агента создать этот parser. |
| Post-hoc recovery | Готовый Registry изменяется offline merge/dedup/prune. Это recovery или maintenance, не cold research. |
| Unit mechanics | Тест доказывает конкретный инвариант кода. Он не доказывает model trajectory, minimality или стоимость на боевом corpus. |

## 1. Что реально проверено

### 1.1. Боевые corpus и их происхождение

Хеши ниже вычислены при этой ревизии read-only, чтобы зафиксировать доступные входы. Они не были записаны в старые runs и поэтому не доказывают задним числом hash каждого исторического процесса.

| Corpus | Фактический вход и размер | Виды прогонов | Доказанный предел |
|---|---|---|---|
| Cisco ASA/PIX/Firepower | `data/artifact_cisco_firewall.log`, 1763 RAW, SHA-256 `d6fe775e2bb4d556e193a8a2e102171df20ffa5f809a10b17a60f9925f06939c` | Single-line R001–R017; clean sequential R018/R020/R041/R043/R044/S0; clean batch R036; compatibility replay; clean-prefix/spot; coordinator S1/P2; offline recovery | Полное structural coverage во многих runs. Golden correctness всех captures и оптимальная Family taxonomy не проверены. |
| AxelNAC | `fixtures/axelnac/raw.log`, 4 RAW, SHA-256 `05b832692821b94a1da19d4f6bc703ba4a0e3ca7c169acc789a5f46882530372` | Original ReAct; clean R039/R040; четыре clean R041; два accepted R043; replay | Реальный маленький fixture полезнее synthetic unit для lifecycle, но четыре строки не доказывают универсальность. |
| Juniper Junos | `C:/Users/aa.bezkrovnyy/Downloads/opensecuritydatalake/parser-react/data/artifact_juniper.log`, 26 RAW, SHA-256 `d6537859827e0a4b13e13d4173fad5a06191b0a1c7076b592019d27c56562ff7` | R021 поверх копии R020; clean R044; archived Rust R033 | Полный corpus, но только `RT_FLOW_SESSION_DENY`; R021 был warmed переносом, не clean Registry. |
| Unix | `C:/Users/aa.bezkrovnyy/Downloads/opensecuritydatalake/parser-react/data/cybercamp_art_unix.log`, 143 RAW, SHA-256 `c05d936009c4e69e0a14faf2bcbeb3d8db3970bb1abba97e3ab5693a59902426` | R022 поверх R021; clean R044 | Разнородные sshd/PAM/sudo/systemd/su покрыты; golden семантики нет. |
| Solaris | `C:/Users/aa.bezkrovnyy/Downloads/opensecuritydatalake/parser-react/data/os_solaris.log`; при R023 было 67 RAW, сейчас 66, SHA-256 текущего файла `53dca6f741e5dc0cf8e6f3974d67509a689fad4be8808487d9b1de092c51dce3` | R023 поверх R022; частичный R044 | R023 полон для исходных 67, WARNING 67 сохранён в progress; R044 остановлен на 30/66 и не является acceptance. |
| CommuniGate | `C:/Users/aa.bezkrovnyy/Downloads/opensecuritydatalake/parser-react/data/mail_communigate.log`, 24 RAW, SHA-256 `6ac7af9d13078738cdd1418a8dd58ee5b4d2f3e7894e31897bcae9bec09e76d3` | R024: 12/24 поверх R023; R044: 15/24 clean; warmed line 13; reconstructed clean-prefix causal/fixed runs | Полного accepted parser-only CommuniGate corpus нет. Локальный baseline/Response defect доказан, общая стоимость и покрытие — нет. |
| Trend Micro CEF | Часть 1–1132 файла `C:/Users/aa.bezkrovnyy/Downloads/opensecuritydatalake/parser-react/data/artifact_edr_av.log`; весь файл 2129 RAW, SHA-256 `5c6c3e2130c3fd7adfce1e660b93b79c034e0695bb9722cf8edc5f80d28a905e` | R025: 66/1132 model corpus поверх R023; codec preflight 1132/1132 | Structured pipeline подтверждён частично. Codec preflight не равен модельному покрытию всех Families. |
| Symantec KV | `research/r034-symantec-kv.log`, 997 RAW, SHA-256 `f0433e8426da69bec871dbf38077d9de5975fcff9a3505114511de6e1bc15b71`; источник — часть указанного выше полного EDR corpus | R026: одна model observation поверх R025; codec preflight 997; clean R044; archived Rust R034 | R044 — полный parser-only clean acceptance. R026 доказывает только одну модельную Family, не все 997. |
| DAG lifecycle | `fixtures/dag/agent_lifecycle_corpus.log`, 6 synthetic RAW, SHA-256 `1cd849e4ca92f2b3e8d6b91f5fc384451a522c61536ecf44558a908ef2eb664c` | Clean R042; replay R043; coordinator smoke S1/P2 R045 | Проверяет атомы/composition/TLS/KV и gates. Это synthetic, не боевой cost baseline. |

Отдельно сохранены `fixtures/dag/grok_cases.json`, `composition_cases.json`, `lifecycle_cases.json`, `agent_structure_cases.json` и `agent_negative_cases.json`. Они подтверждают unit/integration-механику, но не боевую общность.

### 1.2. Типы прогонов по исследованиям

| Исследования | Что это было на самом деле |
|---|---|
| R001–R012 | Одна и та же Cisco RAW: свободная интерпретация → typed Response → parser contract → Grok → execution. Это spot research, не corpus. R011 не исполнялся; R012 исполнен на одной строке и сохранил ошибку ненаблюдавшегося interval variant (`research/012-executed-grok-parser-review.md:126`). |
| R013 | Отчёт и первичный артефакт не найдены. |
| R014–R017 | Одна/две Cisco RAW, SQLite persistence, second Family, независимые процессы и semantic reuse. Не полный corpus и не lifecycle `published` (`research/016-unified-independent-runs-review.md:169`). |
| R018 | Полный Cisco с пустой DB, 9 research; процесс возобновлён после перезагрузки на строке 104. `duration_seconds=822,382` относится к повторному участку, не ко всему wall-clock (`research/018-cisco-corpus-review.md:81`). |
| R019 | Post-hoc аудит R018: coverage matrix, 66 source mismatches, negative probes и capture consistency; не новый cold run (`research/r019-coverage-analysis.json`). |
| R020 | Полный Cisco с пустой DB, но итоговый Registry содержит post-run `quality_repair`: invalid revision 6 удалена, examples исправлены. Save gate после исправления отдельно не получил новый clean corpus (`research/020-quality-gates-review.md:177`, `research/020-quality-gates-review.md:198`). |
| R021–R023 | Полные новые corpus поверх копии предыдущего Registry: Juniper поверх R020, Unix поверх R021, Solaris поверх R022. Итоговые counts включают старые Cisco и другие Families; это не clean counts нового источника. R021/R023 имели post-hoc metadata repair. |
| R024 | Частичный CommuniGate 12/24 поверх R023, остановлен перед завершением строки 13; draft Grok сохранились без parser Response (`research/r024-communigate.summary.json:4`). |
| R025–R026 | R025: 66/1132 CEF поверх R023, плюс отдельный codec preflight. R026: одна Symantec observation поверх R025, плюс codec preflight 997. Не полные cold corpora. |
| R027–R034 | Normalization, MP SIEM mapping, Family Bundle export и Rust. Эти результаты сохранены как история, но находятся вне parser-only 1.0.0. Их full parity не является DAG parser parity. |
| R035 | Архитектурный проект самообучения; реально реализован базовый Feedback Registry. Feedback Categories, Capability/Operation Registry, automatic reconcile, sandbox и generated codecs остались проектом (`research/035-self-learning-architecture-review.md:3`, `research/035-self-learning-architecture-review.md:736`). |
| R036 | Полный clean Cisco batch с Drain3 и resume. Все 1763 имеют parser, но 7 Families вместо 3 у R020, 903 строки требуют historical fallback, одна revision несовместима со своим Evidence и одна потеряла Research (`research/036-cisco-batch-agent-review.md:153`). |
| R037 | Production review MP normalizer и внешних репозиториев; архивный контур, не DAG acceptance. |
| R038 | Ретроспектива внешнего split/unified агента: Cisco 1755/1763, split AxelNAC 3/4 за 3 161 816 tokens; исходный ReAct AxelNAC 4/4. Это нестрогий benchmark: окружение и Registry различались (`research/038-separated-agent-retrospective.md:53`, `research/038-separated-agent-retrospective.md:96`). |
| R039 | Parser-only archive check; Cisco replay на копии R020. AxelNAC preflight дал 4/4, но replay упал на cross-family ambiguity; instrumented clean Registry повторился, но позже у него нашли невалидный Grok example. Успех конкретного Registry не означал корректность алгоритма (`research/039-react-core-baseline.md:83`, `research/039-react-core-baseline.md:166`). |
| R040 | Gates и offline regression; accepted AxelNAC clean-1 + replay; Cisco replay копии R020. Clean-2 остался незавершённым в отчёте (`research/040-parser-quality-gates.md:87`, `research/040-parser-quality-gates.md:110`). |
| R041 | DAG prototype и unit/synthetic composition; AxelNAC clean-1–4 + replays; Cisco compatibility replay и полный clean-1-final + replay. ReAct всё ещё создавал flat Response, который adapter раскладывал в DAG (`research/041-hierarchical-parser-dag-research.md:218`, `research/041-hierarchical-parser-dag-research.md:339`). |
| R042 | Фактический model run только на шести synthetic lifecycle RAW. Усиление quality подняло стоимость с 762 118 до 1 848 186 tokens, но устранило opaque coverage (`research/042-agent-lifecycle-validation.md:84`, `research/042-agent-lifecycle-validation.md:113`). |
| R043 | Два accepted clean AxelNAC + replay, полный clean Cisco + replay и lifecycle replay. Pre-fix/failed Cisco Registries сохранены отдельно; newest-identical-path bug исправлен (`research/043-production-trajectory.md:67`, `research/043-production-trajectory.md:127`). |
| R044 | Полные clean Cisco/Symantec/Unix/Juniper + replay; отдельный Cisco prefix-35; частичные Solaris/CommuniGate; warmed CommuniGate trace. Не все названные в работе corpus завершены. |
| R045 | Полные traces и causal CommuniGate; sequential S0; coordinator lifecycle smoke и Cisco S1/P2; synthetic и боевой spot sibling A/B; полный sibling run; offline merge и post-hoc dedup. Это несколько разных видов доказательств, не один эксперимент. |
| R046 | Инженерное решение по уже полученным данным. Нового cold research нет. |

### 1.3. Ключевые метрики Cisco и поздних acceptance runs

`F/R/G` — Families / сохранённые parser_families revisions / global Grok. Для R041–R045 это ещё flat persistence counts, даже когда execution был `--dispatch dag`.

| Run | Тип | Coverage | F/R/G | Calls | Research tokens | Initial / replay time | Первичная проверка |
|---|---|---:|---:|---:|---:|---|---|
| R018 | clean, resumed | 1763/1763 | 3/9/48 | не записано | не записано | 822,382 s — только resumed участок | `research/r018-cisco-corpus.summary.json:4` |
| R020 | clean + post-run repair | 1763/1763 | 3/12/49 | не записано | недоступно | 2321,440 s; отдельного replay summary нет | `research/r020-corpus.summary.json:4`, `:15` |
| R036 batch | clean, resumed | 1763/1763, с дефектами | 7/10/31 | не записано | не записано | 1393,532 s второй запуск; около 59 min всего | `research/cisco-batch-clean.batch-summary.json:4` |
| R041 clean-1-final | clean sequential, DAG adapter | 1763/1763 | 3/11/31 | 157 | 9 028 850 | 1974,171 / 13,454 s | `research/r041-cisco-clean-1-final-initial.summary.json:15`, `research/r041-cisco-clean-1-final.summary.json` |
| R043 clean-2 | clean sequential, DAG adapter | 1763/1763 | 4/12/35 | 180 | 16 148 661 | 2567,470 / 18,299 s | `research/r043-cisco-clean-2-initial.summary.json:15`, `research/r043-cisco-clean-2.summary.json` |
| R044 clean-2 | clean sequential | 1763/1763 | 3/10/24 | 141 | **8 195 811** | 1837,199 / 60,321 s | `research/r044-cisco-clean-2-initial.summary.json:18`, `:129`; `research/r044-cisco-clean-2.summary.json:28` |
| R045 S0 | clean sequential | 1763/1763 | **3/9/19** | **119** | **5 758 747** | 1325,529 / 29,673 s | `research/r045-cisco-s0-initial.summary.json:18`, `:869`; `research/r045-cisco-s0.summary.json:28` |
| S1 | coordinator, 1 worker, retries/recovery | 1763/1763 | 11/14/116 | 362 | 16 409 817 | 652,709 s последнего coordinator process; replay 28,452 s | `research/r045-cisco-s1.coordinator-summary.json:9`, `:16`; `research/r045-cisco-s1.summary.json:28` |
| P2 | coordinator, 2 workers, retries/recovery | 1763/1763 | 10/14/131 | 364 | 16 531 549 | 22,634 s последнего process; replay 29,372 s | `research/r045-cisco-p2.coordinator-summary.json:9`, `:16`; `research/r045-cisco-p2.summary.json:28` |
| S0 + sibling | clean full corpus A/B против S0 | 1763/1763 | 3/11/19 | 122 | **6 924 054** | 1348,061 / 16,786 s | `research/r045-cisco-s0-sibling-initial.summary.json:18`, `:972`; `research/r045-cisco-s0-sibling.summary.json:28` |
| S1 mergefix cold | offline merge сохранённых candidates | 1763/1763 по отчёту | 3/11/92 | 0 в merge | не меняет 16 409 817 | отдельный summary не найден | DB `.tmp_logicore/r045-mergefix-s1-cold.db`; `research/046-canonical-family-recovery.md:92` |
| P2 mergefix cold | offline merge сохранённых candidates | 1763/1763 по отчёту | 3/10/106 | 0 в merge | не меняет 16 531 549 | отдельный summary не найден | DB `.tmp_logicore/r045-mergefix-p2-cold.db`; `research/046-canonical-family-recovery.md:92` |
| S1 compact | **post-hoc recovery** | replay 1763/1763 | **3/11/22** | 0 | новых research tokens нет | replay 12,526 s | `.tmp_logicore/r045-canonical-s1-compact.summary.json:14`, `:18` |
| P2 compact | **post-hoc recovery** | replay 1763/1763 | **3/10/19** | 0 | новых research tokens нет | replay 13,476 s | `.tmp_logicore/r045-canonical-p2-compact.summary.json:14`, `:18` |

Дополнительные полные acceptance:

| Run | Coverage | F/R/G | Calls / tokens | Initial / replay |
|---|---:|---:|---:|---:|
| R044 Symantec clean-3 | 997/997 | 3/6/3 | 106 / 5 959 365 | 1480,871 / 8,609 s |
| R044 Unix clean-1 | 143/143 | 11/13/36 | 159 / 7 959 480 | 1636,618 / 1,477 s |
| R044 Juniper clean-1 | 26/26 | 1/1/18 | 18 / 891 472 | 257,514 / 0,202 s |
| R044 Cisco prefix-35 | 35/35 | 2/4/23 | 57 / 2 984 147 | 764,387 / 0,246 s; не полный Cisco |
| R042 lifecycle quality-v2, synthetic | 6/6 | 2/3/5 | 50 / 1 848 186 | 379,004 / 0,066 s |
| R043 AxelNAC clean-1 | 4/4 | 1/3/18 | 42 / 1 942 500 | 395,439 / 0,097 s |
| R043 AxelNAC clean-2-retry | 4/4 | 1/3/14 | 39 / 1 726 299 | 360,856 / 0,073 s |

R045 lifecycle coordinator smoke на шести synthetic RAW: S1 — 4 Families / 4 revisions / 14 Grok, 78 calls / 2 590 083 tokens; P2 — 3/5/14, 84 calls / 2 838 699 tokens (`research/r045-lifecycle-s1.coordinator-summary.json`, `research/r045-lifecycle-p2.coordinator-summary.json`). Эти smoke runs доказывают завершение coordinator mechanics, но не боевую minimality или cost.

Источник всех семи строк — соответствующие `*-initial.summary.json` и replay `.summary.json`. Там, где initial summaries содержат per-observation metrics (R044, S0 и sibling), их суммы равны top-level calls/tokens. У R042/R043 initial summaries `observation_metrics=[]`, поэтому для них подтверждены только top-level totals, а не независимая сумма по строкам.

Незавершённые R044 подтверждены progress, а не выдуманным summary:

- Solaris: последняя строка 30/66, 13 covered + 17 researched, 218 calls, **11 929 781 tokens**, summary отсутствует (`research/r044-solaris-clean-1.progress.jsonl:30`).
- CommuniGate: последняя строка 15/24, 3 covered + 12 researched, 211 calls, **14 588 925 tokens**, summary отсутствует (`research/r044-communigate-clean-1.progress.jsonl:15`).

### 1.4. Acceptance: что именно доказано

| Acceptance | Фактическое доказательство | Ограничение / честный статус |
|---|---|---|
| Coverage | Runner исполняет saved revisions, затем повторно проверяет выбранный corpus range (`corpus.py:205`, `corpus.py:319`). Полные counts сверены с SQLite. | Покрытие не доказывает правильность каждого capture и не доказывает минимальность. |
| Captures/residual | `fullmatch`, `ParserResult`, required/types, constraints и residual проверяются в `grok.py:38`, `grok.py:240`; `Observation.expected` поддерживает точные captures (`grok.py:299`). | Для боевого Cisco нет полного независимого golden expected map. Большинство runs доказывают self-consistency и parity, не эталонную семантику. |
| Positive/negative Grok examples | С R020 исполняются обе группы; с R040 невалидные examples блокируют save (`grok.py:140`, `storage.py:123`, `tools.py:548`). | Это проверка согласованности regex с примерами, не истинности описания. |
| Evidence regression | Candidate и baseline исполняются независимо; saved baseline с R045 гидрирует собственные schema/constraints/Evidence (`tools.py:252`, `grok.py:333`). | Старые `parser_families.evidence` — в основном RAW list. Rich `Evidence` из `dag_schemas.py` фактически не используется; отдельного durable negative Evidence ledger нет. |
| Ambiguity | R040 добавил cross-family gates и acceptance; R041 — sibling checks; R043 — newest identical path; R045 — global rollback в coordinator (`registry_quality.py:130`, `dag_runner.py:129`, `coordinated_corpus.py:535`). | Нет доказательства отсутствия ambiguity для всех возможных RAW. Текущий `ambiguous_family_matches` в DAG считает разные `bundle_id`, а не только разные Families (`corpus.py:64`); семантику route uniqueness надо явно зафиксировать в 1.0.0. |
| Registry quality | Аудит всех Grok examples/dependencies, adapter issues, structured terminal и broad capture gates (`registry_quality.py:13`, `registry_quality.py:49`, `registry_quality.py:169`). | Нет полного доказательства свободных descriptions и смысловой taxonomy. |
| Flat/DAG parity | Unit test сохраняет AxelNAC captures/source maps (`tests/test_dag.py:86`); R041 сообщает 34/34 scoped Cisco evidence и 1763/1763 full parity; R043/R044/R045 сообщают нулевые mismatches. | Отдельные машинные per-line parity reports для всех поздних runs **не найдены**. Поэтому полный результат подтверждён сохранёнными отчётами и execution summaries, но не независимо восстановлен из отдельного parity JSON в этой ревизии. |
| Replay без модели | Отдельные `.summary.json` имеют `researched_this_run=0`, `model_calls=0`, `total_tokens=0`; initial сохранён с суффиксом `-initial` (`corpus.py:394`). | Это не cold research. `token_usage_status=unavailable` на replay не означает неизвестный расход модели: модель просто не вызывалась, calls=0. |
| Families/revisions/Grok | Counts проверены не только в summaries, но и read-only SQL. | Минимальность известна только как сравнение snapshots. Нет доказательства минимально возможного Registry. |
| Calls/tokens | С R040 доступны provider usage и per-observation deltas; R045 добавил traces/tool metrics (`agent.py:55`, `trajectory.py:11`). | Ранние R018/R020/R036 нельзя включать в token A/B. Повторы одного кода показывают большую model variance. |
| Wall time | Initial и replay записаны раздельно. | У S1/P2 остановки/retries/recovery и последний process timer не дают честного end-to-end speedup. S0 повторяли один раз; устойчивый latency не доказан. |
| Draft/published | `ParserBundle.status` и publication gates существуют (`dag_schemas.py:57`, `dag_registry.py:115`). | Только in-memory prototype. `validated/deprecated` фактически не используются; durable draft/published history отсутствует. |

### 1.5. Траектории, где spot и full result разошлись

| Случай | Что показал spot | Что показал более полный артефакт |
|---|---|---|
| Sibling diff, synthetic `<34>alpha via TLS tunnel` | Без diff: 8 calls / 247 600 tokens; v1: 9 / 280 714; v2: 10 / 322 949. Trace IDs: `150694fa7fb84d9a91672a531e52cfdd`, `8d1a1973d48744e4ac15f31fdfb2ec22`, `6c48352f492a40d5a1776637abbd9a13`. | Уже synthetic не дал экономии; v2 ещё и изменил грамматику, поэтому не был эквивалентным improvement (`research/045-trajectory-hypotheses.md:408`). |
| Sibling diff, Cisco line 201 | С diff: 13 calls / 636 994 tokens; без: 15 / 797 473; одинаковый saved `106023@4`. Trace IDs: `a422e3e6c27e4f82a7a3b185c6d5339a`, `53bb00fc31d649d0a177b9c5c3e8f8b2`. | Полный run: +20,2% tokens, +2 revisions, +1 research. Положительный spot нельзя генерализовать. Более быстрый replay не доказывает пользу diff: sibling diff вызывается только в model research (`agent.py:286`), а replay идёт через dispatch. |
| CommuniGate line 13 | Warmed run: 5 calls / 248 576 tokens, saved Family сразу успешна (`research/r044-communigate-line13-warmed-trace.log`). | Не воспроизводит cold failure. Clean-prefix causal trace `9b7735540d38477d8c371c3f6cfcce3d`: первый parser уже `ok=true`, затем ложный baseline regression и persistence repair. |
| CommuniGate fixes | Fixed clean-prefix trace `6f560e003ba244df931b078c01185aba`: нет runner feedback, evaluate 1 вместо 2. | Стоимость выросла: 21 calls / 1 594 535 tokens против 18 / 1 470 103 у causal trace. Доказана correctness repairs, не экономия. Исходный частичный R044 progress line 13 — ещё один контекст: 39 calls / 3 401 483 tokens; его нельзя смешивать с reconstructed trace. |
| Extraction quality | R042 initial покрывал 6/6, но прятал TLS/IP в generic `message`. | Final стал структурно лучше, но tokens 762 118 → 1 848 186. Correctness улучшена, cost — нет. |
| DAG H4 | AxelNAC clean-4 дал −15,4% tokens против R040 clean-1. | Clean-1/2 были дороже по ряду метрик; R043 Cisco стал дороже R041 на 78,9%. Стабильное снижение cost от diagnosis не доказано (`research/041-hierarchical-parser-dag-research.md:422`, `research/043-production-trajectory.md:170`). |

### 1.6. Доказано, остаётся гипотезой, опровергнуто в текущем контуре

| Оценка | Утверждения |
|---|---|
| **Доказано на сохранённых артефактах** | Единый ReAct способен создать и переиспользовать executable parsers; SQLite сохраняет состояние; latest + historical dispatch работает; fullmatch/residual/schema/constraints/examples проверяются независимо; несколько конкретных Registries дают accepted coverage и replay; content-pinned Grok dependencies отклоняют unknown/cycles; один leaf может быть общим у двух bundles; diagnosis возвращает failed node и parent context; saved-parser reference и baseline hydration устраняют два воспроизведённых дефекта; quality gates закрывают конкретные R019/R039/R042 defects. |
| **Работает, но заявленная экономия не доказана** | Semantic search, neighborhood, Node/Grok diagnosis, envelope reuse, MEMORY, traces, retries, DAG adapter. Некоторые улучшают correctness или наблюдаемость; ни один не получил чистого общего доказательства снижения research tokens. S0 показывает хороший итог со всем набором исправлений, но не выделяет causal contribution каждого. |
| **Гипотезы, не доказанные на боевом corpus** | Sibling-scoped dispatch сам по себе лучше устраняет ambiguity; failed-layer research стабильно уменьшает tokens; semantic rank обычно ставит правильный candidate первым; canonical Family онлайн предотвращает фрагментацию; execution-equivalence reuse будет срабатывать на реальных duplicates; wrong-family guard исправляет sibling cost; compact recovery сохраняет retrieval quality без rebuild. |
| **Отрицательный результат в текущей реализации** | Split/unified multi-stage R038 не завершили исходную задачу лучше единого ReAct; Drain3 batch R036 не дал преимущества и нарушил качество; coordinator S1/P2 примерно втрое дороже S0 и структурно раздуты; sibling full run хуже S0; pairwise post-hoc dedup не снижает уже понесённые research tokens. Это не универсальное опровержение всех возможных реализаций, но достаточное основание не включать их в стабильный runtime. |
| **Не проверено** | Эталонная точность всех captures; универсальность на неизвестных источниках; production scale 10 000 Families; устойчивая minimality; статистически значимая model variance; параллельный wall-time speedup; DAG-native cold research без flat Response/adapter; durable DAG migration. |

## 2. Хронология сущностей

Ранние R001–R019 были внесены в текущий git одним squash-like коммитом `810f005` (2026-11-23). Поэтому ниже различены **research appearance** и **видимый commit**; более ранний commit для конкретного класса не выдумывается.

### 2.1. Полный реестр

| Сущность; когда появилась | Какую проблему решала и как устроена | Реализация | Как проверялась и результат | Текущее состояние → судьба в 1.0.0 |
|---|---|---|---|---|
| **RAW / Observation** — RAW с R001; typed Observation в R014–R016, commit `810f005` | Неизменяемый вход и опциональные expected captures для регрессии. `Observation={raw,expected}`. | `schemas.py:242`; corpus input `corpus.py:155`. | R012 single execution; R018 corpus; expected checks в `grok.py:318`. | Используется → **оставить**. В 1.0.0 добавить stable source/line metadata и вид Evidence; RAW остаётся строкой, не отдельной изменяемой сущностью. |
| **Response** — text R001, typed R003, parser-ready R006–R010, executable R011–R012 | Единый результат исследования: смысл, structure, strategy, record schema, features, pitfalls и parser. | `schemas.py:169`; строгая проверка `agent.py:79`, `validation.py:71`. | R016 показал необходимость runner validation; поздние clean runs подтвердили repair loop. | Используется → **оставить как research envelope**, но parser должен быть saved reference; prose не является execution source of truth. Старый full parser JSON — migration/import. |
| **StructureLayer** — R007, commit `810f005` | Описывает путь от RAW к значению с role/format/transform/confidence. | `schemas.py:10`; source-path gate `validation.py:71`. | R007–R010 устраняли потери envelope; R020 закрыл 66 source mismatches. | Используется как research metadata → **оставить в report/archive**, не дублировать как второй executable DAG. |
| **FormatFeature / Pitfall** — R006 | Фиксируют свойства формата, неоднозначности и ограничения без смешения с parser code. | `schemas.py:42`, `schemas.py:49`. | R006–R010: полезно, но содержало гипотезы и ошибки. | Используется в Response → **оставить опциональным research metadata**, не публиковать как доказанный executable contract. |
| **RecordField / RecordSchema** — R006; только static/dynamic с R008 | Выходной контракт captures: name/category/type/required/source. Отдельного класса `RecordSchema` нет: это `list[RecordField]`. | `schemas.py:26`; validation `grok.py:240`. | R019 нашёл 66 source errors; R020 закрыл их и диапазоны PRI/ports. | Используется → **оставить**. Schema входит в hash parser/bundle; свободный `source` проверяется только как research contract. |
| **GrokPattern, атом и composite** — R011; исполнение R012 | Именованная regex-конструкция. Атом не ссылается на другие; composite содержит `%{NAME}`/`%{NAME:capture}`. | `schemas.py:57`; compiler `grok.py:12`; dependencies `storage.py:12`. | R011 нашёл синтаксические ошибки; R012 execution; R020 examples; R045 recovery. | Используется как draft/flat form → **оставить для ввода и COMPAT**, durable form — GrokRevision. Не создавать отдельный класс CompositeGrok. |
| **GrokLayer / layers** — R011 | Последовательный разбор: первый source=`raw`, следующий получает capture предыдущего. | `schemas.py:75`; executor `grok.py:165`. | R012, R018, R020, полные corpus; failed_layer полезен для diagnosis. | Используется во flat source → **COMPAT/import**. В native DAG слой становится ParserRevision + CompositionEdge, а не вторым хранимым путём. |
| **ParserResult: captures/residual/trace/failed_layer** — R012 | Единый фактический результат вместо самооценки модели. | `schemas.py:231`; формируется `grok.py:165`, `dag_runner.py:21`. | Полные corpus и replay; quality/constraint checks. | Используется → **оставить** как публичный execution result. Добавить `bundle_id/revision_id` в сохранённый provenance. |
| **ParserBaseline** — R014–R016; hydration R045 | Прежний parser и его Evidence для независимого regression. | `schemas.py:252`; hydration `tools.py:252`. | R036 выявил исторические проблемы; CommuniGate causal trace доказал false regression от пустой schema; fixed trace её устранил. | Используется → **сохранить как внутренний validation input**, предпочтительно только `family/bundle reference`, без ручного копирования layers. |
| **Family и «Family revision»** — R014 | Family группирует смысл/dispatch; revision сохраняет историю полного flat parser. | Таблица `parser_families` `storage.py:30`; read/write `storage.py:260`. | R014/R015, R018–R024; поздние S0. | Используется, но смешивает Family и executable parser → **разделить**: stable Family + versioned ParserBundle. Старое «Family revision» мигрирует в bundle revision; это не отдельный durable класс сейчас. |
| **FamilyDescription / ParserDescription** — R017, commit `810f005` | Текст для semantic retrieval: границы Family и отличия parser revision. | `schemas.py:285`, `schemas.py:296`; SQLite JSON `storage.py:39`. | R017 ranking на двух Families; R019/R021 показали drift свободного текста. | Используется → **оставить как производную/опциональную metadata**, не как источник execution truth. |
| **Semantic embeddings index** — R017 | Находит candidates по смыслу; score не является acceptance. | `semantic_embeddings_v2` `storage.py:77`; indexing/search `semantic.py:96`, `semantic.py:157`. | Два reuse R017; top-k R044; S0 traces. | Используется → **оставить как rebuildable derived index**. У compact S1/P2 SQL показал 0 embeddings: перед promotion rebuild обязателен. |
| **FieldConstraint / Constraints** — R020, commit `748c352` | `equals`, `allowed_when`, `required_when` запрещают ненаблюдаемые комбинации и задают dispatch. Отдельного класса Constraints нет. | `schemas.py:87`; `grok.py:279`; DAG links/bundles `dag_schemas.py:47`. | Negative cases R020; disjoint dispatch tests; боевые Cisco. | Используется → **оставить**. Не подменять им стабильный Family ID; semantics equals при отсутствующем field надо явно тестировать. |
| **PipelineStage / ParserDefinition(kind=grok,pipeline)** — R025/R026, commit `0549449` | Grok envelope + детерминированные CEF/CSV/KV stages вместо гигантского regex. | `schemas.py:106`, `schemas.py:123`; `pipeline.py:354`, `pipeline.py:397`. | R025 частично; R026 spot + codec preflight; R044 Symantec; S0 Firepower. | Используется во flat/compat → **сохранить codecs**, но в 1.0.0 представить `grok/codec/identity` как native ParserRevision execution. PipelineStage уходит в migration. |
| **research_results** — R014 | Полный Response сохраняется runner после validation, а не по желанию модели. | `storage.py:47`, `storage.py:459`; связь `storage.py:394`. | R016 repair; R036 выявил missing Response после остановки; R045 traces дополнили картину. | Используется → **оставить как append-only research archive**, связать с DAG IDs; не использовать для execution dispatch. |
| **Feedback record** — проект R035, базовая реализация в `7cf11fa` | Добровольные model и гарантированные runner problems, blocking/status/resolution, dedup occurrences. | `storage.py:52`, `storage.py:516`; `feedback.py:4`; tools `tools.py:117`. | R035/R037; R040 blocking acceptance; R044 recovered feedback; S0/S1/P2 zero open blocking. | Используется → **оставить минимальный Feedback**. Feedback Categories/Capability Registry из R035 не реализованы и не входят в 1.0.0. |
| **Batch contracts: LogSample, ResearchBatch, FamilyResearchGroup, ResearchBatchResponse** — R036, `93eb155` | Несколько RAW в одном model trajectory, groups/unresolved и lineage samples. | `schemas.py:183`; `agent.py:361`; `batch_corpus.py`. | R036 полный Cisco показал фрагментацию и regression; unit tests проходят. | Experimental → **вне 1.0.0**. Не делать частью стабильного schema; сохранить только как import старых research results при необходимости. |
| **SourceLog / ClusterBatch / IndexedClusterBatch** — R036 | Runner/Drain3/TF-IDF grouping и связь cluster members с samples. | `batch_corpus.py:17`, `log_batching.py:29`, `log_batching_drain3.py:7`. | R036: 10 clusters/45 samples, но качество хуже R020. | Experimental → **изолировать/удалить из release runtime**; не путать с DAG grouping. |
| **GrokRevision + pinned dependencies** — R041, `50ab29b` | Неизменяемая executable identity по name/definition/dependency revision IDs; исключает silent latest drift. | `dag_schemas.py:8`; hashes/acyclic checks `dag_registry.py:9`, `dag_registry.py:32`. | Unit: shared leaf, old bundle не меняется, unknown/cycle rejected (`tests/test_dag.py:224`, `:807`). | Используется в adapter → **оставить и сделать durable**. Metadata и append-only Evidence не должны мутировать executable hash. |
| **ParserNode / NodeRef** — R041 | Стабильная структурная роль `envelope/payload/message`; NodeRef фиксирует точную revision. | `dag_schemas.py:19`, `:25`. | Synthetic two roots/shared leaf; AxelNAC source maps; Cisco adapter. | Используется → **оставить**. `ParserNode` не является смысловой Family. |
| **ParserRevision** — R041 | Исполняемая версия одного узла с pattern, pinned Grok closure, schema/constraints/evidence. | `dag_schemas.py:30`; content hash `dag_registry.py:22`. | Unit + боевые adapter runs; diagnosis R041–R045. | Используется → **оставить**, добавить native codec/identity variant и durable numeric revision. Evidence вынести из mutable content. |
| **CompositionEdge** — R041 | Связь parent→child и имя source capture; `$input` обозначает identity forwarding. | `dag_schemas.py:47`; registry `dag_registry.py:93`; execution `dag_runner.py:21`. | Shared leaf, payload suffix mismatch, source maps. | Используется → **оставить**. Это не Family relation и не готовый DispatchRule. |
| **ParserBundle** — R041 | Исполняемый линейный путь точных NodeRefs, полный output contract, Evidence и status. | `dag_schemas.py:57`; `dag_registry.py:103`; execution `dag_runner.py:21`. | AxelNAC/Cisco parity, shared leaf, replay; R043 newest path. | Используется → **оставить как executable path**. В current code bundle не content-addressed и status мутируется; 1.0.0 должен исправить это. |
| **SemanticFamily** — R041 | Задумана как смысл и границы события отдельно от full RAW parser. | Только объявление `dag_schemas.py:80`; вне файла использований нет. | Проверялась концептуально и косвенно через `semantic_family` strings, не как durable entity. | **Draft → объединить с Family**, дать ей stable ID/description/dispatch identity. Не оставлять второй параллельный Family Registry. |
| **DispatchRule** — R041 | Планировал sibling-scoped выбор по stable constraints. | Только объявление `dag_schemas.py:85`; runner вместо него исполняет published bundles (`dag_runner.py:207`). | Sibling checks проверены, отдельный DispatchRule — нет. | **Фактически лишний draft → удалить как самостоятельный публичный тип**. Правила хранить в edges/bundles до появления отдельной реализации, которая не нужна для 1.0.0. |
| **Evidence / ValidationResult** — rich DAG forms R041 | Задуманы Observation + parent context + captures + spans + issues и общий validation result. | Только объявления `dag_schemas.py:90`, `:98`; фактическое Evidence остаётся strings в SQLite. | Parent/span diagnostics проверены частично; durable rich Evidence — нет. | **Draft → Evidence реализовать минимально и durable**, ValidationResult сделать внутренним return type или удалить как дубль dict. |
| **DAGRegistry** — R041 | In-memory graph Grok/revisions/edges/bundles, closure, neighborhood, published selection. | `dag_registry.py:59`; construction from flat `dag_adapter.py:236`. | 25 DAG tests в текущем suite; replay через adapter. | Используется как prototype → **оставить интерфейс, заменить persistence**. Не per-call rebuild и не cache по `(family_id,revision)` как основной storage. |
| **GrokAttempt/GrokDiagnosis** — R041 `b25b26d` | Локализация atomic/composite failure, `failing_path`, confirmed/candidate. | `dag_schemas.py:104`, `:119`; `dag_runner.py:237`. | Synthetic fixtures и exact atomic tests; composite без prefix не обвиняет атомы (`tests/test_dag.py:751`). | Используется → **INTERNAL diagnostic DTO**, не новые Registry entities. |
| **NodeAttempt/NodeDiagnosis** — R041 `7d9b281` | Deepest failed node, input path/value, parent captures, sibling attempts, matched/residual. | `dag_schemas.py:128`, `:142`; `dag_runner.py:331`, `:425`; prompt `agent.py:303`. | AxelNAC clean-4, Cisco и traces; ICMP diagnosis не локализовал `/port` (`research/043-production-trajectory.md:103`). | Используется → **INTERNAL/ACCEPT diagnosis**, без утверждения об общей экономии. |
| **ResearchReport(response,decision)** — R041 | Планировал отделить исследование и decision от публикации. | Только `dag_schemas.py:157`; текущий Response содержит decision в prose `essence`, а не typed field. | Отдельно не проверен. | **Фактически лишний draft → объединить с Response** и сделать typed `decision`. |
| **ParserReference** — R045 `4f0afdf` | `Response.parser={family_id,revision}` устраняет повторную генерацию saved parser. | `schemas.py:162`; hydration `validation.py:42`; prompt `prompts.py:154`. | Unit + CommuniGate fixed trace; исчез конкретный `parser_not_persisted`, tokens не снизились. | Используется → **оставить**, заменить flat reference на `{bundle_id}` или явный versioned bundle reference после migration. |
| **Coordinator Group/Job/Candidate/Status/Manifest** — R045 `4f0afdf` | Durable grouping, attempts, worker DB, candidate metrics и coordinator-only merge. | Dict/JSON в `coordinated_corpus.py:638`, `group_worker.py:37`; subprocesses `coordinated_corpus.py:791`. | Lifecycle smoke и Cisco S1/P2 завершены; manifest показывает 24 attempts в каждом run; cost/minimality плохие. | Experimental → **вне стабильной 1.0.0**, только отдельный research runner. Не включать в domain model. |
| **Trajectory trace / MEMORY checkpoint** — R045 | JSONL messages/tool args/results/usage и attempt ledger каждые 10 calls. | `trajectory.py:11`; `checkpoint.py:12`; middleware `agent.py:463`. | S0/S1/P2 и lifecycle traces; MEMORY реально появился в lifecycle P2. | Используется → **INTERNAL observability**. Не публичная parser entity и не доказанная оптимизация. |
| **Архивный Family Bundle** — R029/R030 | Плоский экспорт parser+normalization+mapping+taxonomy для Rust; не то же самое, что ParserBundle. | Удалён из active main в `a8f4878`; сохранён в `archive/full-stack`. | R030/R032–R034 full Rust parity. | **Archived → вне 1.0.0**. Не воскрешать имя и код; при необходимости экспортировать DAG ParserBundle отдельным явным форматом. |

### 2.2. Композиция простыми словами

```text
Атомарная GrokRevision
  → составная GrokRevision с pinned dependency IDs
    → ParserRevision одного ParserNode (grok / codec / identity)
      → CompositionEdge(parent, child, source)
        → ParserBundle: один полный executable path из точных NodeRefs
          → Family: смысловая и dispatch-группа одного или нескольких bundles
            → DAGRegistry: единый durable graph, где узлы и Grok могут быть общими
```

Старые `GrokLayer[]` — это линейная flat-запись пути. При import они превращаются в node revisions и edges; они не должны оставаться вторым независимо изменяемым представлением.

**Family не равна ParserBundle.** Например, одна Family `login_result` может иметь базовый и TLS bundles/revisions. Два разных envelope bundles могут ссылаться на один message leaf. Наоборот, один bundle — конкретный исполняемый путь, а не вся смысловая группа.

Текущий graph действительно позволяет общим узлам иметь несколько входящих edges, поэтому это DAG. **Каждый отдельный ParserBundle пока линерен**: `check_composition` требует ровно `len(nodes)-1` последовательных links (`dag_schemas.py:70`). Произвольный branching execution внутри bundle не проверен и не обещается в 1.0.0.

## 3. Хронология механик

Статус описывает **целевой состав 1.0.0**, а не утверждает, что текущая реализация уже готова:

- **ACCEPT** — стабильный контур после выполнения release-блокеров;
- **INTERNAL** — нужная деталь реализации/наблюдаемости, не публичная концепция;
- **EXPERIMENTAL** — можно сохранить вне stable runtime;
- **REJECT** — отключить/изолировать от 1.0.0 или удалить после сохранения истории;
- **COMPAT** — только migration/import/export или regression oracle.

| Когда введена | Зачем | Что проверяли | Фактический результат | Ограничения | Статус для 1.0.0 |
|---|---|---|---|---|---|
| **Единый ReAct** — R012/R016; сравнение R038 | Сохранить observations, tools, errors и repairs в одном диалоге вместо потери состояния между LLM stages. `agent.py:79`. | R016 две независимые RAW; R038 против split/unified; R039–R045 clean runs. | **Correctness:** единый контур завершал задачи, которые split не завершил. **Cost:** меньше split AxelNAC, но сравнение нестрогое. | Модельная вариативность и длинный контекст остаются; сам по себе ReAct не даёт minimality. | **ACCEPT** |
| **Independent Response validation и repair в том же диалоге** — R016; fence/diff recovery R041 `e38a31d` | Не принимать валидный JSON без executed+persisted parser; показывать конкретный diff. `validation.py:71`, `agent.py:131`. | R016 invalid text; R041 fenced JSON/historical revisions; R043/R044 repair feedback. | **Correctness:** unpersisted/invalid results отклоняются; fence убирается без повторного research. | Частые repairs остаются источником tokens; model complaint без reproduction не считается bug. | **ACCEPT** |
| **Persistence + idempotence** — R014 `810f005` | Повторное использование после перезапуска; конфликт одного ID с другим content запрещён. `storage.py:123`, `storage.py:260`. | R014/R015; R018 resume; characterization tests. | **Correctness:** состояние сохраняется; resumed runs работают. | Flat mutable tables; Grok metadata может обновляться на месте; durable DAG ещё не реализован. | **ACCEPT как требование; текущая flat форма — COMPAT** |
| **Latest-first + historical fallback** — R020 `748c352` | Сначала последняя revision, старые — только при необходимости. `corpus.py:47`. | R020 latest покрыл 1763 одним match; R036/R041 historical cases; newest fix R043. | **Correctness/wall:** меньше лишних executions на R020; старые варианты не потеряны. | Не является lifecycle published; последняя по номеру не всегда семантически лучшая. | **ACCEPT** |
| **Semantic search Families/parsers/Grok** — R017 | Найти candidate по описаниям, затем подтвердить execution. `semantic.py:175`, `:204`, `:237`. | Два ranking/reuse R017; top-k R044; многие поздние traces. | **Reuse/correctness:** работает на малых примерах. R044 сократил один Grok output на 79% символов. **Tokens:** общего causal выигрыша нет. | Embeddings требуют API; precision на большом Registry не измерена; compact indexes пусты; replay не должен зависеть от сети. | **ACCEPT как derived retrieval; не source of truth** |
| **Structural neighborhood** — R041 `50ab29b` | Parents/children/descendants/siblings/variants/bundles для reuse решения. `dag_registry.py:189`, `:248`; tools `tools.py:500`. | Unit two roots/shared leaf; tool integration; S0 traces. | **Наблюдаемость/reuse context:** работает. **Minimality/tokens:** отдельный эффект не доказан. | Может раздувать prompt; не заменяет execution; не нужен как три отдельных публичных search API. | **INTERNAL** |
| **Execute → diagnose → minimal revision → validate → save → saved execution → Response reference** — базовый цикл R016, diagnosis R041, saved ID R044, reference R045 | Единая короткая траектория вместо пересборки и повторной генерации. `prompts.py:21`, `:127`, `:154`. | Lifecycle, AxelNAC, Cisco; S0; CommuniGate causal/fixed traces. | **Correctness:** это лучший текущий S0 путь. **Cost:** S0 лучший observed baseline, но вклад каждого шага не изолирован. | Текущий prompt всё ещё требует flat ParserDefinition; native DAG trajectory не проверена моделью. | **ACCEPT как целевая траектория; без нового research перед release** |
| **Fullmatch + residual + trace/failed_layer** — R012 | Доказать фактический разбор и место остановки. `grok.py:38`, `:165`. | R012; все поздние corpus; unit fullmatch/nested layers. | **Correctness:** базовый необходимый gate. | Не доказывает смысл и не мешает opaque catch-all без quality gates. | **ACCEPT** |
| **Positive/negative Grok examples и dependency execution** — R020; save-time R040 `e6b14c1`, `d6564d0`, `3eadd50` | Запретить несовместимые examples, unknown dependencies и global/Family drift до сохранения. `grok.py:140`, `storage.py:123`. | R020 49/49; R039 invalid Registry reject; R040 tests; R044 audits. | **Correctness:** конкретные defects закрыты; невалидный Registry больше не маскируется coverage. | Проверка примеров не доказывает истинность descriptions или полноту negative space. | **ACCEPT** |
| **Schema/source/types/ranges/constraints** — R020 | Cross-block consistency, PRI 0–191, ports 0–65535, conditional fields и stable equals. `validation.py:71`, `grok.py:240`. | R019 66 source mismatches → 0; negative TCP/ICMP/PRI cases; full Cisco. | **Correctness:** доказано на известных defects. **Tokens:** не измерялось отдельно. | Нет произвольной type системы и полного golden; equals при missing capture требует явной dispatch-семантики. | **ACCEPT** |
| **Evidence regression: candidate + baseline** — R014–R020; исправленная семантика R038/R040 | Не ломать старые observations и не требовать от specialized variant всю историю без различия режима. `grok.py:333`, `pipeline.py:510`. | R015/R016; R036 regression; lifecycle; old+new Evidence tests. | **Correctness:** обязательный save gate. | В current API много ручного parser JSON; regression scope должен быть явным для compatible extension и specialized variant. | **ACCEPT** |
| **Baseline hydration по family+revision** — R045 `4f0afdf` | Загружать собственные schema/constraints/Evidence прежнего parser. `tools.py:252`. | Clean-prefix CommuniGate trace и regression test `tests/test_parser_core.py:729`. | **Correctness:** ложные `missing_required_field` устранены. **Cost:** fixed run стал дороже, экономии нет. | До DAG migration использует flat ID; в 1.0.0 должен ссылаться на immutable bundle. | **ACCEPT** |
| **Cross-family двусторонние checks** — R040 | Candidate на чужой Evidence и существующие parsers на candidate Evidence. `registry_quality.py:130`. | R039 ambiguity; R040 unit/AxelNAC; legacy rejection. | **Correctness:** закрывает воспроизведённую cross-family overlap. | До трёх Evidence на revision; полный RAW uniqueness всё равно нужен. Стоимость O(number of revisions × samples) на scale не проверена. | **ACCEPT** |
| **Sibling overlap + constraints** — R041 `226fec3` | Сравнивать узлы на одном уровне, разрешая revisions одной Family и disjoint siblings. `dag_runner.py:129`. | Unit overlap/disjoint; failed Cisco adapters; R041 clean runs. | **Correctness:** конкретные adapter failures устранены. | Не доказано, что заменяет глобальную uniqueness; compatibility path частично обходит sibling check. | **ACCEPT вместе с global gate** |
| **Corpus ambiguity acceptance** — R040; продолжение после ошибок R044 `7953fdd` | Не выбирать первый подходящий Family; ошибку строки записывать и продолжать corpus. `corpus.py:64`, `:84`, `:205`. | R039 preflight; R040 gate; R044 tests на dispatch/model errors и recovery. | **Correctness/устойчивость:** failed observation не обрывает весь run; recovered feedback закрывается фактическим coverage. | `ok=true` относится к указанному range; partial prefix не полный corpus. Текущая bundle-vs-family ambiguity semantics требует унификации. | **ACCEPT** |
| **Extraction quality: structured terminal + broad capture** — R042 `3854726`, `3351954`; DAG dispatch `1ddd334` | Запретить generic string/`.*` вместо вложенной структуры, разрешая intermediate payload и lexical values. `registry_quality.py:13`, `:49`. | Synthetic lifecycle model run; negative fixtures; Cisco/AxelNAC; full R044. | **Correctness:** устраняет false-quality coverage. **Cost:** R042 стал дороже более чем вдвое по tokens. | Heuristics не равны golden correctness; слишком широкий/узкий probe возможен. | **ACCEPT** |
| **Structured pipeline probe + CEF/CSV/KV** — R025/R026 `0549449` | Модельный Grok для envelope, детерминированный codec для structured payload. `pipeline.py:354`, `:397`, `:587`; tools `tools.py:303`. | R025 partial CEF; R026 single Symantec + codec 997; R044 full Symantec; lifecycle KV. | **Correctness:** codecs работают; **wall:** не нужен regex per field. Model coverage R025/R026 ограничен. | Current DAG native execution не поддерживает codec кроме compatibility family. | **ACCEPT codecs; native DAG port — release blocker** |
| **DAG content hashes + pinned closure** — R041 | Старая bundle сохраняет конкретные Grok revisions; unknown/cycle отклоняются. `dag_registry.py:9`, `:32`, `:156`. | Unit immutability/cycles; AxelNAC/Cisco adapter; replay. | **Correctness/reproducibility:** доказано на unit и adapter runs. | Нет durable DAG; evidence/status всё ещё мутируют объекты; bundle ID не content hash. | **ACCEPT после persistence fixes** |
| **Draft → evidence/quality/sibling → published** — R041 | Только проверенные bundles участвуют в dispatch. `dag_registry.py:115`, `dag_runner.py:207`. | Unit publication; invalid drafts не мешают valid bundles; R044 adapter acceptance. | **Correctness:** prototype gate работает. | Status только в памяти; `validated/deprecated` не используются; нет transactional durable publication. | **ACCEPT как контракт; текущая реализация не готова** |
| **Envelope reuse** — R041 `5f4e328`; сохранение всех captures R045 | Два bundles используют один envelope вместо копирования grammar. `dag_adapter.py:46`, `:136`. | Shared envelope unit; failed R041 Cisco recovery; regression на host/hostname `tests/test_dag.py:456`. | **Correctness/minimality representation:** reuse доказан; bug потери captures исправлен. **Research tokens:** не доказаны. | Reuse только при ровно одном compatible candidate; ожидаемые payload values проверяются на Evidence, не на всех возможных RAW. | **INTERNAL** |
| **Newest identical DAG path** — R043 `520c83b` | При одинаковом path старая запись не должна затирать newest. `dag_runner.py:207`. | Failed AxelNAC clean-2 reproduction; `tests/test_dag.py:111`; последующие accepted runs. | **Correctness:** устранён ambiguity из-за порядка SQLite. | Решает только одинаковый signature, не общий route conflict. | **ACCEPT** |
| **Execute saved parser by ID** — R044 `7953fdd` | Не передавать повторно полный patterns/layers для candidate execution. `tools.py:229`. | S0/R044 traces; saved execution tests `tests/test_parser_core.py:680`. | **Correctness/наблюдаемость:** работает; меньше tool input по смыслу. **Tokens:** отдельный causal выигрыш не доказан. | Исполняет flat saved Family, не native bundle; после migration заменить ID. | **ACCEPT после DAG reference** |
| **Response saved-parser reference** — R045 | После saved execution вернуть только ссылку; runner подставляет точный parser/schema. `schemas.py:162`, `validation.py:42`. | CommuniGate fixed trace; unit hydration/missing reference. | **Correctness:** конкретный persistence repair устранён. **Tokens:** fixed run не стал дешевле. | Сейчас reference указывает на flat family revision; нужен bundle reference. | **ACCEPT** |
| **Model usage metrics per observation** — R039; усиление R044/R045 | Разделить current run и accumulated history; считать calls/input/output/tokens. `agent.py:55`, `corpus.py:77`. | R039 unavailable provider; R040+ usage; суммы S0/R044 совпали с per-line metrics. | **Наблюдаемость:** делает cost сравнимым. Не улучшает parser само по себе. | Провайдер может не вернуть usage; нельзя заменять unavailable нулём; retries/окружение ограничивают сравнение. | **INTERNAL** |
| **Полные JSONL traces + tool metrics** — R045 `4f0afdf` | Messages, args/results, repairs, response, duplicates, chars и trace ID. `trajectory.py:11`. | S0/S1/P2/sibling/CommuniGate traces; regression `tests/test_feedback.py:281`. | **Наблюдаемость:** позволила доказать baseline defect и различия sibling trajectories. Не снижает tokens автоматически. | Старые runs без полного trace нельзя восстановить; traces содержат RAW и требуют политики хранения. | **INTERNAL** |
| **MEMORY checkpoint каждые 10 tool calls** — R045 | Добавить attempt ledger и следующий минимальный шаг без отдельного model call. `checkpoint.py:12`, `:47`. | Unit interval; lifecycle P2 содержит MEMORY; S0 и coordinator traces. | **Наблюдаемость/следование траектории:** факт события подтверждён. **Correctness/tokens/wall:** эффект не доказан. | Добавляет контекст к следующему model call; нельзя считать бесплатным по tokens. | **INTERNAL, без cost claim** |
| **SDK retries и transient handling** — embeddings R017; model `max_retries=5` R045 `d908100`; merge retries | Временные network/429/5xx ошибки не должны становиться parser failure. `agent.py:30`, `semantic.py:37`, `coordinated_corpus.py:486`. | Unit model config; VPN/connection failures; coordinator recovery manifests. | **Устойчивость:** recovery работает. **Cost:** недоказан; retries могут продлевать wall time. | Не retry contract/validation errors как transient; границы model usage при failed HTTP не всегда известны. | **ACCEPT для model/client; coordinator merge implementation — EXPERIMENTAL** |
| **Corpus resume и replay без модели** — R018; canonical replay R039+ | SQLite/progress сохраняют состояние; повтор использует только saved parsers. `corpus.py:137`. | R018 reboot; R039–R045 отдельные replay summaries; worker replay unit. | **Correctness/cost повтора:** 0 model calls/tokens на принятых Registries. | Не доказывает cold research; summary current run нельзя смешивать с initial. | **ACCEPT** |
| **Feedback + recovered/accepted_uncertainty + blocking gate** — R035/R040/R044 | Сохранять ограничения и запретить acceptance с нерешённой blocking проблемой. `storage.py:516`, `corpus.py:407`. | Model/runner dedup tests; R044 accepted uncertainty Symantec; zero open blocking в accepted runs. | **Correctness/наблюдаемость:** проблемы видимы и восстанавливаются. | `accepted_uncertainty` не делает семантику доказанной; model feedback требует независимой проверки. | **ACCEPT** |
| **Flat/DAG parity** — R041 `2554269`; поздние полные сверки | Гарантировать, что adapter не меняет `ok`, captures, residual и selection. `tests/test_dag.py:474`; corpus runner. | AxelNAC source maps; Cisco 34/34 evidence и заявленный full 1763; R043–R045 reports. | **Correctness/migration confidence:** нулевые mismatches в сохранённых выводах. | Нет native DAG source; отдельные полные machine parity reports не найдены; parity не означает golden. | **COMPAT: regression oracle на время migration** |
| **Post-run quality repair/metadata sync** — R020/R021/R023/R024 | Исправить невалидные examples и global/Family drift на уже полученном Registry. | Primary summaries содержат `quality_repair`; audits после repair. | **Correctness snapshot:** восстановлен. **Cold acceptance:** не доказан после всех fixes. | Это не должен быть скрытый шаг обычного agent research; нужны explicit migration actions. | **COMPAT** |
| **Drain3/TF-IDF batching и ResearchBatchResponse** — R036 `93eb155` | Уменьшить число model research через clusters и diverse samples. `batch_corpus.py`, `log_batching*.py`. | Full clean Cisco, unit lineage/groups/unresolved. | **Отрицательно:** research 10→9, но 7 Families, 903 historical fallback, Evidence regression и lost Response; tokens не сохранены. | Unit tests не обнаружили боевые defects; clustering — только гипотеза. | **REJECT из 1.0.0** |
| **Coordinator + diagnosis/structural grouping** — R045 `4f0afdf` | Группировать непокрытые RAW по diagnosis, codecs и structural fingerprint; regroup pending после merge. `coordinated_corpus.py:63`, `:100`, `:123`. | Lifecycle smoke; полные Cisco S1/P2 с пустых base DB. | **Correctness:** coverage получен. **Cost/minimality:** 16,41/16,53 млн tokens, 11/10 Families, 116/131 Grok — хуже S0. | Static groups ошибочны; regroup не меняет started groups; нет честного wall-time comparison. | **EXPERIMENTAL** |
| **Isolated workers + durable manifest + deterministic resume** — R045 | Отдельные DB/processes, coordinator-only writer, job/status/candidate и attempts. `group_worker.py:37`, `coordinated_corpus.py:638`, `:667`. | Lifecycle S1/P2; Cisco manifests; unit replay/resume. | **Correctness/recovery:** candidates восстанавливаются, metrics добавляются один раз. **Parallel wall:** не доказан. | Оба Cisco manifests имеют 24 attempts вместо 15 initial groups; recovery меняет условия. | **EXPERIMENTAL** |
| **Deterministic merge + Grok dedup/remap** — R045 | Для фиксированных candidates объединить revisions и переиспользовать same definitions; конфликт имени получает hash suffix. `coordinated_corpus.py:161`, `:169`, `:392`. | Unit identical/conflict; offline merges; global replay. | **Correctness:** merge работает. **Minimality:** недостаточно; original S1/P2 остаются раздутыми. | Model research не детерминирован; deterministic относится только к merge данных. | **EXPERIMENTAL** |
| **Canonical Family по msg_id/program** — R045 | Одинаковый stable message ID должен вести в одну Family, варианты — в revisions. `coordinated_corpus.py:275`, `:296`. | Canonical-base snapshots 3 Families и full coverage; unit shared dispatch. | **Post-hoc minimality:** 3 Families получены. **Cold research:** не доказано. | Heuristic regex six digits/IPSSI и free-text dispatch не универсальны; не переносить как скрытый workaround. | **EXPERIMENTAL; stable Family identity нужна нативно** |
| **Exact disjoint set cover** — R045 | Выбрать непересекающиеся revisions, покрывающие фактический execution set. `coordinated_corpus.py:341`, `:373`. | Offline candidates S1/P2; unit cover. | **Recovery:** канонические 3 Families. Не нашёл путь к S0 из исходных candidates. | Exhaustive `2^N`; для полного coverage потребовалось около десяти revisions; нет масштабирования. | **EXPERIMENTAL** |
| **Grok-weighted cover** — R045 `d908100` | Минимизировать уникальные Grok definitions, затем revisions. `coordinated_corpus.py:341`. | Regression `tests/test_coordinated_corpus.py:347`; offline S1/P2. | **Correct selection rule:** unit доказан. **Фактический результат:** те же 92/106 Grok, альтернативы не найдены. | Не является самостоятельным улучшением snapshots или research cost. | **EXPERIMENTAL** |
| **Merge-time pruning** — R045 `d908100` | Импортировать Grok только из preferred/new revisions, не весь worker Registry. `coordinated_corpus.py:420`, `:447`. | Unit `tests/test_coordinated_corpus.py:301`; offline cold merges. | **Minimality:** 116→92 и 131→106 за счёт 24/25 unreachable constructions. **Research tokens:** не меняются. | Это offline replay candidates, не новый холодный coordinator run; всё ещё далеко от S0=19. | **EXPERIMENTAL / offline maintenance** |
| **Execution-equivalence reuse** — R045 `d908100` | Не создавать revision, если schema/constraints и captures/residual совпадают на candidate Evidence. `coordinated_corpus.py:258`, `:429`. | Unit `tests/test_coordinated_corpus.py:313`; offline merge. | **Correctness/unit:** работает. **Боевой эффект:** в cold merges reused=0; выгода не показана. | Доказывает equivalence только на candidate Evidence, не на всех RAW; numeric identity/selection нужно сохранить. | **EXPERIMENTAL; не включать по умолчанию** |
| **Verified merge + global ambiguity rollback** — R045 | После merge проверить global dispatch и атомарно откатить Registry при ambiguity. `coordinated_corpus.py:523`, `:535`. | Unit rollback; P2/S1 recovery; full coverage. | **Correctness/recovery:** конкретный coordinator defect исправлен. | Backup/copy целой SQLite и full dispatch не являются minimal stable publication; связано с coordinator. | **EXPERIMENTAL для coordinator; транзакционная publication — ACCEPT принцип** |
| **Post-hoc atomic/exact dedup и execution-equivalent composite merge** — R045 `grok_dedup.py` | Сократить готовый Registry с полным before/after execution и rollback одной замены. `grok_dedup.py:190`, `:326`, `:420`. | Все 1763 Cisco на замену; compact S1/P2; dedup unit tests. | **Post-hoc minimality:** S1 34→22, P2→19; coverage/replay/parity сохранены по summaries. **Research cost:** нулевое улучшение уже потраченных tokens. | Многие промежуточные snapshots; compact embeddings=0; equivalence ограничена corpus; не agent trajectory. | **EXPERIMENTAL, только отдельный offline maintenance** |
| **Pairwise relaxed/composite dedup** — R045 | Перебирать behaviorally близкие patterns до accepted equivalence. `grok_dedup.py:373`, `:420`. | Durable progress, rollback/resume; compact recovery. | **Minimality recovery:** помог достичь 22/19. **Cost:** дорогой перебор, не research prevention. | Не доказывает общую regex equivalence; остановлен как основное направление; противоречит цели minimal runtime. | **REJECT из 1.0.0 runtime** |
| **Orphan/unreachable pruning** — R045 | Удалить patterns вне closure исполняемых layers/stages. `grok_dedup.py:241`, `:305`. | Unit rollback; full Cisco execution; mergefix/compact snapshots. | **Post-hoc minimality:** unreachable constructions удаляются без execution diff. | Нужен свежий closure и full parity; не уменьшает research cost; не запускать автоматически при publish. | **EXPERIMENTAL, offline only** |
| **Compact sibling Evidence diff** — R045 `d908100`, default off | Показать только changed span и capture differences для minimal revision. `agent.py:200`, `:231`. | Synthetic A/B; Cisco line 201 spot; полный S0 sibling; unit prompt. | **Полный отрицательный cost result:** +20,2% tokens, +2 revisions; spot был положительным, synthetic — отрицательным. | Full run имел wrong-family sibling; нельзя отличить вред diff от отсутствия guard; replay speedup не относится к model research. | **REJECT из stable 1.0.0** |
| **Wrong-family guard по msg_id** — после sibling full run | Не подставлять Evidence другой stable message ID. `agent.py:218`; tests `tests/test_lifecycle.py:232`. | Только unit regression после run. | **Unit correctness:** guard работает на fixtures. **Corpus cost/correctness:** не оценено в новом run. | Не был включён в завершённый full sibling run; не реабилитирует механику без доказательств. | **REJECT из 1.0.0; сохранить как experimental test** |
| **DuckDuckGo внешний поиск** — R004/R005 | Проверять смысл неоднозначных значений, не lexical grammar. `tools.py:179`. | R004/R005 single Cisco; R018 нестабильные/empty/timeout results. | **Semantics:** иногда повышает осторожность. **Cost:** R005 десятки вызовов; corpus не требует поиска. | Snippets не полные источники; сеть и RAW privacy; не нужен replay. | **EXPERIMENTAL, opt-in; в minimal prompt не обязателен** |
| **DAG visualizations** — R043 `095ddca` | Показать Family/parser/Grok graphs и replay usage. `visualize_dags.py`. | HTML/SVG сохранены в `research/visualizations/`. | **Наблюдаемость только.** Не меняет correctness/minimality/tokens. | Offline report tool; не runtime dependency. | **EXPERIMENTAL / offline diagnostics** |
| **Web UI, MP normalization/mapping, Rust** — R027–R034/R037; archive `a8f4878` | Были downstream/application contours. | Full Rust Cisco/Juniper/Symantec и scoped production checks. | Исторические результаты полезны, но не отвечают на parser-only DAG 1.0.0. | Не входят в active acceptance; не переносить зависимости и API. | **REJECT из 1.0.0; сохранены в `archive/full-stack`** |

## 4. Честные итоги исследований

### 4.1. Что можно считать доказанным

- **Детерминированная execution core работает:** Grok fullmatch, layers, structured codecs, residual, captures, schema/types/constraints, positive/negative examples и replay.
- **Сохранённое знание переиспользуется:** принятые Registries покрывают свои corpus без модели; SQLite переживает restart; latest+historical fallback необходим для части вариантов.
- **Независимые gates полезнее самооценки модели:** R019, R039, R042 и CommuniGate traces доказали дефекты при формально успешном coverage или JSON.
- **DAG primitives решают конкретные структурные задачи:** pinned dependencies, shared leaf/envelope, явные source links, immutable execution identity и failed-node diagnosis. Это основание для архитектуры, но не доказательство cost superiority.
- **S0 — текущий лучший research baseline**, потому что среди завершённых полных Cisco runs с доступными tokens он одновременно имеет полное coverage/replay/quality acceptance, наименьшие observed calls/tokens и наиболее компактную исходную структуру: 3/9/19, 119 calls, 5 758 747 tokens. Сравнение с R018/R020 по tokens невозможно, а повторная variance S0 не измерена.

### 4.2. Что работает, но не даёт доказанной экономии

- Diagnosis, neighborhood, envelope reuse, saved execution, Response reference, baseline hydration и MEMORY полезны по отдельным correctness/observability причинам. Только traces однозначно улучшили объяснимость; ни одна механика не получила общего controlled token/wall win.
- R041 AxelNAC clean-4 был лучше R040, но другие clean runs показали обратное; R043 Cisco был значительно дороже R041. Нельзя выбирать лучший run как доказательство механики.
- R044 дешевле R043 на 49,2% и R041 на 9,2%, S0 дешевле R044 на 29,7%. Это факты конкретных runs, но prompts/tools/models contexts менялись вместе; они не изолируют DAG effect.
- **DAG против flat по стоимости исследования не проверялся чистым экспериментом.** Это не отменяет принятое DAG-native решение и не требует переоткрытия спора.

### 4.3. Что оказалось неуспешным

- Split/unified multi-stage orchestration R038 — функционально хуже единого ReAct в сохранённых сравнениях.
- Drain3 batch R036 — меньше research count не компенсирует фрагментацию, Evidence regression и потерю Research.
- Coordinator S1/P2 — correctness recovery достигнут, но minimality и research cost провалены относительно S0. P2 против S1 `+0,74%` выполняет лишь формальный лимит `P2 <= S1+20%`; это не польза параллельности.
- Sibling diff — полный Cisco отрицателен; wrong-family guard не оценён отдельно. Механика остаётся выключенной (`agent.py:231`).
- Pairwise relaxed/composite dedup — создаёт compact snapshot ценой offline перебора, но не предотвращает research cost. Это не production trajectory.

### 4.4. Какие выводы изменились после synthetic/spot

- «Покрытие означает хороший parser» опровергнуто synthetic lifecycle R042: opaque `message` покрывал RAW, но терял TLS/IP structure.
- «Sibling diff сократит revision cost» не подтвердилось: synthetic был дороже, Cisco line 201 был дешевле, полный Cisco стал на 20,2% дороже и создал две дополнительные revisions.
- «Coverage/replay доказывают отсутствие Registry defects» опровергнуто R039: canonical replay проходил при невалидном example, другой preflight имел ambiguity.
- «Diagnosis сокращает исследование» осталось гипотезой: AxelNAC spot улучшился, Cisco R043 ухудшился, а NodeDiagnosis на ICMP не локализовал конкретный `/port`.
- «Post-hoc set cover/dedup доказывает coordinator minimality» неверно: оно работает с уже созданными candidates и не восстанавливает холодную траекторию.

### 4.5. Какие acceptance выполнены только post-hoc или с оговорками

- R020 итоговый Registry прошёл после `quality_repair`; clean rerun после добавления всех save gates не выполнялся.
- R021/R023 имели metadata repair; это accepted snapshots, не чистые траектории без вмешательства.
- S1/P2 **correctness** доказана на исходных runs. **Families/Grok threshold** выполнен только на compact snapshots 3/22 и 3/19 против R044 3/24; у исходных 11/116 и 10/131 он провален.
- S1 промежуточный recovery в R045 section 16 имел 34 Grok; финальный R045/R046 — 22. `.tmp_logicore/r045-canonical-s1-compact.pre-composite.summary.json:18` и финальный summary доказывают, что это последовательные snapshots, а не один результат.
- Mergefix S1/P2 92/106 — offline merge без модели; отдельные acceptance summaries не найдены. Их нельзя называть холодными model runs.
- Compact snapshots имеют 0 semantic embeddings по прямому SQL. Их structural replay не проверяет retrieval после recovery; перед promotion нужен rebuild.
- S1/P2 wall time не доказан. Manifests показывают 24 attempts на 15 итоговых groups в каждом run; `duration_seconds` в coordinator summary — текущий process, не вся история исследования.
- Полные per-line flat/DAG parity JSON для всех поздних runs не найдены. Сообщённые нулевые mismatches сохранены в отчётах, но release должен создать воспроизводимый parity artifact при миграции.
- Native DAG cold model research не проверялся: все текущие model runs строят flat `Response`/`parser_families`, а DAG получается через adapter. Это ограничение должно быть в release notes, не скрыто за словом «DAG-native».

### 4.6. Почему compact S1/P2 нельзя выдавать за холодный coordinator success

```text
Исходный cold coordinator research
  → уже потрачены 16 409 817 / 16 531 549 tokens
  → получены 11/10 Families, 116/131 Grok
  → offline canonical merge / pruning / pairwise recovery
  → compact 3/11/22 и 3/10/19
  → replay без модели
```

Последний шаг доказывает только то, что **существует корректное post-hoc представление текущего corpus**. Он не показывает, что coordinator сам создаст такую структуру на новом corpus, не возвращает tokens и не проверяет semantic retrieval после изменения Registry. Именно поэтому baseline остаётся исходный S0, а не compact P2 с теми же 19 Grok.

## 5. Архитектурный контракт DAG 1.0.0

### 5.1. Принятое решение и текущие release-блокеры

**1.0.0 будет DAG-native.** Flat не является конкурентным runtime. Его роль — чтение старых SQLite, regression oracle и явный export.

| Текущий дефект | Доказательство | Обязательное решение |
|---|---|---|
| Flat tables — фактический source of truth | `storage.py:21`; `dag_adapter.py:236` читает все `parser_families` | Ввести durable DAG schema и загрузку напрямую из неё. После миграции legacy только read-only. |
| DAG перестраивается и кешируется по списку flat revisions | `dag_adapter.py:257` | `DAGRegistry` загружает durable graph; cache key — `registry_content_version`, не независимая модель. |
| Pipeline работает через `compatibility.family` | `dag_adapter.py:80`; `dag_runner.py:21` | Native execution union `grok \| codec \| identity`; compatibility family только в importer/oracle. |
| SemanticFamily/DispatchRule не реализованы | Только `dag_schemas.py:80`, `:85` | Family стать durable; отдельный DispatchRule удалить, constraints остаются на edges/bundles. |
| Evidence и status мутируют «immutable» objects | `dag_registry.py:79` объединяет Evidence; `:142` меняет status; `dag_adapter.py:68` дописывает Evidence | Исполняемый content immutable; Evidence и status history отдельные append-only records. |
| Bundle ID не content hash, collision возвращает existing | `dag_registry.py:103` | `bundle_id` из canonical executable content; numeric family revision — уникальный alias, не overwrite. |
| Rich Evidence не сохраняется | `dag_schemas.py:90` без использования; `storage.py:38` хранит RAW list | Минимальный durable Evidence ledger с positive/negative kind, expected captures, scope и provenance. |
| 30 tools дублируют Grok/pipeline и flat/DAG смысл | `tools.py:693` | Один DAG API и маленький stable toolset; старые names только в compatibility adapter. |

### 5.2. Единый source of truth и persistence

**Формат:** один versioned SQLite file, `registry_format=dag-v1`, `schema_version=1`. JSON используется для canonical payload и export, но не как второй независимо изменяемый Registry. In-memory graph, semantic index и compiled regex — производные и удаляемые/перестраиваемые.

Минимальные logical tables; физические имена можно реализовать без смены контракта:

| Таблица / запись | Содержимое и инвариант |
|---|---|
| `schema_metadata` | `registry_format`, `schema_version`, content version, creation/migration provenance. |
| `families` | Stable `family_id`, semantics, dispatch identity/description. Не содержит executable layers и не перезаписывается при новой grammar. |
| `nodes` | Stable `node_id`, `family_id`, role `envelope/payload/message`. |
| `grok_revisions` | `revision_id`, name, numeric revision, definition, pinned dependency IDs, description/examples metadata. Executable payload immutable. |
| `parser_revisions` | `revision_id`, `node_id`, numeric node revision, discriminated execution `grok/codec/identity`, pinned Grok refs, schema/constraints. Immutable. |
| `composition_edges` | Parent/child `revision_id`, source capture или `$input`, link constraints; immutable content. |
| `bundles` + ordered path | `bundle_id` content hash, `family_id`, numeric bundle revision, ordered NodeRefs/edges, capture fields, record schema/constraints. Никакого full flat `family` payload. |
| `bundle_status_history` | `draft/validated/published/deprecated`, время и validation report reference. Статус не меняет executable bytes/hash. |
| `evidence` + links | Append-only `evidence_id`, RAW, kind positive/negative, expected captures, node/bundle scope, parent context/provenance, issues. Не входит в executable hash. |
| `research_results` / traces | Typed Response/decision, bundle reference, trace/run IDs, model metrics и validation report. Не участвуют в dispatch. |
| `feedback` | Сохранить текущий журнал, связать с family/bundle/revision IDs. |
| `semantic_embeddings_v2` или successor | Только derived index с `content_hash/model/index_version`; удаление и rebuild не меняют execution. |

**Правила записи:**

- Все executable writes идут только в DAG tables. Нет dual-write в `parser_families` и нет второго flat Registry, который можно изменить независимо.
- Канонический JSON: отсортированные ключи, фиксированные separators и явный `schema_version`; текущий SHA-256 approach можно сохранить (`dag_registry.py:9`).
- JSON export детерминирован и содержит полный pinned closure. Он предназначен для backup/migration/replay, но при импорте проходит те же gates.
- `grok_patterns` и `parser_families` после миграции доступны только read-only importer/oracle. `runtime.execute_family` (`runtime.py:6`) не вызывается stable DAG runtime.
- Приложение имеет версию `1.0.0`; формат Registry имеет собственный `schema_version`. Следующее несовместимое изменение формата требует новой schema version и migration, а не молчаливого `ALTER` исполняемых definitions.

### 5.3. Неизменяемые revisions и lifecycle

**GrokRevision hash:** `schema_version + name + definition + ordered pinned dependency revision IDs`. Description/examples могут иметь отдельную metadata revision; executable definition никогда не меняется на месте.

**ParserRevision hash:** `schema_version + node_id + execution variant/payload + pinned Grok closure + record_schema + constraints`. Numeric revision растёт на node; Evidence, descriptions, timestamps и status не меняют hash.

**ParserBundle hash:** `schema_version + family_id + ordered node revision IDs + ordered edges/source/constraints + output capture contract`. Numeric `family_id@revision` остаётся удобным alias к неизменному `bundle_id`, но не заменяет content identity.

**Lifecycle:**

```text
draft с точными immutable refs
  → validated: closure + evidence + baseline + quality/sibling checks пройдены
  → published: атомарная transaction, global ambiguity gate пройден
  → deprecated: не выбирается для новых записей, но остаётся доступен для replay/migration
```

- Изменение любого executable поля создаёт новый draft/revision ID; нельзя редактировать published.
- Дополнение Evidence не меняет revision; это новая link/validation event. Публикация требует явного validation report на текущем Evidence set.
- `published` не удаляется при появлении новой revision. Historical replay по старому `bundle_id` всегда возможен.
- Latest-first — производная published selection policy. При равенстве executable path допустим deterministic newest-wins из R043; при разных accepted routes — ошибка ambiguity, не произвольный первый.
- `draft` и failed `validated` никогда не участвуют в dispatch. Старые invalid Registries не получают задним числом статус published только потому, что покрывают corpus.

### 5.4. Минимальный публичный API/tools

Сейчас `TOOLS` содержит 30 entries (`tools.py:693`). В стабильном контуре предлагается 15 операций; названия здесь — целевой контракт, до выпуска их надо зафиксировать в schema snapshots.

| Операция 1.0.0 | Назначение и какие текущие tools объединяет |
|---|---|
| `search_parsers` | Families/bundles candidates + compact neighborhood; объединяет semantic Family/parser и list fallback. Similarity никогда не публикует parser. |
| `search_grok` | Semantic/substring/exact lookup и neighborhood GrokRevision; один вход вместо трёх search/get forms. |
| `execute_saved` | Выполнить published/historical bundle по точной ссылке; наследник `execute_parser_revision`. |
| `execute_draft` | Выполнить candidate DAG до save; заменяет дубли `execute_grok_parser`/`execute_pipeline_parser`. |
| `execute_grok` | Исполнить атом или составную GrokRevision на конкретном input. |
| `diagnose` | Вернуть NodeDiagnosis и при необходимости вложенный GrokDiagnosis; один публичный diagnosis entry. |
| `probe_format` | Детерминированные structured candidates/params. `try_parse` остаётся внутренней codec helper или вызывается через draft execution. |
| `validate_candidate` | Единый Evidence/baseline/schema/constraints/quality report для Grok и codecs. |
| `save_grok_revision` | Сохранить immutable GrokRevision после examples/dependency gates. |
| `save_bundle_draft` | Сохранить точные node/parser revisions, edges и bundle path; не сохранять вторую flat Family. |
| `publish_bundle` | Выполнить полный publication transaction и вернуть validation/report reference. |
| `get_bundle` | Получить точный immutable bundle/closure; full read только при подтверждённой необходимости. |
| `report_feedback` | Зафиксировать ограничение/unknown с Evidence. |
| `list_open_feedback` | Найти существующие проблемы до создания дубля. |
| `resolve_feedback` | Закрыть resolved или принять обоснованную uncertainty. |

`current_time`, отдельные `get_parser_research`, `save_parser_family`, `save_pipeline_family`, отдельные validate/evaluate forms и sibling/coordinator helpers не входят в stable model tools. Старые имена допускаются только в compatibility facade на время migration.

Для обычного исполнения вне агента нужен маленький runtime API: `parse(raw, bundle_id=None) -> ParserResult`, `dispatch(raw)`, `diagnose(...)`, `replay(evidence/corpus)`. Он не создаёт model client и не вызывает embeddings.

### 5.5. Минимальная research trajectory

```text
1. Deterministic dispatch опубликованных DAG bundles.
2. Если coverage отсутствует: search_parsers/search_grok с compact neighborhood.
3. execute_saved ближайших candidates.
4. diagnose самого глубокого failed node и, если возможно, pinned Grok atom.
5. Создать минимальную новую Grok/ParserRevision и CompositionEdge/Bundle; не менять published content.
6. execute_draft + validate_candidate на новой Evidence и правильном baseline scope.
7. save_grok_revision/save_bundle_draft; publish_bundle после всех gates.
8. execute_saved опубликованного bundle.
9. Response с typed decision и saved bundle reference; без повторной генерации parser JSON.
10. Полный trace и фактические calls/tokens; unresolved problem → Feedback.
```

**Decision semantics:**

| Decision | Условие и обязательные действия |
|---|---|
| `reuse` | Существующий published bundle полностью подходит. Никаких новых revisions; Response ссылается на него. |
| `new_variant` | Та же stable Family/dispatch identity, но нужна новая grammar/path. Новый bundle revision на точных refs. Candidate проверяется на новых Evidence; baseline — на своих старых. Если это compatible extension, candidate дополнительно обязан пройти всю прежнюю Evidence; specialized variant не обязан принимать несовместимые старые RAW. |
| `new_family` | Новый stable dispatch identity или несовместимая semantics. Новая Family + первый bundle; двусторонние cross-family и global gates обязательны. |
| `unknown` | Недостаточно доказательств или нет безопасного parser. `parser/bundle=null`, blocking Feedback, никакой публикации и ложного coverage. |

`extend_layer` перестаёт быть неоднозначным публичным decision: это **внутренний patch kind** `new_variant`. При этом различие regression scope `compatible extension` против `specialized variant` сохраняется явным validation полем; его нельзя потерять ради более короткого enum.

### 5.6. Execution, diagnosis, replay и gates

**Execution:** каждый ParserRevision имеет один из трёх вариантов:

- `grok`: fullmatch pattern + pinned Grok closure;
- `codec`: `cef/csv/kv` + validated params;
- `identity`: только явный payload-owner forwarding, без captures.

`CompositionEdge.source` выбирает вход следующего узла. Отсутствие source, failed node, link constraint или nonempty residual возвращает ParserResult с trace/failed_layer/issues; не происходит fallback на opaque `message`.

**Diagnosis:** сначала deepest failed node, затем parent context и matched/residual, затем Grok failing path. `confirmed` означает exact atomic failure; `candidate` — предположение composition. Существующее ограничение диагностики обязательных atoms вроде `/port` остаётся documented limitation, а не скрытая гарантия.

**Replay:** новый процесс открывает SQLite, загружает только нужные published/historical immutable bundles, исполняет RAW и сверяет captures/residual/selection. Model calls, embeddings и сеть — 0. Semantic search нужен только для нового research.

**Обязательные gates до published:**

1. Все dependencies существуют, closure ациклична, refs точные, numeric IDs не перезаписаны.
2. Positive Grok examples принимаются, negative отклоняются; registry audit чист.
3. Candidate Evidence успешна: captures/expected, required/types/ranges, constraints, пустой residual и extraction quality.
4. Baseline выполняется с собственной schema/constraints/Evidence; compatible extension проходит старую+новую Evidence.
5. Negative Evidence не принимается на указанном scope; sibling и двусторонние cross-family checks чисты.
6. Ровно один допустимый route после selection policy. Несколько разных executable paths — blocking ambiguity; ноль — uncovered, а не success.
7. Нет open blocking Feedback; accepted uncertainty остаётся видимой и не считается semantic proof.
8. Publication и global verification атомарны; ошибка восстанавливает прежний content version без model repair.
9. Повторный `execute_saved` после publish воспроизводит тот же результат; Response содержит именно эту saved reference.

### 5.7. Версионирование и миграция существующих Registries

1. **Dry-run и backup.** Открыть legacy SQLite read-only, записать source hash/schema/report. Не изменять исходник.
2. **Import atoms/composites.** Вычислить dependencies из `%{NAME}`, создать pinned GrokRevisions, отклонить cycles/unknown; сохранить ID mapping.
3. **Import layers/pipelines.** Каждый GrokLayer становится node revision+edge. Grok envelope и CEF/CSV/KV stages становятся native `grok/codec` revisions; identity owner создаётся только где нужен. `compatibility.family` не переносится в durable runtime.
4. **Разнести Family и path.** `family_id` сохраняется как stable alias; старая `parser_families.revision` отображается в bundle revision. Старые numeric gaps и удалённые invalid revisions записываются в migration map, а не молча перенумеровываются.
5. **Evidence/Response/Feedback.** Перенести RAW и expected, связать research results/traces и журнал. Для legacy без valid examples нельзя автоматически объявлять published: нужен offline validation/repair или статус legacy draft; исходник остаётся доступен oracle.
6. **Parity перед switch.** На всех saved Evidence и доступных боевых corpus сравнить `ok`, captures, residual и selected logical Family/revision. Найденные отличия блокируют migration. Это regression check, не новый research.
7. **Атомарный switch.** Создать новый DAG SQLite, проверить все gates, затем переключить configured path. Legacy файл заморожен read-only; rollback — вернуть путь к нему, без двусторонней синхронизации.
8. **Rebuild derived indexes.** Перестроить semantic embeddings после migration/recovery. Для compact S1/P2 это обязательно, потому что сейчас embeddings=0. Rebuild не входит в replay и не меняет executable hashes.
9. **Export.** Разрешить детерминированный DAG JSON export с `schema_version` и полной closure. Flat export помечен `legacy` и не может быть импортирован обратно без того же migration pipeline.

### 5.8. Что не входит по умолчанию

| Механика | Решение для 1.0.0 |
|---|---|
| Sibling diff и wrong-family guard | Не включать и не вызывать из stable prompt. Код можно оставить в explicit experimental module с сохранёнными negative traces. |
| Coordinator/workers/grouping/manifest/merge/set cover | Не входят в stable agent runtime. Сохранить как отдельный experimental runner, без shared writable Registry с stable process. |
| Pairwise relaxed/composite dedup | Не включать. Не делать release dependency и не запускать автоматически. |
| Exact dedup, execution-equivalence и orphan pruning | Только отдельный **offline maintenance tool** на копии Registry, с backup, corpus hash, полным captures/residual/selection diff, rollback и semantic rebuild. Не вызывается агентом или publish. |
| Batch Drain3/TF-IDF | Не входит. Исторические ResearchBatch artifacts читаются только при необходимости migration. |
| DuckDuckGo | Не нужен минимальной lexical trajectory; optional experimental integration, никогда не участвует в replay. |
| Visualizations | Offline diagnostics, не stable runtime. |
| Web UI, MP SIEM normalization/mapping/taxonomy, Rust | Архив `archive/full-stack`; не переносить и не добавлять в parser-only package. |

## 6. План стабилизации без новых исследований

### 6.1. Работы по выпуску

| Шаг | Затрагиваемые файлы | Проверяемый результат |
|---|---|---|
| **1. DAG persistence и migration** | `dag_schemas.py`, `dag_registry.py`, новый `dag_storage.py`, `storage.py`, `dag_adapter.py`, `runtime.py`, `corpus.py`; `tests/test_dag.py`, новый focused migration test module | Свежий процесс открывает DAG SQLite без `parser_families`; native Grok/codec/identity execution; hashes/stable aliases; lifecycle history; backup/dry-run/rollback; no dual-write; migration report для каждого source. |
| **2. Публичный API/tools** | `tools.py`, `schemas.py`, `validation.py`, `agent.py`; `tests/test_parser_core.py`, `tests/test_lifecycle.py` | В stable `TOOLS` только зафиксированные 15 операций; discriminated candidate schemas; saved bundle reference; unknown без parser; legacy tool names отсутствуют в stable agent и доступны только importer. |
| **3. Минимальные prompts** | `prompts.py`, `agent.py`, `checkpoint.py` | Prompt описывает только dispatch→search→execute→diagnose→minimal DAG revision→validate→save/publish→execute_saved→reference. Нет sibling diff/coordinator/flat Family instructions. Recorded/simulated lifecycle driver проходит tool sequence без живой модели. |
| **4. Изоляция experimental кода** | `coordinated_corpus.py`, `group_worker.py`, `grok_dedup.py`, `batch_corpus.py`, `log_batching*.py`, `visualize_dags.py`, sibling functions в `agent.py`; `pyproject.toml`, `.gitignore` | Stable imports не загружают experimental modules; `PARSER_SIBLING_DIFF` отсутствует из stable path; offline tools требуют явную копию/backup. После изоляции удалить неиспользуемые stable dependencies вроде Drain3/logparser/scikit-learn по фактическому import graph, не добавляя новых библиотек. |
| **5. Regression suite на существующих данных** | `tests/test_parser_core.py`, `tests/test_dag.py`, `tests/test_lifecycle.py`, `tests/test_feedback.py`; `fixtures/dag/*`, `fixtures/axelnac/raw.log`, `data/artifact_cisco_firewall.log`, `research/r034-symantec-kv.log`; новый corpus manifest | Единый offline suite покрывает fullmatch/residual, positive/negative, old+new Evidence, shared leaf/envelope, immutable old bundle, cycles/unknown, codecs, ambiguity, quality, Response reference, feedback recovery и replay. Внешние corpus пути задаются явно и проверяются hash; unavailable input явно блокирует соответствующий release check, а не пропускается молча. |
| **6. Replay, parity и migration checks** | `corpus.py`, `dag_runner.py`, `runtime.py`, `dag_adapter.py`, новый migration/parity runner; существующие `research/*.db`, summaries/progress | Для исходника и migrated DAG совпадают `ok/captures/residual/logical selection` на всех Evidence и доступных corpus. Отдельный machine-readable parity report содержит counts/mismatches. Повтор в новом процессе: 0 model/network calls, 0 tokens. Invalid legacy Registries отклоняются. |
| **7. Документация** | `README.md`, `research/README.md`, `research/047-dag-v1-stabilization.md`, новый короткий DAG format/migration guide, `pyproject.toml` | Актуальные R044–R046 и S0 baseline; отличие Family/ParserBundle/ParserRevision; persistence/schema version; stable tools; offline maintenance; архив; ограничения golden/cost/wall/native model evidence. Version становится `1.0.0`. |
| **8. Release readiness** | CI/test configuration, `pyproject.toml`, release checklist | Все проверки ниже зелёные на самом release tree; `git diff --check`; нет generated logs/DB в commit; source artifacts и hashes задокументированы; нет unresolved release blocker. |

### 6.2. Обязательная матрица regression fixtures

| Набор | Что проверять |
|---|---|
| `fixtures/dag/grok_cases.json`, `composition_cases.json`, `lifecycle_cases.json` | Atomic/composite diagnosis, shared leaf, unknown/cycle, old+new Evidence, latest/historical и negative boundaries. |
| `fixtures/dag/agent_structure_cases.json`, `agent_negative_cases.json`, `agent_lifecycle_corpus.log` | Structured terminal, broad capture, TLS suffix, lexical IP и KV pipeline. Synthetic статус явно сохраняется в отчёте. |
| `fixtures/axelnac/raw.log` + accepted R040/R041/R043 Registries | Four real RAW, captures/source maps, newest identical path, historical fallback, migration parity и replay. |
| Cisco `data/artifact_cisco_firewall.log` + R020/R041/R043/R044/S0 | Legacy compatibility, полный 1763 replay и migration parity. S0 — promotion candidate с 3 logical Families/9 bundle revisions/19 Grok до любого optional offline maintenance. |
| Symantec `research/r034-symantec-kv.log` + R044 clean-3 | 997 native codec replay, quoting/empty/positionals и migration parity. |
| Juniper и Unix R044 | 26 и 143 RAW; проверка внешних absolute inputs по зафиксированным hash, full replay и migration parity. |
| Solaris R023 | Все сохранённые Evidence и доступные 66 текущих RAW; отдельная проверка WARNING 67 из progress. Нельзя заявлять полный current 67-file corpus без исходного файла. |
| CommuniGate R024/R044 + causal traces | Только saved Evidence и воспроизведённые defects baseline/Response. Не включать несуществующий полный 24/24 acceptance. |
| Original S1/P2 и compact snapshots | Migration stress для 116/131 и 22/19 Grok, deterministic mapping и replay. Они не promotion candidates и не proof cold minimality. Compact indexes должны быть перестроены перед retrieval test. |
| Invalid R039/R040 legacy | Отказ acceptance при invalid examples и ambiguity; никакого автоматического published. |

### 6.3. Критерии готовности 1.0.0

1. **Единственный источник истины.** Stable runtime не пишет и не читает executable state из `parser_families` после migration; SQL/write guard и tests это доказывают. Нет dual-write.
2. **Durable identity.** После restart те же `revision_id/bundle_id`, definitions и pinned refs. Изменение опубликованного content невозможно; Evidence/status история не меняет executable hashes.
3. **Native execution.** Grok, CEF/CSV/KV и identity работают без `compatibility.family`; fullmatch/residual/captures/trace/failed_layer сохранены.
4. **Lifecycle.** Только published dispatch; draft/validated/failed не участвуют; deprecated доступен для replay; publication transaction и ambiguity rollback проверены на durable DB.
5. **Regression correctness.** Все текущие и новые focused offline tests зелёные; принятые corpus из матрицы покрыты; `uncovered=[]`, `ambiguous=[]`, `registry/adapter issues=[]`, open blocking=0.
6. **Migration parity.** Machine-readable отчёт на каждый promoted Registry: ноль mismatches по `ok`, captures, residual и logical selection на всех Evidence и доступных corpus. Legacy input не изменён, backup/rollback проверен.
7. **Replay.** Повторный свежий процесс не создаёт model/embedding clients и не обращается к сети; calls/tokens=0, результат детерминирован. Initial и replay summaries не перезаписывают друг друга.
8. **Evidence и negatives.** Positive/negative scope, expected captures, baseline hydration и compatible/specialized regression различены. Invalid examples/dependencies и known R019/R039/R042 defects отклоняются.
9. **Stable tool contract.** Schema snapshots содержат ровно выбранные операции; duplicate Grok/pipeline/flat APIs и experimental flags не попали в stable agent. `unknown` не создаёт published parser.
10. **Experimental isolation.** Coordinator, workers, sibling diff и post-hoc dedup не импортируются stable runtime. Offline maintenance работает только на копии и создаёт full execution diff/backup/resume report.
11. **Semantic index.** После migration/recovery index соответствует текущим entity IDs/content hashes. Replay от него не зависит. Для compact S1/P2 нулевой index устранён перед любым retrieval claim.
12. **Доказуемость релиза.** `uv run pytest -q` и release regression commands завершены на итоговом дереве; `git diff --check` чист; manifest содержит code commit, Registry schema/source hashes и parity report IDs.
13. **Честные заявления.** Не заявлять DAG cost superiority, минимальность всех Registries, universal semantic correctness, parallel speedup или cold native-DAG model acceptance. Для них в отчёте остаётся «не проверено».
14. **Без новых исследований.** Для release не требуются model/API research, новые coordinator runs или новые optimisation experiments. Достаточно deterministic migration, simulated tool lifecycle, существующих traces/fixtures/corpus и replay.

## Финальная фиксация

### 1. Что проверили

Проверен весь доступный путь R001–R046: от одной Cisco RAW и typed Response до SQLite Registry, quality gates, structured codecs, batch, Feedback, DAG adapter, lifecycle, боевых Cisco/AxelNAC/Juniper/Unix/Solaris/CommuniGate/CEF/Symantec, traces, S0/S1/P2, sibling A/B и recovery. Ключевые counts/tokens сверены с initial/replay summaries, progress, manifests, traces и read-only SQLite. Текущий suite — 125 passed. R013 и часть независимых parity artifacts не найдены; это записано явно.

### 2. К чему пришли

Система умеет создавать и детерминированно переиспользовать parsers, но coverage не равен semantic correctness, а post-hoc minimality не равна дешёвому research. Единый ReAct и независимые gates оправданы. S0 — лучший сохранённый Cisco research baseline. DAG выбран за композицию, версионирование и diagnosis, **не за доказанную экономию над flat**. Coordinator и sibling diff не дали основания для stable runtime.

### 3. Что входит в DAG 1.0.0

Один durable DAG SQLite; stable Family; immutable GrokRevision/ParserRevision/ParserBundle с pinned dependencies; CompositionEdge; native Grok/codec/identity nodes; Evidence и baseline; draft→validated→published→deprecated; latest+historical dispatch; единый ReAct; execution/diagnosis/replay; quality/ambiguity/Feedback gates; saved bundle reference; маленький stable toolset; traces/metrics/retries; явная migration и deterministic export. Flat — только import/migration/export/oracle.

### 4. Что остаётся за пределами

Sibling diff, coordinator/workers/set cover/merge runtime, pairwise relaxed/composite dedup, автоматические post-hoc optimizations, batch Drain3/TF-IDF, обязательный web search, Web UI, MP normalization/mapping и Rust. Exact dedup/pruning допустимы только как отдельный offline maintenance на копии с full parity/rollback, не как agent trajectory.

### 5. Что необходимо именно для стабилизации

Реализовать DAG persistence и native codecs; разделить executable content, Evidence и status; провести однонаправленную migration без dual-write; сократить tools и prompts; изолировать experimental imports; закрепить regression fixtures/corpus hashes; создать machine-readable parity/replay reports; перестроить derived semantic indexes; обновить документацию и выполнить release checklist. **Новые исследовательские гипотезы и model/coordinator runs для этого не нужны.**
