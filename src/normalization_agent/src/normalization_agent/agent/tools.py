import functools
from typing import Literal

import httpx

from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import ValidationError

from normalization_agent.agent.modes import (
    TargetMode,
    case_argument_error,
    case_tool_schema,
    native_profile_tool_schema,
    validate_target_mode,
)
from normalization_agent.agent.session import NormalizationSession
from normalization_agent.agent.validation import completion_recovery, validation_error_response
from normalization_agent.domain import explain_error
from normalization_agent.domain.models.registry import (
    EvidenceCase,
    FieldDefinition,
    LookupDefinition,
    NormalizationComponent,
    NormalizationContext,
    NormalizationDefinitionsEdit,
    NormalizationProfileEdit,
    Rule,
    TransformDefinition,
)
from normalization_agent.domain.models.transformations import ExtractionRequest
from normalization_agent.domain.models.tool_results import ToolResult
from normalization_agent.engine.parser_contract import execute_parser_contract, snapshot_kwargs
from normalization_agent.services import cases as case_service
from normalization_agent.services.mp import cases as mp_cases
from normalization_agent.services.mp.parser_formulas import get_parser_formula
from normalization_agent.storage.feedback import capability_problem
from mp_siem_sdk import MpEvidenceCase, config_from_env, get_mp_siem_sdk, get_reference_search
from normalization_agent.services.semantic import embedding_client, model_name, search_research as search_research_records
from normalization_agent.services.workbench import inspect_parser as inspect_one_parser
from normalization_agent.services.workbench import (
    inspect_definition as inspect_one_definition,
    search_components as search_component_definitions,
    search_fields as search_field_definitions,
    search_lookups as search_lookup_definitions,
    search_profiles as search_profile_definitions,
    search_transforms as search_transform_definitions,
)
from agent_core.websearch import searxng_search as _searxng_search
from parser_agent.config import Settings
from parser_agent.engine import execute_parser as run_parser


def searxng_search(query: str, limit: int = 5) -> dict:
    """Web search через общий механизм `agent_core.websearch` (гарды обезличивания в ядре).

    ENV-разрешение (`SEARXNG_*`) — то же, что было до закрытия шва: парсерный
    сервис читал `Settings.config_value` с теми же ключами.
    """
    return _searxng_search(query, limit, config_value=Settings.config_value, http=httpx)


SearchMode = Literal["exact", "semantic", "hybrid"]
EntityKind = Literal["field", "lookup", "transform", "component", "profile"]
ConflictPolicy = Literal["error", "require_equal", "first_wins", "last_wins"]


# Коды, которые тулы возвращают в поле `error`; boundary-тест сверяет их с
# доменным каталогом (каждый — llm-код с recovery).
TOOL_ERROR_CODES = {
    "parser_scope_forbidden",
    "parser_not_found",
    "unknown_normalization_entity_kind",
    "normalization_entity_not_found",
    "invalid_search_mode",
    "normalization_validation_failed",
    "registry_validation_failed",
    "empty_definitions",
    "unknown_definition_collections",
    "unsupported_transform",
    "explicit_confirmation_required",
    "draft_not_created_by_this_normalization_session",
    "tool_execution_failed",
    "case_not_found",
    "case_scope_mismatch",
    "case_already_submitted",
    "case_draft_changed",
    "case_form_incomplete",
    "mp_sdk_config_invalid",
    "mp_sdk_process_failed",
    "mp_sdk_rcc_failed",
    "mp_sdk_expected_normalized",
    "mp_sdk_expected_rejection",
    "mp_sdk_event_mismatch",
    "mp_sdk_invalid_output",
    "mp_sdk_timeout",
    "mp_parser_formula_not_found",
    "mp_parser_formula_unavailable",
    "mp_parser_formula_mismatch",
    "mp_reference_query_empty",
    "mp_reference_unavailable",
    "case_stale",
    "normalization_draft_not_found",
    "normalization_draft_not_created",
    "invalid_tool_arguments",
    # коды гардов web search (сервис парсера, единый источник гардов)
    "empty_query",
    "unsafe_query",
    "invalid_limit",
    "searxng_unavailable",
}


