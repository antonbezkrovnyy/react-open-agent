# AUDIT.md — исторический аудит слоя `agent/`

> **Архив, а не актуальный backlog.** Аудит выполнен 2026-12-12. Основной маршрут
> case-form, каталог ошибок, guards, типизированные tool-метаданные, recovery и
> boundary/golden-тесты внедрены последующими коммитами. Не открывать работу по
> идентификаторам P*/T* без нового воспроизведения на текущем коде. Актуальные
> контракты и закрытые долги — корневой `AGENTS.md` пакета.

Дата аудита: 2026-12-12. Прочитан слой целиком плюс контракты, с которыми он
связан: `ToolResult`, `Issue`/`ValidationReport`, `ExecutionResult`/`DispatchResult`,
`publication`, `drafts`, `websearch`, `semantic`, `feedback`, `KNOWN_ERROR_CODES`
(`scripts/check_error_codes.py`). Оценка против правил `AGENTS.md` пакета.
Это только аудит — правок не внесено.

Обозначения: 🔴 критично / 🟡 средне / 🔵 незначительно.

## 1. Промпты

### 🟡 P1. Domain-описание поля `research_report` противоречит промпту и раннер-валидации — и уходит в LLM

- `domain/models/research.py:81`: описание поля — *«Отчёт исследования (для
  decision='unknown')»*. Это описание попадает в `ParserResponse.model_json_schema()`,
  которая оканчивается в системном промпте (`agent/cli.py:21`).
- Промпт говорит обратное: «Для extend/new_branch research_report обязателен; для
  reuse можно опустить» (`registry_research.md:67`), и `agent/validation.py:22`
  требует его именно при `extend/new_branch`.
- Модель получает два противоречащих контракта в одном контексте. Правка доменная:
  описание поля должно совпадать с раннером.

### 🟡 P2. Граница `<log>` защищена только словами

`agent/observation.py:32` подставляет RAW через `.replace("{log}", raw)` без
экранирования: RAW, содержащая `</log>` или собственный `<log>`/«инструкции», ломает
границу блока; единственная защита — строка «untrusted data»
(`registry_research.md:2`). Дешёвое усиление: экранировать/удалять маркеры в raw
или использовать уникальные рандом-делители.

### 🟡 P3. `stale_draft` — единственный разрыв цикла, не описанный нигде для модели

`publish_draft` при гонке возвращает `stale_draft` (`publication.py:43,68`), после
чего draft помечен `stale` и путь только один: `save_draft` **без** `draft_id` от
нового active release. Ни `registry_research.md`, ни описание тула, ни
recovery-сообщение этого не говорят — модель с высокой вероятностью будет повторять
publish (а `publish_draft` ∈ `MUTATING_TOOLS` → через два повтора наблюдение убито
`repeated_failed_tool_operation`). Это же единственная ветка, где guard цикла
работает против модели, а не для неё.

### 🔵 P4. Чекпойнт-промпт противоречит основному маршруту

`checkpoint.py:77`: «search → execute → diagnose → minimal revision → **validate →
save** → execute» — порядок перевёрнут относительно канонического (save → validate
→ publish → execute, `registry_research.md:51-58`) и потерял publish. Модель
получает две разные «процедуры».

### 🔵 P5. Хэш промпта пишется только для research-промпта

`observation.py:50` пишет `prompt_version`/`prompt_sha256` исследования, а системный
промпт (3 строки + целиком JSON Schema, меняющаяся с каждой правкой домена) в
траекторию не попадает — трасса не воспроизводима по промпту. `PROMPT_VERSION`
тоже не относится к системному.

### 🔵 P6. Системный промпт склеен без разделителя

`cli.py:21`: `REGISTRY_SYSTEM_PROMPT + json.dumps(schema)` — текст «Верни только
JSON по схеме:» и `{...}` склеиваются вплотную. Работает, но без `\n` — хрупко;
и «JSON по схеме» без пометки «вот схема».

### Что в промптах хорошо (зафиксировать как эталон)

- Каждый тул в `registry_research.md` назван своим реальным именем и с правильными
  параметрами (`inspect(raw, component_name=...)`, `execute(raw, parser_id=...)`,
  `feedback(action=report, blocking=true, evidence=[RAW])`) — расхождений
  промпт↔тулы не нашёл.
- Запреты промпта про web search («не отправляй RAW/IP/значения», стр. 9-10)
  **подкреплены гардами** в `websearch.py:22-29`, а не надеждой на модель — ровно
  как требует `services/AGENTS.md` («гарды закрывают путь, а не фильтруют надеясь»).
- Финальный контракт промпта (decision/parser_id/log_description/reason/
  research_report, unknown⇒blocking feedback) согласован с валидаторами модели и
  `validation.py`.
