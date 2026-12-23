# Приложение: механика LLM-агентов (Parser baseline)

Источник: сравнительная read-only инвентаризация. Ничего не запускалось.
Все pytest-циклы используют FakeAgent/fake model; живое поведение — только
`tmp/smoke_*.py`, которые не выполнялись.

Корень путей: `src/`; `P` = parser_agent, `N` = normalization_agent,
`T` = taxonomy_agent (ordinary), `F` = taxonomy Factory.

## 1. Model construction и env controls

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | implemented | `parser_agent/src/parser_agent/agent/model.py:make_model`; `config.py:Settings`; `agent_core/src/agent_core/llm.py:make_chat_model` | Передаёт `temperature/max_retries/streaming` из Settings; `.env` приоритетнее shell. |
| N | partial | `normalization_agent/src/normalization_agent/agent/model.py:make_model` | Читает только model/base_url/api_key/timeout; теряет temperature/max_retries/streaming (уходят в дефолты ядра 0/5/True); `Settings()` без `from_env`. |
| T | divergent | `taxonomy_agent/src/taxonomy_agent/agent/model.py:make_model` | Читает `os.getenv`; другие дефолты `deepseek-chat`/`api.deepseek.com` против parser `gpt-jet`/`neuraldeep.ru`; теряет те же 3 env. |
| F | наследует T | `factory_loop.py` → `make_model` | Та же обвязка. |

## 2. Prompts, hash, goldens

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | implemented | `agent/prompts/__init__.py:system_prompt/observation_prompt`; `PROMPT_VERSION="registry-v15"`; `agent_core/prompting.py:prompt_hash/escape_log_markers`; `tests/test_prompt_golden.py` | system = инструкция + examples + JSON-схема ParserResponse; `<log>` экранируется; system_prompt_sha256 в трассу. |
| N | implemented | `agent/prompts/__init__.py` (`normalization-v15`); golden; `NORMALIZATION_WRITE_PROMPT_GOLDENS=1` | Зеркало P; case-протокол и RAW только в observation; MP/coordinated addenda. |
| T | implemented | `agent/prompts/__init__.py` (`taxonomy-v24`); `tests/test_agent_prompts.py` | `system_prompt(taxonomy,target_mode)` переписывает шаблон под 28.0 (666→923, datafield1..20); MappingDefinition: evidence убран, `$defs` отфильтрованы; добавляет upsert_mapping + TaxonomyResponse. |
| F | divergent/partial | `agent/factory_loop.py:FACTORY_SYSTEM_PROMPT` (inline) | Не в `prompts/`, нет PROMPT_VERSION/golden; prompt_hash всё же в trace. |

## 3. Tools, target filters, schemas, mutates

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | implemented | `agent/tools.py:registry_tool/RegistryTool/registry_tools`; `TOOL_ERROR_CODES`; `MUTATING_TOOLS` | `mutates` поле; invoke ловит ValidationError→ToolMessage; MP-тулы только mp/coordinated; case-тулы всегда. |
| N | implemented | `agent/tools.py:build_tools`; `RegistryTool`; `TOOL_ERROR_CODES` | Закрытые по session; include_case_tools; MP-тулы условные; request_extraction; 8 upsert_* mutating. |
| T | implemented | `agent/tools.py:build_tools`; `RegistryTool` | Нет TOOL_ERROR_CODES (explain_error); case-тулы через include_case_tools; search bounded. |
| F | implemented | `agent/factory_tools.py:build_factory_tools` | Без target_mode; submit_factory_case session-bound; нет save/publish; request_factory_semantic_input. |