def _with_recovery(code: str, fallback: str = "", **extra) -> dict:
    spec = explain_error(code)
    result: dict = {"ok": False, "error": code, **extra}
    if spec is not None:
        result["meaning"] = spec.meaning
        result["recovery"] = spec.recovery or fallback
    elif fallback:
        result["recovery"] = fallback
    return result


def _ensure_recovery(result: dict) -> dict:
    if result.get("ok") is False and "recovery" not in result:
        code = result.get("error")
        if code is None:
            errors = result.get("errors") or result.get("issues")
            if isinstance(errors, list) and errors:
                first = errors[0]
                code = first if isinstance(first, str) else first.get("error") if isinstance(first, dict) else None
        if code is None:
            code = "tool_execution_failed"
        if isinstance(code, str) and (code.startswith("ValueError:") or code.startswith("ValidationError:")):
            return {
                "ok": False,
                "error": code,
                "recovery": "Исправь аргументы по тексту ошибки; схема модели в system prompt.",
                **{k: v for k, v in result.items() if k not in ("ok", "error", "recovery")},
            }
        return _with_recovery(
            code,
            **{k: v for k, v in result.items() if k not in ("ok", "error")},
        )
    return result


def _scoped_case(session: NormalizationSession, case_id: str) -> tuple[dict | None, dict | None]:
    """Case tools may touch only the controller-bound observation and its exact parser/RAW."""
    bound_case_id = getattr(session, "case_id", None)
    if bound_case_id != case_id:
        return None, _with_recovery(
            "case_scope_mismatch",
            case_id=case_id,
            expected_case_id=bound_case_id,
        )
    case = case_service.get_case(case_id)
    if case is None:
        return None, _with_recovery("case_not_found", case_id=case_id)
    if case["parser_id"] != session.parser_id or case["raw"] != session.raw:
        return None, _with_recovery(
            "case_scope_mismatch",
            case_id=case_id,
            expected_case_id=bound_case_id,
            expected_parser_id=session.parser_id,
            actual_parser_id=case["parser_id"],
            raw_mismatch=case["raw"] != session.raw,
        )
    return case, None


class RegistryTool(StructuredTool):
    """Инструмент агента: мутируемость — поле инструмента, а не множество имён в цикле."""

    mutates: bool = False

    def invoke(self, input, config=None, **kwargs):
        """Схемные ошибки возвращаем сами, до того как ToolNode скроет typed recovery."""
        try:
            return super().invoke(input, config, **kwargs)
        except ValidationError as error:
            return ToolMessage(
                content=validation_error_response(error),
                tool_call_id=input.get("id", "") if isinstance(input, dict) else "",
                name=self.name,
                status="error",
            )
        except TypeError as error:
            message = str(error)
            binding_markers = (
                "unexpected keyword argument",
                "missing required positional argument",
                "multiple values for argument",
            )
            if not any(marker in message for marker in binding_markers):
                raise
            return ToolMessage(
                content=completion_recovery(
                    "invalid_tool_arguments",
                    "Fix the rejected call using allowed_arguments. This is a caller-correctable schema error, "
                    "not a tool capability gap.",
                    invalid_parameters=[{"parameter": "arguments", "problem": message}],
                    allowed_arguments=sorted(self.args),
                ),
                tool_call_id=input.get("id", "") if isinstance(input, dict) else "",
                name=self.name,
                status="error",
            )


def registry_tool(*, mutates: bool = False, return_direct: bool = False):
    """Тул агента: результат пропускается через ToolResult, мутируемость — метаданные.

    functools.wraps сохраняет сигнатуру и docstring для схемы аргументов LangChain;
    `mutates` различает read-only тулы и правящие локальную work.
    """

    def decorator(func):
        @functools.wraps(func)
        def typed_result(*args, **kwargs):
            return ToolResult.model_validate(func(*args, **kwargs)).model_dump(mode="json")

        return RegistryTool.from_function(typed_result, mutates=mutates, return_direct=return_direct)

    return decorator


def _clip(value, limit: int = 500):
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "…"
    return value


