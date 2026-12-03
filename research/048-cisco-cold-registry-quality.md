# R048 — Cisco cold: execution acceptance и аудит качества Parser Registry

> Срез: `cisco-cold-scope-20261203`, PostgreSQL release 15. Анализ выполнен по сохранённым summary/progress/traces, активному Registry и точечным offline probes. В рамках этого анализа код не изменялся. Это parser-only исследование: normalization, MP SIEM mapping и Rust export не оцениваются.

## Executive summary

1. **Execution acceptance пройден.** Cold start с пустой базы в итоге покрыл 1763/1763 RAW. Независимый offline replay повторил 1763/1763 за 27,281 s с нулём вызовов модели, ошибок, unknown и ambiguity.
2. **Стоимость в токенах хорошая, во времени — нет.** Получено 195 model calls и 5 632 436 tokens за 4605,518 s. Это минимум tokens среди найденных успешных полных Cisco cold-запусков с доступными provider metrics, но R045 S0 был быстрее примерно в 3,5 раза и использовал меньше вызовов.
3. **Качество captures на известном corpus высокое.** У всех 1763 replay-записей captures непустые, residual пуст, значения буквально присутствуют в RAW, key sets стабильны внутри каждого parser, проверенные числовые диапазоны корректны.
4. **Внутреннее качество Registry не соответствует принятой спецификации.** Все 12 Composite используют `syntax=grok`, `Literal` не создан ни разу, `BSD_DATETIME` и `HIT_MODE_INTERVAL` нарушают атомарность.
5. **Главная причина — разорванный контракт «prompt → tools → deterministic gates».** Prompt содержит правильные правила, но model schema и тулы позволяют нарушить их молча, а validators подтверждают только executability и self-consistency.
6. **Есть подтверждённый false positive.** RAW с `Feb 99 2023 99:99:99` покрывается parser. Причина не только в regex: `FieldSpec.type=timestamp` при execution означает лишь «значение является строкой».
7. **Embedding search восстановлен после исправления конфигурационного приоритета.** Cold использовал lexical fallback из-за stale shell-переменных поверх `.env`, а не из-за неисправного provider. После принудительной загрузки `.env` построено 49 vectors по 2560 dimensions; semantic ranking работает. Индекс по-прежнему охватывает только ParserDefinition/Literal/Atom/Composite.
8. **Итоговый статус:** принять как сильный execution/cost baseline и полезный Registry для данного corpus; не принимать как эталон качества генерации сущностей, полный semantic search по всем сущностям или доказательство универсальности.

## 1. Вход, артефакты и границы доказательств

| Элемент | Значение |
|---|---|
| Corpus | `data/artifact_cisco_firewall.log`, 1763 RAW |
| Cold run | `cisco-cold-scope-20261203`, новая пустая PostgreSQL DB |
| Replay | `cisco-cold-scope-replay-20261203`, AI endpoint отключён |
| Cold summary | `research/cisco-cold-scope-20261203.initial.summary.json` |
| Replay summary | `research/cisco-cold-scope-replay-20261203.replay.summary.json` |
| Replay observations | `research/cisco-cold-scope-replay-20261203.progress.jsonl` |
| Traces | `research/cisco-cold-scope-20261203.traces.jsonl` |
| Финальный Registry | release 15: 2 Families, 13 ParserDefinition, 12 Composite, 24 Atom, 0 Literal |

Cold summary фиксирует 14 researched observations, 1749 covered without model и три промежуточных `repeated_failed_tool_operation` на строках 5, 6 и 853. Все три позже были покрыты другими опубликованными parsers и отмечены `recovered=true`; итоговых uncovered нет. Открытых blocking Feedback нет.

Replay — это повторное исполнение того же corpus, а не независимый holdout. Полного внешнего golden map для всех captures нет. Поэтому ниже различаются structural correctness, self-consistency, архитектурное качество и общность на незнакомых данных.

## 2. Стоимость в сравнении с предыдущими полными Cisco runs