## 4. Loop, parallel calls, budgets/retry/abort

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | implemented | `agent/loop.py:_RunState/_consume_stream/run_step`; `agent/limits.py` | Stream-based; учитывает параллельные ToolMessage; бюджеты 40/80/600s; repeated failed mutation→`repeated_failed_tool_operation`; mutation_generation. |
| N | implemented | `agent/loop.py:run_suggest`; `limits.py` 40/80/600; `MAX_COMPLETION_ATTEMPTS=3`; recursion 200 | invoke-based; mutating из tool.mutates; внешний retry 3; GraphRecursionError recovery. |
| T | implemented | `agent/loop.py:_execute/run_suggest`; `limits.py` 160/400/3600; 3 attempts | recursion 400 prod; InMemorySaver thread/attempt; восстановление winning terminal submit. |
| F | implemented | `agent/factory_loop.py:run_factory_loop` | recursion 400 захардкожен; 3 attempts; ранний return factory_semantic_input_required. |

Divergence: P — потоковый цикл с `agent.stream` + break на submit; N/T/F —
однократный `agent.invoke` + внешний completion-retry. Следствие: P не нужен
checkpointer/recursion-recovery, остальным нужен.

## 5. Case binding / form / workspace

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | implemented | `agent/tools.py:bind_observation_case/_case_scope_error` (ContextVar); `observation.py`; submit собирает ParserResponse | Case до side effects; case_id в prompt; workspace детерминированный. |
| N | implemented | `agent/tools.py:_scoped_case`; `session.py`; set_case/case_status/submit только с case_id | case-less batch разрешён; submit из session candidate; case_draft_changed guard. |
| T | implemented | `agent/tools.py:set_case/submit` (case_id == session.case_id); `session.py` | case-less разрешён; verdict без case. |
| F | implemented | `factory_tools.py:set_factory_case/submit_factory_case`; `factory_session.py` | всегда session-bound; нет case-less; FactoryCaseService отделён. |

## 6. Validation/preview/submit/final/terminal

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | implemented | `agent/validation.py:check_response`; `tools.py:submit`; `loop.py` case_submit_required | Текстовый final без submit не принимается. |
| N | implemented | `loop.py:terminal_submission` + derive_verdict | state_hash/validation/preview/unused-reasons; decision_mismatch/state_hash_mismatch recovery. |
| T | implemented | `loop.py:_execute` terminal_submission + decision-match | verdict mismatch/incomplete; mp formula; winning submit восстановление. |
| F | implemented | `factory_loop.py:_terminal_submission` + submit_factory_case | успешный submit сразу code-derived terminal; invalid terminal без submit → completion_diagnostics. |

## 7. Recursion/completion recovery и error handling

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | partial | `loop.py` recovery-петля; `middleware.py:handle_tool_errors` | Нет checkpointer/GraphRecursionError recovery (поток повторяет stream). |
| N | implemented | `loop.py:_recover_partial_messages`; `validation.py`; `middleware.py` | InMemorySaver + thread/attempt; recursion_partial_recovered/recursion_stop; invalid_work починен. |
| T | implemented | `loop.py:_recover_partial_messages`; except GraphRecursionError | восстановление terminal submit. |
| F | implemented | `factory_loop.py` GraphRecursionError → partial recovery | плюс completion_diagnostics. |

## 8. Checkpoint/compaction/history

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | implemented | `agent/checkpoint.py:trajectory_checkpoint`; `agent_core/compaction.py` через `_make_agent` fold_calls=True | MEMORY ≤8 строк + deterministic workspace; compaction только model request. |
| N | implemented | `agent/checkpoint.py:checkpoint_middleware`; fold_calls=True | зеркало P; checkpoint направляет к tool. |
| T | implemented | `agent/checkpoint.py`; fold_calls=True | checkpoint запрещает MEMORY/final/blocked; workspace от case_status. |
| F | implemented | `factory_loop.py` checkpoint_middleware + compaction | checkpoint_status → case_status; без workspace (candidate-based). |

## 9. Traces/durable/runtime identity

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | implemented | `agent/observation.py`; `services/observation_traces.py`; migration 0010 runtime_run_id | parser_observation_traces retention 5+5; X-Runtime-Run-Id. |
| N | implemented | `services/durable_traces`; `storage/traces.py`; migration 0008 | durable_trajectory running row per event. |
| T | implemented | `services/durable_traces.py`; migration 0003 | analysis run несёт runtime_run_id. |
| F | implemented | `factory_loop.py` TrajectoryRecorder | нет отдельной durable factory research таблицы. |

