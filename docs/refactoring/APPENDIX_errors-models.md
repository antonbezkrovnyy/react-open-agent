# Приложение: ошибки, модели и внутренние проверки

Read-only; pytest/БД/Docker/LLM не запускались. Числа — статический AST-подсчёт
class/`_spec(...)` без механического перечисления полей.

## 1. ERROR_HANDLING.md против реализации

`parser_agent/ERROR_HANDLING.md` в основном точен для Parser, но не является
общим контрактом трёх агентов.

### 1.1. Подтверждено кодом

- RegistryTool.invoke перехватывает Pydantic ValidationError → ToolMessage error
  (`agent/tools.py:85-112`); middleware переводит неожиданные исключения
  (`agent/middleware.py:38-60`); loop считает failure по status/ok/error
  (`agent/loop.py:92-124`); validate_draft может быть успешным вызовом с domain
  failure (`agent/tools.py:549-578`).
- Те же три условия продублированы N (`loop.py:77-99`) и T (`loop.py:56-80`).
- ToolResult во всех трёх — open envelope `extra="allow"`, только
  `schema_version` (`domain/models/tool_results.py`).
- Domain structural validators Parser подтверждены model_validator/build guards.
- Expected engine failure — result, не exception (execute/dispatch/tree ResourceLimit).
- Services locks/transaction scope подтверждены (cases/publication/db.py/feedback/
  exchange/semantic_index).
- Websearch guard до HTTP, dimension mismatch без zip, publish rollback, LLM
  `max_retries=5` default, append-only recorder, compaction только model request.

### 1.2. Устарело или слабее реализации

- `invalid_response` fallback: фактический Parser loop любой финал без submit
  превращает в `case_submit_required`; `invalid_response` остался только в submit
  при сборке ParserResponse.
- LLM retries общие только как default: Parser передаёт PARSER_AI_*, N/T не
  читают env temperature/retries/streaming.
- Parser stale ingestion: `recover_stale()` всегда `failed`, `next_pending()` не
  фильтрует attempts — нет глобального dead_letter bound (N это делает).

## 2. ERROR_CATALOG и recovery

| Контур | Всего | llm=True | dynamic=True | ErrorSpec owner |
|---|---:|---:|---:|---|
| Parser | 259 | 164 | 74 | собственный |
| Normalization | 280 | 221 | 44 | дублированный |
| Taxonomy | 208 | 208 | 85 | импорт parser ErrorSpec |
| agent_core | 0 | — | — | каталога нет |

Пересечения: P↔N 68, P↔T 48, N↔T 58, все три 47. Это три независимых public
contract с частичным mirror. Recovery resolution: P/T exact+longest prefix; N
дополнительно trailing space и вложенные rule:error:details. Taxonomy помечает
llm=True даже storage/infrastructure codes; у P/N есть internal class.

### 2.1. Отсутствующие emitted codes

- Parser: `ambiguous_probe`, `empty_match` (`engine/matchers/tree.py:424-447`),
  `ingestion_lease_expired` (`storage/ingestion.py:134-146`), Dream-internal
  `required_field_not_in_output_contract`, `output_contract_type_mismatch`,
  `output_contract_nullable_mismatch`, `raw_capture_not_preserved`,
  `golden_rejected`, `golden_mismatch`, `feedback_resolve_failed`.
- Parser dynamic suffix с `dynamic=False`: `uncovered_probe_remainder:{layer}`,
  `ambiguous_remainder_consumers:{layer}` (`engine/layers.py:47-64`).
- Core: `exchange_resolution_required` эмитится, нет ни в одном каталоге.
- Normalization `validate_normalization` 11 кодов без catalog:
  `duplicate_normalization_fields`, `duplicate_lookups`, `duplicate_transforms`,
  `duplicate_normalization_components`, `field_alias_conflict`,
  `transform_positive_evidence`, `transform_negative_evidence`,
  `component_binding_error`, `required_field_has_no_mapping`,
  `normalization_positive_evidence`, `normalization_negative_evidence`.
- Taxonomy: `factory_case_verdict_mismatch` (`agent/factory_loop.py:309-329`).

## 3. Middleware, retry, feedback, traces

| Аспект | Parser | Normalization | Taxonomy |
|---|---|---|---|
| Args Pydantic | RegistryTool+middleware | то же | то же |
| Unexpected exception | code + exception_type, без prose | code + полный Type:message | code + полный Type:message |
| Auto-feedback middleware | нет | capability_problem | capability_problem |
| mutates guard | отдельный MUTATING_TOOLS | из tools | из tools |
| Dedup signature | agent+target+category+summary | target+category+summary | run_id+category+summary |
| Resolve | без nonempty guard/unchanged DTO | nonempty + unchanged | nonempty + unchanged |
| Trace incremental filter | да | нет (final only) | нет |

