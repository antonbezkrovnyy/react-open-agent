# `agent/` — LLM-цикл Registry-парсера

Внешний контур (луковичная архитектура): слой имеет право импортировать всё
ниже (`services`, `engine`, `storage`, `domain`). Его ответственность — **решение
LLM**: собрать agent из модели, инструментов и middleware, провести цикл
«исследование → draft → validate → publish → заполнение case-формы → submit» и
не выпустить наружу response вне схемы (итоговый ответ собирает submit, не модель).

Смежные правила пакета — в `../../AGENTS.md`; правила правки слоя — там же
(своего `AGENTS.md` у этого слоя нет).

## Как это работает

Точка входа — `cli.main()` / `cli.make_agent()`:

```
create_agent(                     # langchain.agents
  model        = make_model(),    # ChatDeepSeek, temperature=0, streaming
  tools        = REGISTRY_TOOLS,  # инструменты реестра кирпичиков
  middleware   = [handle_tool_errors, trajectory_checkpoint, compaction_middleware(...)],
  system_prompt= prompts.system_prompt(),  # инструкция + JSON-схема ParserResponse; golden-тест
)
```

Один прогон RAW-строки:

```
run_observation(observation.py)
  ├─ заводит case-форму (services/cases.py) и собирает prompts.observation_prompt(raw, case_id)
  │  (+ diagnosis/guidance, если даны)
  ├─ открывает TrajectoryRecorder (JSONL-трасса, tmp/bricks.traces.jsonl)
  ├─ run_step(loop.py)  ← сам цикл
  └─ save_research(response) в БД; метрики трассы → trace_metrics
```

`run_step` (`loop.py`) стримит `agent.stream(...)` и на каждом шаге:

1. проверяет лимиты (`limits.py`) и бюджет токенов/вызовов (`metrics.py`);
2. считает tool-вызовы, детектит **повторно провалившиеся мутации** с теми же
   аргументами (`MUTATING_TOOLS`: `save_draft`, `publish_draft`, `set_case`,
   `submit`) — при втором прогоне вставляет модели corrective-HumanMessage, при
   третьем кидает `RuntimeError("repeated_failed_tool_operation")`; провалы
   read-only инструментов убивать прогон не вправе — только коррекция;
3. **основной путь завершения:** ToolMessage от `submit` с `submitted: true` —
   итоговый `ParserResponse` пришёл из case-формы и уже прошёл runner-гейт
   внутри инструмента; цикл обрывает стрим и возвращает его;
4. **fallback-путь** (смоделированный диктуемый JSON вместо submit — защита
   границы): срезает markdown-обёртку (`unwrap_json_fence`), валидирует
   `ParserResponse` и прогоняет **runner-проверки** (`validation.check_response`:
   log_description, обязательный report при `extend/new_branch`, blocking-feedback
   при `unknown`, существование parser, совпадение record_schema, исполнение RAW,
   однозначность dispatch); при провале — пишет проблему в `services.feedback`
   (runner_problem), докидывает модели recoverable-сообщение и повторяет цикл;
5. при успехе — закрывает runner-feedback, пишет `response_accepted` в трассу и
   возвращает `ParserResponse`.

## Файлы

| Файл | Назначение |
|---|---|
| `cli.py` | `make_agent()` — сборка агента; `main()` — CLI: один RAW-аргумент или интерактивный диалог (`/exit` — выход) |
| `model.py` | `make_model()` — env-обвязка (`PARSER_AI_*` через `Settings`, timeout > 0); само конструирование ChatDeepSeek (`max_retries=5`, streaming) — `agent_core.llm.make_chat_model` |
| `tools.py` | `REGISTRY_TOOLS` — доменные инструменты (см. ниже); каждый результат пропускается через `ToolResult`; мутируемость — поле `RegistryTool.mutates` (читает guard цикла) |
| `loop.py` | `run_step` — цикл со стримингом, лимитами, recovery-петлями; `unwrap_json_fence`; формат ошибок `error_response` |
| `observation.py` | `run_observation` — обёртка одного наблюдения: case-форма, промпт, трасса, feedback при провале, сохранение research |
| `validation.py` | `check_response` — детерминированные runner-проверки `ParserResponse` против active release (вызываются submit-ом и fallback-путём цикла); `schema_drift` — расхождение output contract в `details` отказа |
| `middleware.py` | `handle_tool_errors` — ловит исключения инструментов, превращает в ToolMessage со `status="error"` и recoverable-JSON |
| `checkpoint.py` | `trajectory_checkpoint` — каждые N tool-вызовов вставляет prompt «Контрольная точка» (MEMORY-блок + attempt ledger) и пишет чекпойнт в трассу через stream_writer |
| `limits.py` | лимиты цикла + `check_agent_limits` + `compaction_settings` (см. таблицу env) |
| compaction (из `agent_core.compaction`) | сворачивает tool-результаты старше `PARSER_AGENT_COMPACT_KEEP_ROUNDS` раундов в дайджест на уровне model-запроса (`request.override`); история/checkpoint-ledger/трасса остаются полными, факт свёртки едет в трассу (`compaction`-событие) через custom-канал stream |
| `metrics.py` | ре-экспорт `agent_core.metrics` — бюджет model-вызовов и токенов из `usage_metadata` (`token_usage_status`: unavailable/partial/available) |
| `prompts/` | `registry_system.md` (системный), `registry_research.md` (исследовательский, `{log}`-плейсхолдер); **сборка в одну точку**: `system_prompt()`, `observation_prompt(raw, case_id)`; `PROMPT_VERSION`; механизмы (`escape_log_markers`, `prompt_hash`) — общее ядро `agent_core.prompting`, реэкспортируются отсюда; собранные тексты пинит `test_prompt_golden.py` |