## 10. Feedback и runner recovery

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | implemented | `loop.py:_issue_recovery` + `feedback.resolve_recovered`; `tools.py:feedback` | runner_problem blocking + response_accepted. |
| N | implemented | `loop.py:_report_runner` + resolve_recovered; `tools.py:report_capability_feedback` | capability_problem + runner. |
| T | implemented | `loop.py:report/resolve_recovered`; `tools.py:report_capability_feedback` | runner_feedback_ids. |
| F | implemented | `factory_loop.py:report/resolve_recovered`; `factory_tools.py:report_factory_feedback` | то же. |

## 11. Research/save/publish/replay

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | divergent | `observation.py:run_observation`; `tools.py:save_draft/publish_draft` | Модель получает save/publish напрямую; submit независимо валидирует. |
| N | implemented | `loop.py` controller-only post-loop; `session.save/publish` explicit_confirmation_required | модели save/publish не передаются. |
| T | implemented | `loop.py` controller-only service.save_draft/publish_draft; replay map_normalized | модели не передаются. |
| F | implemented | `factory_loop.py`; контроллер FactoryService genesis/draft + replay | модели нет save/publish. |

## 12. Dream/analysis/requirements

| Агент | Статус | Evidence | Примечание |
|---|---|---|---|
| P | implemented (вне loop) | `entrypoints/dream_runner.py`; `entrypoints/trace_analysis.py`; `storage/requirements.py` migration 0011 | Dream guidance в prompt через run_observation(guidance); analysis вне loop. |
| N | implemented (вне loop) | `agent/dream.py:run_dream`; `agent/discovery.py`; migration 0010; refresh-parser-pins | DreamTrigger.due() перед research; stale parser_release → run_dream. |
| T | partial | `services/requirements.py`; refresh_normalization_release; analysis | Dream/outbox отсутствуют намеренно; RequirementClient к Normalization. |
| F | partial | `factory_session.request_semantic_input`; общий /v1/requirements | нет собственного Dream; semantic input останавливает публикацию. |

## 13. Сильные стороны Parser

- потоковый цикл, немедленный break на submit;
- единственный измеренный живой замер compaction;
- двойной prompt hash (observation + system_prompt_sha256);
- ContextVar-scope case до side effects;
- широкий characterization/golden/acceptance покров;
- diagnosis непокрытой RAW в prompt;
- отдельные read-only Dream и Code Evolution.

## 14. Одинаковый смысл, разошедшаяся реализация

- исполнение цикла: stream vs invoke+completion-retry;
- сборка модели: typed Settings vs Settings() без 3 env vs os.getenv другие defaults;
- save/publish: model tools vs controller-only;
- metrics: `_handle_message` vs `AgentMiddleware.after_model`;
- error-code extraction: `_error_code_from` с суффиксом vs `explain_error`;
- checkpoint prompt: требует MEMORY vs запрещает MEMORY/final/blocked.

## 15. Обоснованные доменные отличия

- N: запрет `$raw`, читает captures; модель не публикует; verdicts reuse/extend/new_profile/blocked.
- T: вход TaxonomyObservation (normalized+lineage), RAW только raw_evidence; MP flat; 8.0/28.0 reference.
- F: десять полей Core v2, event_type + module_refs, origin_v1, materialization, tenant/record identity.

## 16. Вероятные случайные несовместимости

- T defaults model/provider отличаются от P/N;
- N/T/F теряют temperature/max_retries/streaming;
- F prompt вне prompts/ без version/golden;
- F recursion=400 захардкожен; T run_suggest default 100, prod 400;
- N make_model использует Settings() без from_env, P — from_env.

## 17. Не доказано

- живое LLM-поведение (все pytest — fake);
- экономия compaction ×2–3 и равный замер N;
- семантическое качество mapping/normalization без live-smoke;
- «Parser лучше» по качеству — подтверждены только структура и полнота покрытия.