- `unwrap_json_fence` — честная защита от markdown, несмотря на запрет, а не
  доверие.

## 2. Тулы

### Кросс-резание

#### 🔴 T1. `ToolResult` — фиктивная граница

`domain/models/tool_results.py` — `extra="allow"` + дефолтный `schema_version`,
который никто ни разу не прочитал. Обёртка `typed_result` (`tools.py:212-218`)
валидирует фактически всё, что является dict, то есть **не валидирует ничего**. Это
прямо против `domain/AGENTS.md`: «Граница с LLM — только доменные модели… применять
всю мощь pydantic». Следствие — главный реальный дефект ниже (T2). Если не делать
закрытые модели на каждый ответ, честнее признать `ToolResult` маркером и убрать
иллюзию контроля.

#### 🔴 T2. Формы ответов рассинхронизированы — нет единого контракта `ok`

`services/AGENTS.md`: «публичные операции возвращают словарь с `ok`». По тулам:

| Тул | `ok`? | `status`? | `error` при успехе? | echo id? |
|---|---|---|---|---|
| `inspect` | **нет вообще** | есть (covered/…) | есть (`None`) | release |
| `web_search` | есть | нет | нет при успехе | query |
| `execute` | есть | **3 разные формы**: `parsed/rejected` (observation), ExecutionResult (`status: parsed/rejected`), component-результат (без status) | есть | — |
| `save_draft` | есть | `draft`/… | нет | draft_id |
| `validate_draft` | есть (в ValidationReport) | нет | нет | **нет draft_id** |
| `publish_draft` | есть | `published/unchanged` | нет | draft_id |
| `feedback` | есть | нет | нет | id |

Самый показательный — `inspect`: единственный тул без `ok`, при этом именно он
вызывается чаще всех. Раннер-детектор в `loop.py:96-100` (`ok is False or error is
not None`) это переживает только потому, что inspect кладёт `error: null` при
успехе — случайность, а не контракт.

#### 🟡 T3. Диагностический провал == падение инструмента; `repeated_failed_tool_operation` убивает read-only тулы

`_handle_tool_result` считает провалом всё с `ok:false`, включая штатную
диагностику (`execute` не разобрал RAW, `inspect` вернул unknown). Для read-only
вызовов корректная реакция — corrective-сообщение (есть), но **третий идентичный
провал `inspect`/`execute` поднимает `RuntimeError` и рвёт всё наблюдение**
(`loop.py:80`). Диагностический повтор — данные, не отказ агента; guard имеет смысл
только для `MUTATING_TOOLS`, для них там уже есть mutation_generation — логично
ограничить и сам guard ими же.

#### 🟡 T4. Параллельные tool-calls ломают учёт

`loop.py:171` берёт `update["messages"][-1]` из узла `tools` — при параллельных
вызовах учитывается последний ToolMessage: `pending_tool_operations` утекают,
детект провалов молчит для всех, кроме последнего. Either ограничить
параллельность, либо обрабатывать все ToolMessage из апдейта.

#### 🟡 T5. `invalid_response` — перегруженный код

`middleware.py:13` использует `validation_error_response` (код `invalid_response`,
текст «Исправь только ParserResponse по схеме») для **кривых аргументов
инструмента**, а `loop.py` — для невалидного финального ответа. Разные домены, один
код, и recovery-текст про ParserResponse при сломанном аргументе `save_draft` —
модель «лечат» не там. Нужен отдельный код (`invalid_tool_arguments`).

#### 🟡 T6. `tool_execution_failed` несёт прозу исключения в LLM и feedback

`middleware.py:17`: `f"{type(error).__name__}: {error}"` — против принципа «код, не
проза» (storage/engine AGENTS). Сообщения `ValueError` из build-путей кодовые, но
любые третьесторонние исключения (httpx, sqlalchemy) дадут текст произвольной формы
в ToolMessage и через runner-путь в БД.

#### 🔵 T7. `save_draft` прячет код движка в `message`

`tools.py:154-155`: `{"ok": False, "error": "invalid_draft", "message":
str(error)}` — настоящие коды (`dependency_cycle:*`, `unknown_dependency:*`,
`component_names_must_be_unique`) тонут в message; контракт «код в `error`» нарушен
слоем agent. Разбирать ValueError по коду или матчить `error`-полем.

#### 🔵 T8. Каталог кодов: половина контракта LLM-границы не пинится

