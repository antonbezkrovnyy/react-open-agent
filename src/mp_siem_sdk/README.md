# mp-siem-sdk

Независимый adapter официальных MP SIEM `rcc` и `normalizer-cli` для parser, normalization и
taxonomy. Пакет не реализует XP и не заменяет официальный runtime.

## Возможности

- `MpSiemSdk.validate(formula, evidence, config)`:
  - записывает formula во временную изолированную папку;
  - вызывает `rcc --lang=normalization` и собирает `formulas_graph.json`;
  - запускает `normalizer-cli` отдельно для каждого RAW;
  - возвращает typed `MpValidationReport` с graph/replay результатами, per-case events и bounded
    `diagnostics` с точными `rcc` file/line/message (stdout/stderr захватываются через PIPE).
- `MpReferenceSearch.search(query)` — bounded lexical search по полной локальной документации:
  сначала AND всех terms, затем ranked OR fallback с `match_mode` вместо серии пустых ответов.
- `config_from_env()` — конфигурация SDK путей контроллера, без передачи host paths модели.

Нет собственного XP parser/interpreter, LLM loop, БД, таблиц или скрытых defaults.

## Agent tools

Во всех трёх пакетах доступны:

- `search_mp_siem_reference` — поиск по полному developer reference;
- `validate_mp_formula` — graph build и replay через настоящий SDK;
- `mp_formula` в case-form для сохранения кандидата, включая обычные non-coordinated cases;
  закрытые probe+CEF payloads нужны только специальному RuBackup coordinated mode.

Разделение ответственности:

- parser — TEXT/captures/applicability;
- normalization — expressions и типы значений;
- taxonomy — MP fields, Enum, categories и assignments.

## Конфигурация окружения

Обязательные:

```text
MP_SIEM_SDK_NORMALIZER_CLI = /path/to/normalizer-cli[.exe]
MP_SIEM_SDK_RCC           = /path/to/rcc[.exe]
MP_SIEM_SDK_TAXONOMY      = /path/to/taxonomy.json
MP_SIEM_SDK_KB            = /path/to/knowledge-base
MP_SIEM_DOCS_DIR          = /path/to/docs/mp_siem_28.0
```

Опциональные:

```text
MP_SIEM_SDK_SCHEMA        = /path/to/schema.json
MP_SIEM_SDK_APPENDIX      = /path/to/appendix.xp
MP_SIEM_SDK_LIB_PATH      = /path/to/macros
MP_SIEM_SDK_DOTNET_ROOT   = /path/to/dotnet
MP_SIEM_SDK_TIMEOUT_SECONDS = 30
```

Если `schema`/`appendix` не заданы, используются `{}` и пустой файл соответственно. Это подходит
для текущего closed subset без табличных списков и automatic host assignment, но не должно молча
применяться к правилам, которым эти файлы нужны.

## Результат

`MpValidationReport` содержит:

- `ok` — graph и все expected replay outcomes успешны;
- `graph_ok` — `rcc` собрал graph;
- `replay_ok` — все normalizer-cli cases совпали с ожиданиями;
- `errors` со стабильными кодами и `diagnostics` с точными official compiler/runtime messages;
- `warnings`;
- SHA-256 formula и graph;
- per-case `status`, `expected_event`, `actual_event`, `error`;
- `external_acceptance = "not_run"` — MP import и vendor coverage не выдумываются.

`Build success` от `rcc` не является semantic acceptance. Успешный replay не является MP import
acceptance или vendor-confirmed coverage.

## Проверки

```powershell
uv sync
just test
uv run python tmp\smoke_official_sdk.py
uv run python tmp\smoke_agent_tools.py
uv run python tmp\smoke_agent_tools_live.py
```

Агентский Cisco ASA 106100 пример без заранее supplied formula и без custom AST:
`tmp/cisco_agent_formula.xp` + `tmp/cisco_agent_formula.report.json`. Исходный RAW нормализуется,
wrong message ID отклоняется. `tmp/smoke_diagnostics.py` отдельно доказывает получение точного
`rcc` diagnostics и ranked reference fallback.

`smoke_agent_tools.py` вызывает agent-facing tools из всех трёх пакетов и подтверждает graph/replay
и docs search. `smoke_agent_tools_live.py` дополнительно проверяет, что каждый живой LLM loop сам
вызывает `validate_mp_formula`, сохраняет исходную формулу в submitted case и оставляет JSONL trace;
он не заменяет deterministic SDK acceptance и требует настроенные LLM/embeddings. Подтверждённый
результат: parser/normalization по 1 вызову и taxonomy 2 вызова, все cases `submitted`, open
feedback 0, 73 taxonomy trace events и 0 duplicate tool calls; report —
`rule_orchestration/tmp/live_agent_sdk.report.json`.