Трасса прогона (`TrajectoryRecorder`, `agent_core.trajectory` из общего ядра
`src/agent_core`) — append-only JSONL: события, сообщения, tool-вызовы,
дедупликация по sha256(name+args), `summary()`.

## Инструменты (`REGISTRY_TOOLS`)

- **`inspect(raw, component_name?)`** — dispatch по active release; при unknown
  добавляет `diagnosis` (failed_layer, trace, failing_path, recovery), при
  не-covered — semantic candidates; с `component_name` — полный component.
- **`web_search(query, limit)`** — SearXNG по обезличенным идентификаторам
  формата (никогда не RAW — это требование промпта).
- **`execute(raw, parser_id?, draft_id?, component_name?)`** — исполнение
  component/parser/observation из release или draft.
- **`save_draft(...)`** — меняет только переданные кирпичики, пересобирает
  зависимости в новый draft (immutable после publish).
- **`validate_draft(draft_id, scope=components|release)`** — проверка компонентов
  или всего release.
- **`publish_draft(draft_id)`** — один новый release всего Registry.
- **`feedback(action=report|list|resolve, ...)`** — контракт ограничений:
  report с blocking, список открытых, закрытие с resolution.
- **`explain(code)`** — смысл и минимальное recovery кода ошибки из каталога
  (`domain/models/errors.py`); незнакомый код → `unknown_error_code`.
- **`set_case(case_id, log_description?, reason?, report?, report_record_schema?)`** —
  заполняет слоты формы наблюдения (mutating); `report_record_schema` — секционная
  правка output contract (retry после `research_schema_mismatch` без переотправки
  всего отчёта; `details` ошибки называют расходящиеся поля).
- **`case_status(case_id)`** — что заполнено, чего не хватает, следующее действие.
- **`submit(case_id)`** (mutating) — собирает `ParserResponse` из формы:
  `decision`/`parser_id` выводит система (dispatch active release + diff с
  base_release), прогоняет runner-проверки и закрывает форму.

Протокол наблюдения: `run_observation` заводит case (`services/cases.py`,
таблица `parser_cases`) и сообщает `case_id` в задании; модель заполняет форму
инструментами и завершает `submit` — итоговый ответ собирает система, а не
диктует LLM (`DESIGN_case-form.md`). Цикл завершает прогон на `submitted`.

## Лимиты и budget

| Env | Default | Что делает |
|---|---|---|
| `PARSER_AGENT_MAX_MODEL_CALLS` | 40 | `RuntimeError("agent_model_call_limit")` |
| `PARSER_AGENT_MAX_TOOL_CALLS` | 80 | `RuntimeError("agent_tool_call_limit")` |
| `PARSER_AGENT_DEADLINE_SECONDS` | 600 | `RuntimeError("agent_deadline_exceeded")` |
| `PARSER_TRACE_PATH` | `tmp/bricks.traces.jsonl` | куда пишет трассу TrajectoryRecorder |
| `PARSER_AGENT_COMPACT_KEEP_ROUNDS` | 6 | свёртка tool-результатов старше N раундов в model-запросе (0 — сворачивать все; выключить — число больше раундов прогона) |
| `PARSER_AGENT_COMPACT_PREVIEW` | 160 | символов дайджеста в свёрнутом tool-результате |

Коды ошибок (`agent_model_call_limit`, `repeated_failed_tool_operation`,
`invalid_response`, `missing_log_description`, `parser_execution_failed`
и т.п.) — **публичный контракт** (сериализуются в feedback и доходят до LLM):
при правке сверяй consumers и golden-тесты, см. `just error-codes` в
корневом `AGENTS.md`.

## Консюмеры слоя

- `entrypoints/cli.py` — `agent.cli.main`;
- `entrypoints/corpus.py`, `entrypoints/dream.py` — переиспользуют
  `make_agent` / `run_observation` / `make_model_metrics`;
- тесты: `test_agent_loop.py`, `test_agent_limits.py`, `test_agent_registry.py`,
  `test_agent_boundary.py` (контракт границы LLM без модели), `test_case_form.py`
  (протокол формы), `test_prompt_golden.py` (собранные промпты),
  `test_checkpoint.py`, `test_error_codes.py`,
  characterization-тесты (мокают `agent.tools`). Тесты трассы — в `src/agent_core`.

## Запуск

```powershell
# диалог или одно наблюдение (требуются .env: PARSER_AI_API_KEY и т.д., поднятая БД)
uv run parser-agent "Jan 10 06:17:42 host app[1]: msg"   # console script = agent.cli:main
```

Проверка изменений слоя: `just check` (быстро, без БД) и полный `just test`
после любой правки — слой активно покрыт characterization-тестами.