| Run | Research | Model calls | Tokens | Initial time | Replay |
|---|---:|---:|---:|---:|---|
| **R048 cold-scope** | 14 | 195 | **5 632 436** | 4605,518 s | 1763/1763, 27,281 s |
| R045 S0 | 9 | 119 | 5 758 747 | 1325,529 s | 1763/1763, 29,673 s |
| R044 clean-2 | 10 | 141 | 8 195 811 | 1837,199 s | 1763/1763, 60,321 s |
| R041 clean-1-final | 11 | 157 | 9 028 850 | 1974,171 s | 1763/1763, 13,454 s |
| R043 clean-2 | 12 | 180 | 16 148 661 | 2567,470 s | 1763/1763, 18,299 s |

Текущий результат на 2,2% ниже R045 S0 по tokens, но использует на 64% больше model calls и занимает примерно в 3,5 раза больше времени. Это не противоречие: длинные траектории содержат больше относительно небольших вызовов, а latency и состав prompt/response меняются между runs.

Сравнение не является контролируемым A/B: одновременно изменились Registry model, prompt, тулы, gates и lifecycle. Можно утверждать только наблюдаемый минимум tokens среди доступных сопоставимых артефактов.

## 3. Что доказано по качеству execution

### 3.1. Полный replay

- 1763/1763 `covered`;
- 0 model calls, 0 input/output tokens;
- 0 failures, 0 uncovered, 0 ambiguous;
- все 13 ParserDefinition используются;
- captures включают HEX, ICMP type/code, hostname/context и 30+ полей Firepower.

### 3.2. Post-hoc аудит всех replay observations

| Проверка | Результат |
|---|---|
| Пустой `residual` | 1763/1763 |
| Непустой объект captures | 1763/1763 |
| Отсутствие пустых/`null` capture values | 1763/1763 |
| Capture value буквально присутствует в исходной RAW | 1763/1763 |
| Один key set внутри каждого ParserDefinition | Все 13 parsers |
| PRI в диапазоне 0..191 | Ошибок нет |
| Severity в диапазоне 0..7 | Ошибок нет |
| Проверенные ports в диапазоне 0..65535 | Ошибок нет |
| `field_contract_issues` | Пусто |
| `unreachable_components` | Пусто |
| `validate_snapshot` | `ok=true`, `issues=[]`, 17 unique positive Evidence |

Это сильный structural/self-consistency результат. Он не доказывает эталонную семантику каждого названия поля и не заменяет независимый golden.

### 3.3. Точечные synthetic probes

Probes исполнялись через реальный `dispatch` активного release без изменения Registry.

| Probe | Результат | Интерпретация |
|---|---|---|
| Другие валидные IP/port/hash | `covered cisco.asa.106100` | Параметризация работает |
| PRI=191, severity=7, port=65535, IP boundaries, 8-hex-digit word | `covered cisco.asa.106100` | Валидные границы не отброшены |
| Невалидный IPv4 | `unknown` | Правильный fail-closed |
| Port 65536 | `unknown` | Правильный fail-closed |
| Несуществующий месяц `Foo` | `unknown` | Лексический фильтр работает |
| Firepower `Protocol: UDP` вместо TCP | `covered cisco.firepower.connection_event` | Небольшое обобщение подтверждено |
| `Feb 99 2023 99:99:99` | **`covered cisco.asa.106100`** | **Подтверждённый false positive** |
| Невиданное сочетание `nohost + first hit` | `unknown` | Безопасно, но требуется новая ветка |
| Невиданное сочетание `hostname + nohash` | `unknown` | Безопасно, но комбинации не обобщены |

`unknown` для новых валидных сочетаний не является неправильным разбором. Это ограничение покрытия, которое корректно запускает research. `covered` для невалидной даты — уже дефект correctness.

## 4. Почему возникли дефекты

### 4.1. Prompt: правила есть, но они не образуют исполняемый алгоритм

Prompt нельзя назвать полностью некорректным. В `registry_prompts.py:13-16` прямо сказано:

- Literal — точная лексема или перечисление без regex;
- Atom — неделимый lexical token без внутренних разделителей;
- Composite — grammar со ссылками;
- для новых форм использовать `syntax=tree`.

При этом release содержит противоположный результат. Причины:

