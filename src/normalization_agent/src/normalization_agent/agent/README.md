# agent/ — внешний контур: решение LLM

Здесь живёт всё, что касается модели: сборка промптов, ReAct-цикл с гейтами,
инструменты, Dream-оркестрация. Модель **не** публикует и **не** выносит
вердикт: сохранение/публикация — контроллер (services), вердикт — деривация
кода (`services.cases.build_result`).

## Промпты (`prompts/`)

Единая точка сборки — модель видит не .md-файлы, а собранные тексты:

- `system_prompt(target_mode="native")` — стабильная инструкция `registry_system.md`,
  vendor-neutral примеры `registry_examples.md` + JSON-схема `NormalizationResponse`;
  MP addenda подключаются только controller mode `mp`;
- `observation_prompt(...)` — короткий шаблон `registry_research.md`: только
  задание, parser_id/profile/context/permissions, литерал `case_id=<id>` и
  untrusted строка в `<log>`; общий протокол не дублируется в observation.
  Маркеры `<log>`/`</log>` внутри данных экранируются (`escape_log_markers`) —
  подделать границу нельзя;
- `PROMPT_VERSION`, `prompt_hash` — хэш собранного промпта пишется в трассу;
- golden-тесты пины именно собранные тексты
  (`tests/test_prompt_golden.py`, перезапись `NORMALIZATION_WRITE_PROMPT_GOLDENS=1`).

Правка доменной схемы меняет JSON-схему в system prompt и ловится golden-тестом.

## Цикл (`loop.py` + `__init__.py`)

`suggest(...)` (внешний API) -> `run_suggest`: ReAct-цикл LangChain агента с
контуром ответственности:

- **Бюджеты**: `limits.py` env-таблицей (`NORMALIZATION_AGENT_MAX_MODEL_CALLS`
  / `MAX_TOOL_CALLS` / `DEADLINE_SECONDS`) + recursion limit; отказ бюджета —
  structured stop с feedback, не зависание.
- **Compaction**: `agent_core.compaction` сворачивает tool-результаты и большие
  arguments старых AI tool calls (`fold_calls=True`) за пределами
  `NORMALIZATION_AGENT_COMPACT_KEEP_ROUNDS` (default 6) в дайджест
  `..._COMPACT_PREVIEW` символов только в model-запросе; история и трасса —
  полные, факт — событие `compaction` в трассе.
- **Kill-guard**: `_scan_tool_messages` следит за повторами провалов; убийство
  прогона — только за трекратно повторяющуюся **мутирующую** операцию
  (`RegistryTool.mutates` — метаданные инструмента), read-only повторы дают
  коррекцию. Код `repeated_failed_tool_operation`.
- **Submit-гейт**: валидный финальный ответ не принимается, пока case
  `status=="open"` — модель обязана вызвать `submit(case_id)`; post-loop
  code-ритуал — safety-net, не основной путь. Submit выводит результат из session candidate,
  включая controller-only unsaved work при `allow_save=False`, а не из несвязанного active release.
  Перед `mark_submitted` tool независимо выполняет full validation текущего candidate при необходимости
  и проверяет preview; failed validation не меняет case status. `return_direct` submit принимается
  только внутри budget, с nonempty unused-capture reasons и при
  совпадении submitted result, candidate hash, последней full validation и preview; после изменения
  work старый terminal submit нельзя переиспользовать. Чужой attached draft с другим hash отклоняется;
  после failed submit свой candidate сохраняется как новый version-zero draft и заменяет прежний под
  optimistic `expected_draft_id`, поэтому preview/verdict/submitted identity относятся к одному snapshot.
  Финальный `decision` (включая case-less JSON без submit) сверяется с кодовой деривацией.
- **Runner-feedback контур**: провал runner-проверок → `runner_problem`
  (blocking feedback), принятый ответ замыкает его `resolve_recovered`.
- **Checkpoint**: `checkpoint.py` — каждые N tool-вызовов MEMORY не более 8
  строк с attempt ledger и workflow inspect → preview_normalization → upsert →
  validate_draft → preview replay → save draft контроллером → submit. В prompt,
  return и `trajectory_checkpoint` попадает детерминированный workspace из
  `case_status`; несохранённая `session.candidate()` явно помечается `unsaved`.
  Публичный `case_status` без session остаётся сводкой только persisted
  active/attached draft. `result["work"]` — полный merged `session.candidate()` для точного draft/replay identity;
  parser-scoped `session.work` остаётся внутренним edit buffer и не может удалить profiles других parser IDs.
  Callback пишет событие и при `invoke`, без custom stream.
  `suggest(..., checkpoint_interval=...)` меняет N для smoke/acceptance (default 10).
- **Трасса**: JSONL через `TrajectoryRecorder` (`agent_core.trajectory`, общее
  ядро; раньше — seam в пакет парсера): `trace_start` с
  prompt-хэшем, сообщения, `trace_end`/`trace_summary`; `trajectory_path` в
  `suggest`. Kill не слепой: `GraphRecursionError` не привозит сообщений,
  partial-история достаётся из prod-checkpointer (`InMemorySaver`, thread на
  attempt) и ложится в трассу (`recursion_partial_recovered`/`recursion_stop`).
  Боевой smoke (`tmp/smoke_agent.py`) пишет трассу — ритуал приёмки.

## Инструменты (`tools.py`)

`build_tools(target_mode=...)`: inspect/execute parser, search кирпичей +
research + web_search (гарды обезличивания parser-сервиса SearXNG), upsert-ы
рабочей копии, preview/validate, extraction-запрос, capability feedback. Два MP SDK
tools добавляются только в `mp`; native их не получает. Три
case-тула (`set_case`/`case_status`/`submit`) передаются только при явном case_id;
в case-less batch reasons идут в `NormalizationResponse`. `save_draft`/`publish_draft`
модели **не** передаются. Мутируемость — метаданные (`RegistryTool.mutates`),
не множество имён в цикле; коды ошибок тулов — `TOOL_ERROR_CODES` (граница
сверяет с `ERROR_CATALOG`).

## Прочее

| Файл | Роль |
|---|---|
| `session.py` | `NormalizationSession`: локальная work-копия, controller-bound `case_id`, explicit `latest_saved_draft_id`, `allow_save`/`allow_publish` |
| `validation.py` | разбор и сверка финального `NormalizationResponse` (схема, scoped parser_id) |
| `middleware.py` | метрики модели из `usage_metadata` (честный `token_usage_status` через parser-metrics) |
| `discovery.py` | Dream-discovery: находки LLM как валидируемый контракт (`DreamDiscoveryResponse`) |
| `dream.py` | Dream-оркестрация: discovery → компакты → localization → публикация только через общий гейт |
| `localization.py` | ru-копии описаний через LLM (падение перевода не ломает dream) |
| `batch.py` | прогон очереди покрытия agent-политикой (детерминированная очередь — services.batch) |
| `text.py` | helper: текст сообщения LangChain (строка/блоки) |