def _validation_for_model(report: dict, detail: str) -> dict:
    """Summary ограничивает execution trace; full возвращает отчёт без преобразований."""
    if detail == "full" or not report.get("issues"):
        return report
    issues = []
    for original in report["issues"][:10]:
        issue = {}
        for key, value in original.items():
            if key == "trace":
                continue
            if key == "failing_path" and isinstance(value, list):
                issue[key] = value[-12:]
                issue["failing_path_truncated"] = max(0, len(value) - 12)
            else:
                issue[key] = _clip(value)
        trace = original.get("trace") or []
        if trace:
            last = trace[-1]
            issue["failure"] = {
                key: _clip(last.get(key)) for key in ("path", "offset", "name", "failed_input") if key in last
            }
            issue["trace_entries"] = len(trace)
            issue["trace_truncated"] = True
        issues.append(issue)
    return {
        **report,
        "issues": issues,
        "issues_total": len(report["issues"]),
        "issues_truncated": max(0, len(report["issues"]) - len(issues)),
        "detail": "summary",
        "full_detail": "Повтори с detail='full' для полного execution trace",
    }


def build_tools(
    session: NormalizationSession,
    *,
    include_case_tools: bool = True,
    target_mode: TargetMode = "native",
) -> list:
    validate_target_mode(target_mode)

    def native_profile_guard(profile) -> dict | None:
        if target_mode == "mp":
            return None
        mp_formula = profile.get("mp_formula") if isinstance(profile, dict) else profile.mp_formula
        mp_capture_map = profile.get("mp_capture_map") if isinstance(profile, dict) else profile.mp_capture_map
        if mp_formula is not None or mp_capture_map:
            return _with_recovery(
                "invalid_tool_arguments",
                message="Native target forbids mp_formula and mp_capture_map on Normalization profiles",
            )
        return None

    @registry_tool()
    def inspect_parser(parser_id: str) -> dict:
        """Показывает parser.description, record_schema[].description, output contract, Layers, компоненты, Evidence и normalization profile ровно одного parser."""
        if parser_id != session.parser_id:
            return _with_recovery("parser_scope_forbidden", parser_id=parser_id)
        return inspect_one_parser(session.parser_snapshot, session.normalization_snapshot, parser_id)

    @registry_tool()
    def execute_parser(parser_id: str, raw: str) -> dict:
        """Выполняет готовый parser без модели и возвращает фактические captures и trace."""
        if parser_id != session.parser_id:
            return _with_recovery("parser_scope_forbidden", parser_id=parser_id)
        parser = next((item for item in session.parser_snapshot.parsers if item.parser_id == parser_id), None)
        if parser is None:
            return _with_recovery("parser_not_found", parser_id=parser_id)
        # ExecutionResult — TypedDict общего ядра; наружу plain dict (как у парсера)
        return execute_parser_contract(session.parser_snapshot, parser, raw, native_executor=run_parser)

    @registry_tool()
    def search_fields(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет существующие FieldDefinition по имени, aliases, описанию и примерам."""
        return _ensure_recovery(search_field_definitions(session.candidate(), query, mode))

    @registry_tool()
    def search_components(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет переиспользуемые NormalizationComponent по inputs, rules, описанию и usage."""
        return _ensure_recovery(search_component_definitions(session.candidate(), query, mode))

    @registry_tool()
    def inspect_definition(kind: EntityKind, entity_id: str) -> dict:
        """Показывает определение, bilingual-описания, references и parser usage перед расширением."""
        return _ensure_recovery(inspect_one_definition(session.candidate(), kind, entity_id))

    @registry_tool()
    def search_lookups(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет LookupDefinition по entries, unknown policy, описанию и parser usage."""
        return _ensure_recovery(search_lookup_definitions(session.candidate(), query, mode))

    @registry_tool()
    def search_transforms(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет registered TransformDefinition по implementation, types, examples и описанию."""
        return _ensure_recovery(search_transform_definitions(session.candidate(), query, mode))

    @registry_tool()
    def list_transform_implementations() -> dict:
        """Возвращает типы, source_coverage и исполняемые positive/negative examples каждой registered implementation."""
        from normalization_agent.engine.transforms import TRANSFORM_METADATA
        return {
            "ok": True,
            "implementations": TRANSFORM_METADATA,
            "note": "implementation — код-владемая операция движка; TransformDefinition ссылается на неё по имени",
        }

    @registry_tool()
    def search_profiles(query: str, mode: SearchMode = "hybrid") -> dict:
        """Ищет NormalizationDefinition для изучения похожих mappings и Evidence."""
        return _ensure_recovery(search_profile_definitions(session.candidate(), query, mode))

    @registry_tool()
    def search_research(query: str, parser_id: str = "") -> dict:
        """Ищет прошлые Normalization Research для reuse решений и ограничений."""
        return _ensure_recovery(search_research_records(session.candidate(), query, parser_id))

    @registry_tool()
    def web_search(query: str, limit: int = 5) -> dict:
        """Ищет документацию вендора через SearXNG только по обезличенным идентификаторам (message ID, product, field names), не по RAW."""
        return _ensure_recovery(searxng_search(query, limit))

    @registry_tool(mutates=True)
    def upsert_definitions(definitions: NormalizationDefinitionsEdit) -> dict:
        """Атомарно добавляет полный набор definitions и profile текущего parser в локальную work."""
        profiles = (
            definitions.get("normalization_profiles", [])
            if isinstance(definitions, dict)
            else definitions.normalization_profiles
        )
        for profile in profiles:
            rejected = native_profile_guard(profile)
            if rejected is not None:
                return rejected
        return _ensure_recovery(session.upsert_definitions(definitions))

    @registry_tool(mutates=True)
    def upsert_component(component: NormalizationComponent) -> dict:
        """Создаёт typed NormalizationComponent с абстрактными inputs только в локальной work."""
        return _ensure_recovery(session.upsert_component(component))

    @registry_tool(mutates=True)
    def upsert_field(field: FieldDefinition) -> dict:
        """Создаёт или обновляет FieldDefinition только в локальной normalization work."""
        return _ensure_recovery(session.upsert_field(field))

    @registry_tool(mutates=True)
    def upsert_lookup(lookup: LookupDefinition) -> dict:
        """Создаёт конечный LookupDefinition с обязательным on_unknown в локальной work."""
        return _ensure_recovery(session.upsert_lookup(lookup))

    @registry_tool(mutates=True)
    def upsert_transform(transform: TransformDefinition) -> dict:
        """Регистрирует только TransformDefinition с существующей implementation и examples в локальной work."""
        return _ensure_recovery(session.upsert_transform(transform))

    @registry_tool(mutates=True)
    def upsert_profile(profile: NormalizationProfileEdit) -> dict:
        """Атомарно создаёт или заменяет весь NormalizationDefinition текущего parser в локальной work, включая positive/negative Evidence."""
        rejected = native_profile_guard(profile)
        if rejected is not None:
            return rejected
        return _ensure_recovery(session.upsert_profile(profile))

    @registry_tool(mutates=True)
    def upsert_mapping(
        rule: Rule,
        evidence: list[EvidenceCase] | None = None,
        negative_evidence: list[str] | None = None,
        required_fields: list[str] | None = None,
        allowed_fields: list[str] | None = None,
        conflict_policy: ConflictPolicy | None = None,
    ) -> dict:
        """Добавляет или заменяет Rule по rule.name в профиле текущего parser локальной work.

        Переданные evidence/negative_evidence/required_fields/allowed_fields/conflict_policy
        полностью заменяют соответствующие поля профиля; None оставляет их без изменений.
        """
        return _ensure_recovery(session.upsert_mapping(rule, evidence, negative_evidence, required_fields, allowed_fields, conflict_policy))

    @registry_tool()
    def preview_normalization(raw: str, context: NormalizationContext | None = None) -> dict:
        """Детерминированно показывает captures, normalized fields, ошибки, unused captures и lineage локальной work."""
        serialized = None if context is None else context.model_dump(mode="json")
        return _ensure_recovery(session.preview(raw, serialized))

    @registry_tool()
    def validate_draft(detail: Literal["summary", "full"] = "summary") -> dict:
        """Прогоняет полный release gate; summary сокращает issues/trace, full возвращает весь отчёт.

        Args:
            detail: summary — первые 10 issues и последний failure; full — полный отчёт.
        """
        return _ensure_recovery(_validation_for_model(session.validate(), detail))

    @registry_tool(mutates=True)
    def request_extraction(requirement: ExtractionRequest, summary: str, blocking: bool = False) -> dict:
        """Создаёт typed extraction_requirement с Evidence/golden tests; никогда не запрашивает смыслы и не меняет parser."""
        return _ensure_recovery(session.request_extraction(requirement, summary, blocking))

    @registry_tool()
    def explain(error_code: str) -> dict:
        """Возвращает meaning и recovery для кода ошибки из каталога нормализатора."""
        spec = explain_error(error_code)
        if spec is None:
            return _with_recovery("unknown_error_code", error_code=error_code)
        return {"ok": True, "code": spec.code, "meaning": spec.meaning, "recovery": spec.recovery}

    @registry_tool(mutates=True)
    def report_capability_feedback(
        category: str,
        attempt: str,
        tool_name: str = "",
        error: str = "",
        proposed_contract: str = "",
        blocking: bool = True,
    ) -> dict:
        """Оставляет структурированный Capability Feedback вместо обхода ограничения."""
        return capability_problem(
            category=category,
            goal=session.message,
            attempt=attempt,
            tool_name=tool_name,
            error=error,
            evidence=[session.raw],
            proposed_contract=proposed_contract,
            blocking=blocking,
        )

    @registry_tool(mutates=True)
    def set_case(
        case_id: str,
        draft_id: str = "",
        reason: str = "",
        limitations: str = "",
        unused_capture_reasons: dict[str, str] | None = None,
        mp_formula: str | None = None,
    ) -> dict:
        """Заполняет слоты формы наблюдения: обоснование, ограничения и объяснения unused captures.

        draft_id — идентификатор сохранённого черновика (не state_hash!).
        Обычно оставь пустым: submit(case_id) сам привяжет черновик из сессии.
        НЕ передавай state_hash из preview_normalization / validate_draft как draft_id.
        Для каждого capture, который остаётся unused, передай непустое объяснение по-английски
        в unused_capture_reasons: {"capture_name": "reason"}.
        """
        rejected = case_argument_error(target_mode, {"mp_formula": mp_formula})
        if rejected is not None:
            return _ensure_recovery(rejected)
        _, scope_error = _scoped_case(session, case_id)
        if scope_error is not None:
            return scope_error
        return _ensure_recovery(case_service.fill_form(
            case_id,
            draft_id=draft_id or None,
            reason=reason or None,
            limitations=limitations or None,
            unused_capture_reasons=unused_capture_reasons,
            mp_formula=mp_formula,
            parser_scope=session.parser_id,
        ))

    @registry_tool()
    def case_status(case_id: str) -> dict:
        """Заполненность формы наблюдения, превью вердикта и следующий шаг."""
        _, scope_error = _scoped_case(session, case_id)
        if scope_error is not None:
            return scope_error
        return _ensure_recovery(case_service.case_status(case_id, **snapshot_kwargs(getattr(session, "parser_snapshot", None))))

    @registry_tool(mutates=True, return_direct=True)
    def submit(case_id: str) -> dict:
        """Собирает итог наблюдения: черновик берётся из сессии, вердикт выводит код, не модель."""
        case, scope_error = _scoped_case(session, case_id)
        if scope_error is not None:
            return scope_error
        assert case is not None
        status = case_service.case_status(case_id, **snapshot_kwargs(getattr(session, "parser_snapshot", None)))
        if not status["ok"]:
            return _ensure_recovery(status)

        candidate = session.candidate() if hasattr(session, "candidate") else None
        candidate_hash = candidate.content_hash() if candidate is not None else None
        current_draft_id = case["form"].get("draft_id")
        attached = case_service.pending_draft(case)
        attached_hash = attached["snapshot"].content_hash() if attached is not None else None
        owned_drafts = getattr(session, "saved_drafts", set())
        if (
            current_draft_id is not None
            and current_draft_id not in owned_drafts
            and (candidate_hash is None or attached_hash != candidate_hash)
        ):
            return _with_recovery(
                "case_draft_changed",
                case_id=case_id,
                expected_candidate_hash=attached_hash,
                actual_candidate_hash=candidate_hash,
            )

        if candidate is not None and attached_hash != candidate_hash:
            draft_id = None
            latest_draft_id = getattr(session, "latest_saved_draft_id", None)
            if latest_draft_id is not None:
                from normalization_agent.storage.drafts import get_draft
                latest = get_draft(latest_draft_id)
                if (
                    latest is not None
                    and latest["status"] == "draft"
                    and latest["snapshot"].content_hash() == candidate_hash
                ):
                    draft_id = latest_draft_id
            if draft_id is None and getattr(session, "allow_save", False):
                # A repaired candidate gets its own version-zero draft, even after a failed submit.
                from normalization_agent.storage.releases import load_active
                if candidate_hash != load_active().content_hash():
                    saved = session.save(True)
                    draft_id = saved.get("draft_id") if saved.get("ok") else None
                    if draft_id is None:
                        return _with_recovery("normalization_draft_not_created", case_id=case_id)
            if draft_id is not None and draft_id != current_draft_id:
                attached_result = case_service.attach_draft(
                    case_id,
                    draft_id,
                    expected_draft_id=current_draft_id,
                    check_draft_unchanged=True,
                )
                if not attached_result["ok"]:
                    return _ensure_recovery(attached_result)
                status = case_service.case_status(case_id, **snapshot_kwargs(getattr(session, "parser_snapshot", None)))
        if status["outstanding"]:
            return _with_recovery(
                "case_form_incomplete",
                case_id=case_id,
                outstanding=status["outstanding"],
            )
        final_case = case_service.get_case(case_id)
        if final_case is None:
            return _with_recovery("case_not_found", case_id=case_id)
        attached = case_service.pending_draft(final_case)
        if (
            candidate is not None and attached is not None
            and candidate.content_hash() != attached["snapshot"].content_hash()
        ):
            return _with_recovery(
                "case_draft_changed",
                case_id=case_id,
                expected_candidate_hash=attached["snapshot"].content_hash(),
                actual_candidate_hash=candidate.content_hash(),
            )
        effective_candidate = attached["snapshot"] if attached is not None else candidate
        if hasattr(session, "validate") and effective_candidate is not None:
            validation = getattr(session, "last_full_validation", None)
            if validation is None or validation.get("state_hash") != effective_candidate.content_hash():
                validation = session.validate()
            if not validation.get("ok"):
                return _with_recovery(
                    validation.get("error") or "normalization_validation_failed",
                    case_id=case_id,
                    issues=validation.get("issues", []),
                    missing_capabilities=validation.get("missing_capabilities", []),
                )
        if hasattr(session, "preview"):
            observed = session.preview(session.raw, final_case["context"])
            if not observed.get("ok"):
                return _with_recovery(
                    "normalization_validation_failed", case_id=case_id, preview_errors=observed.get("errors", []),
                )
            reasons = final_case["form"].get("unused_capture_reasons") or {}
            missing = sorted(
                name for name in (observed.get("unused_captures") or {})
                if not str(reasons.get(name, "")).strip()
            )
            if missing:
                rejected = _with_recovery(
                    "case_form_incomplete", case_id=case_id, missing_reasons=missing,
                )
                rejected["recovery"] = (
                    "Call set_case(case_id=..., unused_capture_reasons={capture_name: 'non-empty English reason'}) "
                    "with one entry for every missing_reasons item, then retry submit. "
                    "Capture names are not standalone set_case arguments."
                )
                return rejected
        submitted = case_service.mark_submitted(
            case_id,
            case_service.build_result(final_case, candidate=candidate, **snapshot_kwargs(getattr(session, "parser_snapshot", None))),
            expected_draft_id=final_case["form"].get("draft_id"),
            check_draft_unchanged=True,
        )
        if submitted.get("ok") and effective_candidate is not None:
            submitted["candidate_hash"] = effective_candidate.content_hash()
        return _ensure_recovery(submitted)

    case_function = set_case.func
    assert case_function is not None
    case_description = set_case.description
    if target_mode == "native":
        case_description = (
            "Fill Native case reason, limitations and unused-capture reasons; pass every unused capture in one "
            "unused_capture_reasons={capture_name: non-empty English reason} object, never as standalone kwargs; "
            "then call submit."
        )
    elif target_mode == "mp":
        case_description = (
            "Fill Native case fields and optional MP formula.xp; pass unused captures only inside "
            "unused_capture_reasons={capture_name: reason}, never as standalone kwargs; then call submit."
        )
    set_case = RegistryTool.from_function(
        case_function,
        name="set_case",
        description=case_description,
        args_schema=case_tool_schema(set_case.args_schema, target_mode),
        mutates=True,
    )

    @registry_tool()
    def search_mp_siem_reference(query: str, limit: int = 8, snippet_chars: int = 500) -> dict:
        """Searches official MP docs: exact AND terms first, then a ranked OR fallback."""
        return get_reference_search(
            embedding_client=embedding_client(),
            embedding_model=model_name(),
        ).search(query, limit=limit, snippet_chars=snippet_chars)

    @registry_tool()
    def get_mp_siem_reference_page(page: str, offset: int = 0, limit_chars: int = 6000) -> dict:
        """Reads one official reference page with exact offsets and pagination metadata."""
        return get_reference_search().get_page(page, offset=offset, limit_chars=limit_chars)

    @registry_tool()
    def validate_mp_formula(formula: str, evidence: list[MpEvidenceCase]) -> dict:
        """Builds/replays XP; on failure use exact rcc diagnostics, never blind formula bisection."""
        report = get_mp_siem_sdk().validate(formula, evidence, config_from_env())
        return report.model_dump(mode="json")

    @registry_tool()
    def get_mp_parser_formula() -> dict:
        """Read the exact Parser-owned formula revision for Normalization-owned composition."""
        formula_sha256 = getattr(getattr(session, "target_parser", None), "formula_sha256", "")
        if not formula_sha256:
            return _with_recovery("mp_parser_formula_mismatch", parser_id=session.parser_id)
        return _ensure_recovery(get_parser_formula(session.parser_id, formula_sha256))

    @registry_tool()
    def search_mp_formula_cases(parser_id: str = "", family: str = "", limit: int = 3) -> dict:
        """Find bounded same-profile submitted formula candidates before designing a new one."""
        return mp_cases.search_mp_cases(parser_id=parser_id, family=family, limit=limit)

    @registry_tool()
    def get_mp_formula_case(case_id: str, parser_id: str = "", family: str = "") -> dict:
        """Read one scoped formula candidate; every reuse still needs fresh official replay."""
        return mp_cases.get_mp_case(case_id, parser_id=parser_id, family=family)

    if target_mode == "native":
        upsert_definitions = RegistryTool.from_function(
            upsert_definitions.func,
            name="upsert_definitions",
            description=upsert_definitions.description,
            args_schema=native_profile_tool_schema(upsert_definitions.args_schema),
            mutates=True,
        )
        upsert_profile = RegistryTool.from_function(
            upsert_profile.func,
            name="upsert_profile",
            description=upsert_profile.description,
            args_schema=native_profile_tool_schema(upsert_profile.args_schema),
            mutates=True,
        )

    tools = [
        inspect_parser,
        execute_parser,
        search_fields,
        search_components,
        inspect_definition,
        search_lookups,
        search_transforms,
        list_transform_implementations,
        search_profiles,
        search_research,
        web_search,
        upsert_definitions,
        upsert_component,
        upsert_field,
        upsert_lookup,
        upsert_transform,
        upsert_profile,
        upsert_mapping,
        preview_normalization,
        validate_draft,
        request_extraction,
        explain,
        report_capability_feedback,
    ]
    if target_mode == "mp":
        tools.extend([
            search_mp_siem_reference,
            get_mp_siem_reference_page,
            search_mp_formula_cases,
            get_mp_formula_case,
            get_mp_parser_formula,
            validate_mp_formula,
        ])
    if include_case_tools:
        tools.extend([set_case, case_status, submit])
    return tools