Retry/abort алгоритм общий по смыслу, продублирован. Различия: P завершает
сразу после submit; N/T MAX_COMPLETION_ATTEMPTS=3 + GraphRecursionError +
InMemorySaver; T восстановление winning submit; P не имеет GraphRecursion
recovery. Budget boundary: P запрещает новый stream при model_calls>=max;
N/T используют только `>`.

`research_failed` — runner feedback category, отсутствует в Parser ERROR_CATALOG.

## 4. Что в agent_core (реальные потребители)

- llm (P/N/T), metrics (все), prompting (все), trajectory (все), compaction
  (все + Factory), embedding (все), checks/error_coverage (scripts всех),
  websearch (P+N), exchange (только P direct), dream_trigger (только N direct).

`exchange` и `dream_trigger` формально общие, но имеют по одному direct
consumer — не соответствуют правилу «обкатано несколькими агентами».

Общие по смыслу, но продублированные: ERROR_CATALOG/ErrorSpec/explain_error,
RegistryTool/middleware/recovery, _RunState/limits/repeated-failure, checkpoint,
feedback/research/traces, session_scope/upsert/locks, publication/case/requirement
state machines, ToolResult, case/response/analysis models.

Parser-specific: grammar registry, dispatch/capture, ResearchReport/ParserResponse,
snapshot compaction, Dream apply, ingestion, Exchange mailbox, CaseForm flow.
`RegistryModel`/`canonical_hash`/`NAME`/`PARSER_ID` используются всеми, но лежат
в parser domain.

## 5. Census моделей (приблизительно)

| Роль | Parser | Normalization | Taxonomy | agent_core |
|---|---:|---:|---:|---:|
| Domain registry/core | ~15 | ~13 | ~13 | 0 |
| LLM/tool I/O | ~7 | ~2 | ~2 | 0 |
| Runtime/result/case/HTTP/settings/run-state | ~13 | ~13 | ~17 | 0 |
| Persistence ORM | 16 | 16 | 16 | 0 |
| Diagnostics/errors/analysis | ~8 | ~3 | ~2 | ~2 |
| Requirements | ~4 | ~11 | ~2 | ~3 |
| Dream | ~6 | ~2 | 0 | ~1 |
| MP/Factory/coordinated | ~7 | ~7 | ~53 | 0 |
| Test-only DTO/schema | ~2 | 0 | 0 | ~4 |

Дубли/неясные модели:
- ObservationCase/CaseForm/CaseResult повторяются;
- NormalizationResponse ≈ TaxonomyResponse; FactoryResponse без blocked→limitations;
  FactoryCaseForm без status↔submitted_result;
- AnalysisEvidence/Finding почти дословно повторяются; Parser TypedFinding богаче;
- ExtractionContract/ExpectedFieldContract/TransformationContract похожи, не
  эквивалентны;
- envelopes без общего `ok == not errors`; FactoryExecutionResult.result обязателен
  даже при ok=false;
- TaxonomyCaseRecord два payload schemas без row discriminator;
- ToolResult — open compatibility envelope.

Compatibility-only: Parser Dream consumer projections extra=ignore; open ToolResult;
legacy single-capability aliases; Factory Core v1/nullable fields; TaxonomyService.map
library path; NormalizationCase.FieldMetadata projection.

## 6. Внутренние проверки agent_core

| Механизм | Проверки и ограничения |
|---|---|
| check_error_codes/main_error_codes/check_recovery | missing LLM recovery → exit 1; missing literal → warning+0 (`checks.py:64-92`) |
| main_domain_docs/collect_models/check_model | missing docstring/description → exit 1 |
| scan_source/duplicate/error_coverage | uncatalogued/duplicates/no recovery → exit 1; но не видит failure_result/tuple/add/computed/feedback |
| encode/encode_many/normalize_vector | invalid/zero vector |
| searxng_search | empty/unsafe/invalid_limit/unavailable до HTTP |
| Exchange validation/signature | self-address, naive time, blank subject/request/resolution |
| Dream threshold/time | config positive/aware errors |
| history fold | negative keep_rounds, fold count, history unchanged |
| JSONL recorder/on_write | append, duplicates, immediate publish |
| LLM factory/metrics/prompt | timeout validation, usage status, hash/fence |

Gaps: scan_source ограничен; catalog→tests строковый, не emitter; normalization
JSON fixture сам содержит каталог (self-referential); exchange blank resolution
не pin; fold_tool_call_arguments direct negative не закрыт.

## 7. Дополнительные проблемы

- `SemanticRequirement.factory_record` в identity, но не в IMMUTABLE_FIELDS.
- Factory checkpoint: case_id формат, workspace, hardcoded ok, next_action —
  несовместимы с ordinary checkpoint.
- `mutates` не совпадает с side effects (Parser feedback; Factory set/submit/
  semantic/feedback).
- Taxonomy publication freshness читает cached NormalizationService.snapshot.
- `research_failed` как feedback category без catalog entry.