1. **«Неделимый» не имеет операционального критерия.** Модель может счесть весь timestamp одной лексемой, хотя внутри него месяц, день, год и время. Нет обязательного вопроса: «содержит ли конструкция несколько независимо meaningful полей или разделители?».
2. **Нет canonical positive/negative примера.** В prompt нет правильного разложения timestamp на Literal месяца, Atom дня/года/времени и Composite datetime, зато есть много других требований.
3. **Один prompt одновременно управляет слишком многим:** component taxonomy, Layers, captures, RecordSchema, Evidence, ResearchReport, descriptions, lifecycle, feedback и финальным Response. Локальные правила типа Atom/Literal конкурируют за внимание с задачей получить coverage.
4. **Нет обязательного architectural self-check перед publish.** Prompt требует `validate_draft`, но не требует явно перечислить, почему каждый новый компонент является Literal/Atom/Composite и почему выбран syntax.
5. **Prompt противоречит молчаливому default инструмента.** Он говорит использовать tree, но модель может не передать `syntax`, а schema подставит `grok`.

Вывод: prompt стоит улучшать, но даже идеальный prompt не должен быть единственным носителем критических инвариантов.

#### Какие canonical examples нужны в prompt

Операциональное правило должно опираться не на количество символов или regex-примитивов, а на самостоятельные смысловые части:

- **Literal** — одно значение из закрытого набора точных строк, включая многословные фразы и знаки препинания;
- **Atom** — одно динамическое значение, которое не требуется разбивать на самостоятельные captures;
- **Composite** — структура или последовательность из нескольких самостоятельных смысловых частей; достаточно даже одной динамической части рядом со статической структурой.

Канонический timestamp `Feb 12 2023 13:00:30`:

| Компонент | Тип | Причина |
|---|---|---|
| `MONTH = Jan \| Feb \| ... \| Dec` | Literal | Закрытое перечисление точных значений |
| `DAY` | Atom | Одно динамическое число |
| `YEAR` | Atom | Одно динамическое число |
| `TIME` | Atom, если час/минута/секунда не нужны отдельно | Одно значение времени |
| `BSD_DATETIME` | Composite | Состоит из месяца, дня, года и времени |

Если час, минута и секунда нужны как самостоятельные поля, `TIME` также становится Composite.

Обязательные контрпримеры:

- `first hit`, `%ASA-`, `Deny | Permit` — Literal, хотя значение может содержать пробелы или знаки;
- `300-second interval` — Composite: динамическое число и статический суффикс;
- `user=alice` — Composite: статический ключ/разделитель и динамическое значение;
- IPv4 и UUID — Atom: внутренние фрагменты динамические, но обычно представляют одно значение и не нужны как самостоятельные captures.

Поэтому текущую формулировку «Atom без внутренних разделителей» следует заменить на «Atom не содержит самостоятельных смысловых частей и не создаёт несколько независимых captures; разделители внутри одного значения допустимы». Composite может включать Literals, Atoms и другие Composites.

### 4.2. Тулы: принимают неоднозначность и не возвращают достаточную диагностику

| Тул | Подтверждённая проблема | Следствие |
|---|---|---|
| `inspect` | Назван «компактным», но включает полные parsers, RecordSchema, Layers и patterns. К line 1760 его результат достиг 89 347 chars | Растущий prompt, повторное чтение Registry, стоимость и потеря релевантного контекста |
| `inspect` | Atom возвращаются только именами; patterns/examples Atom отсутствуют | Модель не может безопасно оценить reuse без дополнительных execute или угадывания |
| `inspect` | Сокращает diagnosis до failed_stage/error/captures/residual, хотя executor имеет более подробный layer trace | Неявный и непоследовательный контракт диагностики |
| `execute` | Аргумент называется `grok_name`, хотя исполняет Literal/Atom/Composite | Стирается различие типов на уровне API |
| `execute` | Для всех сохранённых Composite используется legacy grok; результат при mismatch — общий `no_match` с целым residual | Модель вручную перебирает atoms вместо получения failing path |
| `save_draft` | Принимает любые классы компонентов, но не возвращает architectural warnings | Неправильный выбор типа выглядит как успешная операция |
| `save_draft` | Неявный `Composite.syntax=grok` принимается без предупреждения | Правило «новые формы — tree» молча нарушается |
| `validate_draft` | Возвращает `ok=true` при отсутствии реализованных issues, без перечня непроверенных свойств | Модель и оператор могут принять это за полное доказательство качества |
| anti-loop | Повтор одинакового failed name+args останавливает observation | Это правильная защита, но она компенсирует недостаточную mismatch-диагностику, а не является её заменой |