В `KNOWN_ERROR_CODES` есть только `category_and_summary_required` и
`feedback_id_and_resolution_required`. Отсутствуют **19+ кодов, доходящих до
модели**: `draft_not_found`, `published_draft_is_immutable`, `invalid_draft`,
`parser_not_found`, `component_not_found`, `empty_query`, `unsafe_query`,
`invalid_limit`, `searxng_unavailable`, `stale_draft`, `registry_validation_failed`,
`semantic_index_failed`, `tool_execution_failed`, `invalid_response`,
`repeated_failed_tool_operation`, `agent_model_call_limit`, `agent_tool_call_limit`,
`agent_deadline_exceeded`, плюс коды `validation.py` (`missing_log_description`,
`missing_research_report`, `missing_unknown_feedback`, `research_schema_mismatch`,
`parser_execution_failed`, `ambiguous_parser_selection`). Формально domain/AGENTS:
«Встретил неописанную ошибку — заведи её в доменный каталог».

#### 🔵 T9. Обёртка `typed_result` — лишний путь утечки

`tools.py:215-216`: если инструмент вернёт форму мимо `ToolResult` (например list),
`ValidationError` вылетит из функции, middleware оформит её как `invalid_response`
с текстом «Исправь только ParserResponse» — внутренняя поломка обёртки будет
представлена модели как её собственная ошибка схемы. Плюс `setattr(func)` не
переживает async-инструменты.

#### 🔵 T10. Аргументы примитивных тулов без описаний, `category` feedback — открытая строка

Domain-модели в `save_draft` получают описания из домена ✓, а
`raw/query/limit/component_name/summary/evidence/proposed_contract` — голые type
hints без Field-описаний; `category` не закрыт набором — против практики «закрытые
наборы» и лишает модель шанса выбрать согласованную категорию для дедупа feedback.

### По тулам: названия и связи

| Тул | Название и замечания |
|---|---|
| `inspect` | 🟡 слишком общее имя (LLM-термин «inspect»↔pdb); форма без `ok` (T2); **асимметрия**: `composite_patterns` отдаёт, паттерны атомов — только имена (`tools.py:69`) → лишние round-trips `inspect(component_name)` |
| `web_search` | ✓ имя/описание/гарды согласованы — лучший тул слоя; `limit` 1..10 documented только в ответе `invalid_limit` |
| `execute` | 🟡 имя перегружено; три формы ответа (T2); **приоритет аргументов не документирован**: при `component_name`+`parser_id` компонент побеждает, `draft_id`+`component_name` валидны, но в docstring ни слова |
| `save_draft` | ✓ имя; 🟡 идемпотентность (draft_id = content-hash) и семантика «продолжай последний draft_id» не в описании — только в промпте; T7 |
| `validate_draft` | ✓; нет echo `draft_id` в ответе; scope-Literal ✓ |
| `publish_draft` | ✓ имя; ответ — mix из validation-репорта + `semantic_index` + version (всё в одном dict через `**`), модель тонет в шуме при успехе; T3/T8 |
| `feedback` | 🔵 существительное среди глаголов, коллизия имени со слоем `services/feedback`; 🔵 `report` жёстко пишет `agent="parser"`, но `list` без category/agent-фильтра модель не может посмотреть «ящик parser» целенаправленно — inbox=True хардкод |

### Связь тулов между собой (workflow-граф)

- `save_draft → validate_draft → publish_draft → execute` — чистый, идемпотентный
  (hash-id draft'а), промпт его описывает ✓. Дыра — только rebase после
  `stale_draft` (P3).
- `inspect(diagnosis.failing_path) → execute(component_name) → save_draft` —
  согласовано, recovery-строка внутри inspect ✓.
- `feedback` замкнут корректно: runner создаёт blocking (`runner_problem`), дедуп по
  подписи в storage, раннер же закрывает (`resolve_recovered`) ✓.
  🟡 НО: `validation.py:29` проверяет unknown-контракт через
  `list_feedback("open")` **без фильтра по agent** — blocking-жалоба normalization
  с той же RAW засчитается parser'у как выполненное требование.
- 🟡 Круг «inspect → feedback(list) → повтор» (требование системного промпта
  «Перед дублем сделай feedback(action=list)») не имеет машинной поддержки: список
  возвращает весь inbox без релевантности к текущей RAW/category.

## 3. Приоритет исправлений

1. **P1** (описание `research_report` в домене) — одна строка, снижает шанс
   неверного ответа.
2. **T8** — занести коды LLM-границы в `KNOWN_ERROR_CODES` + bare-литералы в
   тестах; это контракт по AGENTS.
3. **P3+T3** — recovery-подсказка для `stale_draft` + ограничить kill-guard
   мутирующими тулами.
4. **T2+T1** — единая форма `{ok, error, ...echo}` для всех тулов (закрытые модели
   ответов или хотя бы общий хелпер), `ok` в `inspect`.
5. **T4** — все ToolMessage из апдейта (или запрет параллельных вызовов).
6. **T5/T6/T7** — отдельные коды `invalid_tool_arguments`, коды вместо прозы, код
   движка из `invalid_draft` в `error`.
7. **P2, P4, P5, P6, T9, T10** — по возможности в том же коммите, что и соседи.