Особенно показательны строки 5, 6 и 853: модель повторяет неизменённый failed `execute`, потому что tool result не превращается в понятный следующий шаг. Остановка anti-loop корректна; отключать её не нужно.

### 4.3. Deterministic checks: часть инвариантов отсутствует, часть имеет узкий scope

1. **Нет component-kind и atomicity gate.** `registry_schemas.py` проверяет наличие pattern/examples, а `validate_snapshot` — описания и исполнение examples. Ни один не отклоняет многосущностный Atom и не требует Literal для перечисления.
2. **Нет tree-policy gate.** Наличие `syntax=grok` у нового Composite считается валидным. Default не отличает намеренный выбор от пропущенного поля.
3. **Timestamp не валидируется как время.** В `registry_runtime.py:388-413` типы `string` и `timestamp` обрабатываются одинаково: достаточно быть строкой. Поэтому формальный type check не отклоняет невозможную дату.
4. **Catch-all gate не охватывает Layers.** В `validate_snapshot` (`registry_runtime.py:711-717`) проверка `catch_all_composite` выполняется только для `parser.stages`. Текущие parsers используют `layers`, поэтому этот защитный scope их не покрывает.
5. **Near-miss Evidence минимально.** Автоматическое дополнение выбирает первый неподходящий sibling RAW, а validator требует лишь факт пересечения с sibling Evidence. Это не матрица близких вариантов host/no-host, hash/no-hash, TCP/ICMP, hostname/IP.
6. **Evidence доказывает самосогласованность.** Positive expected сверяется с captures того же parser; negative examples проверяются на неуспех. Это необходимо, но не гарантирует правильную семантику, достаточное покрытие границ или отсутствие неучтённых false positives.
7. **Global dispatch проверяется на сохранённых positive Evidence.** Отсутствие ambiguity для всех возможных комбинаций из этого не следует.

Таким образом, проблема не в том, что все проверки «неправильные». Большинство корректно проверяет узкие свойства. Ошибка возникает, когда их общий `ok=true` интерпретируется шире фактического scope.

## 5. Семантика, сбой конфигурации и восстановление embedding search

### 5.1. Где семантика используется

Семантика участвует в двух местах:

1. Модель создаёт ResearchReport с `essence`, `structure`, описаниями полей, `format_features`, `pitfalls` и `uncertainties`. Это влияет на ParserDefinition и RecordSchema, но не является независимым доказательством смысла.
2. `inspect` при `unknown` вызывает `registry_semantic.search`, который ранжирует candidates. Score не назначает parser: окончательный dispatch по-прежнему выполняют fullmatch, Layers, CaptureCondition и field contracts. Это правильный fail-closed контур.

Внешнего web/SearXNG-контекста в текущем `REGISTRY_TOOLS` нет. ResearchReport сохраняется в `parser_research`, но напрямую не индексируется semantic search.

### 5.2. Первоначальный fallback и ошибочная атрибуция provider

Cold действительно не использовал embeddings:

- все 15 publish-операций содержат `semantic_index.mode=lexical_fallback`, `error=APITimeoutError`, `indexed=0`;
- все 17 inspect/search-вызовов содержат `lexical_fallback:APITimeoutError`;
- итоговый `semantic_embeddings=0`;
- publish при этом считался успешным.

Первые diagnostic probes воспроизвели timeout/503, а для основного ключа — HTTP 400. На их основании была сделана **ошибочная** атрибуция неисправности provider. Позднее выяснилось, что `load_dotenv()` без `override=True` оставлял старые shell-переменные, которые перекрывали фактические значения из `.env`. Следовательно, те probes проверяли не ту конфигурацию и не могли служить доказательством отказа provider.

Принудительная загрузка именно файла `.env` с `override=True` дала успешные результаты без RAW и секретов в выводе:

| Модель | Результат | Latency |
|---|---|---|
| `embedding` | Успешный vector, **2560 dimensions** | 0,364 s |
| `embed-ru-fast` | Успешный vector, **1024 dimensions** | 5,304 s |

Конфигурация `EMBED_API_BASE_URL=https://gpt-api.jet.su/api/v1` и `EMBED_API_MODEL=embedding` соответствует [GPT-Lab API guide](https://gpt.jet.su/agents.md). Provider исправен; первопричиной был приоритет stale shell-окружения над `.env`.

Для закрепления исправления `registry_semantic` теперь предпочитает `EMBED_*` именно из `.env`, не меняя при этом `PARSER_DATABASE_URL` и `PARSER_SEMANTIC_MODE`. Добавлен regression test на конфликт file/stale-shell settings.

### 5.3. Восстановление индекса и search

Release 15 переиндексирован с фактической конфигурацией `.env`:

- `index_report={'mode': 'semantic', 'model': 'embedding', 'indexed': 49}`;
- 49 stored vectors, все **2560 dimensions**, модель `embedding`;
- состав: 13 ParserDefinition, 24 Atom, 12 Composite;
- повторный `search` работает в `mode=semantic`, не lexical fallback.

Примеры фактического ranking:

| Query | Первый candidate | Score |
|---|---|---:|
| `Cisco ASA 106023 deny ICMP without ports` | `cisco.asa.106023_host_icmp_nohash` | 0,811158 |
| `Firepower connection event URL reputation` | `cisco.firepower.connection_event` | 0,744432 |
| `access-list first hit` | `cisco.asa.106100` | 0,700542 |

Это доказывает работоспособность provider, indexing и query path для текущих типов документов. Silent fallback с обязательным `indexed=0` всё равно остаётся отдельным contract defect: при следующем сбое деградация должна быть явной, а preflight должен выполняться до длительного run.

### 5.4. Текущий индекс не покрывает все сущности

`registry_semantic.documents()` создаёт документы только для ParserDefinition, Literal, Atom и Composite.

| Сущность | Текущее состояние |
|---|---|
| ParserDefinition | Отдельный документ |
| Literal / Atom / Composite | Отдельные документы |
| Family | Только текст внутри parser-документа |
| Layer / Stage | Только текст внутри parser-документа |
| FieldSpec / RecordSchema | Только текст внутри parser-документа |
| ResearchReport | Не индексируется |
| EvidenceCase | Не индексируется отдельно |
| ParseResult / DispatchResult | Не индексируются как runtime-результаты |

Для контракта «все сущности доступны semantic search» нужны отдельные embedding-документы для Family, ParserDefinition, Layer, FieldSpec, Literal, Atom, Composite, ResearchReport и Evidence, со стабильными `kind + id` и связями `family`, `parser_id`, `release`, `dependencies`, `research_id`. Индексация должна происходить при publish/save research, а результат поиска должен содержать ссылки для последующих inspect/execute.

Таким образом, конфигурационная причина fallback устранена, а **неполный semantic-index/fallback контракт** остаётся открытым.

## 6. Две причинные цепочки

### 6.1. Неатомарный timestamp

1. Prompt декларирует атомарность, но не даёт алгоритма декомпозиции.
2. Модель создаёт `BSD_DATETIME` как Atom с месяцем, днём, годом и временем.
3. `save_draft` принимает компонент.
4. Positive/negative examples исполняются успешно.
5. Validator не проверяет атомарность и возвращает `ok=true`.
6. `timestamp` при execution проверяется только как строка.
7. Невалидная календарная дата получает `covered`.

Это системный дефект всего контура, а не только ошибка модели.

### 6.2. Потерянная tree-диагностика и стоимость

1. Prompt просит tree для новых форм.
2. Модель передаёт Composite без syntax или выбирает grok.
3. Schema молча подставляет/принимает `grok`.
4. Publish не выдаёт architectural warning.
5. При mismatch tool возвращает общий `no_match`, а не failing path.
6. Модель вручную исполняет atoms, сохраняет промежуточные drafts и повторно читает растущий Registry.
7. Увеличиваются calls, tool payload, latency и вероятность anti-loop.

Поэтому хороший token total не означает, что новая диагностика сработала: в этом run она фактически не использовалась сохранёнными Composite.

## 7. Итоговая оценка качества

| Ось | Оценка | Обоснование |
|---|---|---|
| Execution на известном corpus | **Высокое** | 1763/1763 cold и replay, ноль residual/ambiguity/failures |
| Structural captures | **Высокое** | Непустые стабильные captures, значения из RAW, contracts без issues |
| Эталонная семантика | **Не доказана полностью** | Нет независимого golden; найден timestamp false positive |
| Соблюдение component architecture | **Низкое/среднее** | 0 Literal, неатомарные Atoms, все Composite=grok |
| Диагностика mismatch | **Слабая в фактическом Registry** | Tree не используется, legacy no_match |
| Обобщение значений | **Хорошее в точечных probes** | IP/port/hash/UDP/boundaries работают |
| Обобщение grammar-комбинаций | **Ограниченное, но fail-closed** | Новые сочетания уходят в unknown |
| Token cost | **Сильный наблюдаемый результат** | 5,63 млн — минимум среди найденных сопоставимых полных runs |
| Latency/call efficiency | **Слабое** | 195 calls и 76,8 минуты; хуже R045 S0 |
| Production readiness | **Не доказано** | Нужны architectural gates, holdout и семантические проверки |

## 8. Приоритеты следующих изменений

Без изменения базовой модели парсинга и без нового многокомпонентного orchestrator:

### P0 — замкнуть контракт

1. Зафиксировать однозначный приоритет `.env` для `EMBED_*` и сделать preflight до cold run; успешный `/models` и chat не считаются доказательством embedding availability.
2. Расширить semantic index на все сущности и их связи; запретить молчаливый успешный publish/search с обязательным `indexed=0`.
3. Сделать component-kind/atomicity проверяемыми на save/publish, а не только текстом prompt.
4. Устранить молчаливое противоречие default syntax и prompt; намеренный syntax должен быть явным.
5. Вернуть из tools точную диагностику failing layer/path и правила следующего допустимого действия.
6. Различать executability validation, architectural validation и semantic validation в результате `validate_draft`.
7. Добавить настоящую timestamp validation и расширить catch-all checks на Layers.

### P1 — упростить работу модели

1. Дать короткий operational recipe выбора Literal/Atom/Composite и один canonical timestamp example.
2. Сделать targeted component inspection вместо полного Registry в каждом ответе; patterns/examples должны быть доступны без повторного полного inspect.
3. Показывать architectural warnings до publish, а не обнаруживать их post-hoc.
4. Сохранить anti-loop и stale-draft/base-release guards.

### P1 — проверять общность

1. Добавить adversarial Evidence для границ и невалидных значений, включая календарные даты.
2. Покрыть матрицу близких сочетаний: host/no-host, hostname/IP, hash/no-hash, first-hit/interval, TCP/ICMP/no-ports.
3. Отделить независимый holdout от training corpus и сохранить golden captures для него.
4. Сравнивать calls/tokens/latency и число сущностей на одном конфиге; не объявлять улучшение только по coverage или tokens.

## 9. Критерий следующего acceptance

Новый cold можно считать улучшением только если одновременно:

- embedding preflight успешен, все требуемые виды сущностей реально проиндексированы с ненулевым числом vectors, а semantic search не использует lexical fallback;
- сохраняются 1763/1763 cold и replay без модели;
- нет неатомарных Atoms и перечислений, ошибочно сохранённых как Atom;
- новые Composite действительно используют tree, а mismatch возвращает failing path;
- `Feb 99 2023 99:99:99` и аналогичные значения отклоняются;
- валидные границы и существующие Evidence не ломаются;
- опубликованы calls/tokens/duration и сравнение с R045 S0 и R048;
- отдельный holdout не использовался для построения Registry.

До такого прогона текущий статус: **сильный execution baseline с доказанной массовой экономией на replay и восстановленным embedding search для ParserDefinition/Literal/Atom/Composite, но незамкнутый architectural/semantic quality contract и неполный индекс сущностей**.
