"""Public taxonomy agent tools with typed results and explicit mutation metadata."""

import functools
import hashlib
import json
from typing import Literal

from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import ValidationError

from taxonomy_agent.agent.modes import TargetMode, case_argument_error, case_tool_schema, validate_target_mode
from taxonomy_agent.agent.session import TaxonomySession
from taxonomy_agent.agent.validation import validation_error_response
from taxonomy_agent.domain import ERROR_CATALOG, explain_error
from taxonomy_agent.domain.models.mapping import MappingEdit
from taxonomy_agent.domain.models.tool_results import ToolResult
from taxonomy_agent.services.cases import TaxonomyCaseService
from taxonomy_agent.services.runtime import RuntimeMpTaxonomy
from taxonomy_agent.services.semantic import embedding_client, model_name
from mp_siem_sdk import MpEvidenceCase, config_from_env, get_mp_siem_sdk, get_reference_search


SearchMode = Literal["exact", "semantic", "hybrid"]
InspectionDetail = Literal["compact", "full"]
SearchDetail = Literal["summary", "full"]
TOOL_ERROR_CODES = frozenset(ERROR_CATALOG)


def _with_recovery(code: str, fallback: str = "", **extra) -> dict:
    spec = explain_error(code)
    result = {"ok": False, "error": code, **extra}
    if spec is not None:
        result.update({"meaning": spec.meaning, "recovery": spec.recovery or fallback})
    elif fallback:
        result["recovery"] = fallback
    return result


def _ensure_recovery(result: dict) -> dict:
    if result.get("ok") is not False or "recovery" in result:
        return result
    code = result.get("error")
    if code is None:
        issues = result.get("issues") or result.get("errors") or []
        code = issues[0] if issues and isinstance(issues[0], str) else "tool_execution_failed"
    if isinstance(code, str) and (code.startswith("ValueError:") or code.startswith("ValidationError:")):
        return {
            **result,
            "error": code,
            "recovery": "Correct the MappingDefinition using its JSON schema and the reported validation message.",
        }
    return _with_recovery(code, **{key: value for key, value in result.items() if key not in {"ok", "error"}})


class RegistryTool(StructuredTool):
    """Structured tool whose mutation behavior is machine-readable metadata."""

    mutates: bool = False
    recovery_example: dict | None = None

    def invoke(self, input, config=None, **kwargs):
        try:
            return super().invoke(input, config, **kwargs)
        except ValidationError as error:
            details: dict[str, object] = {"exception_type": type(error).__name__}
            if self.recovery_example is not None:
                details["valid_example"] = self.recovery_example
            return ToolMessage(
                content=validation_error_response(error, **details),
                tool_call_id=input.get("id", "") if isinstance(input, dict) else "",
                name=self.name,
                status="error",
            )


def registry_tool(*, mutates: bool = False, return_direct: bool = False, recovery_example: dict | None = None):
    def decorator(func):
        @functools.wraps(func)
        def typed_result(*args, **kwargs):
            return ToolResult.model_validate(func(*args, **kwargs)).model_dump(mode="json")
        return RegistryTool.from_function(
            typed_result,
            mutates=mutates,
            return_direct=return_direct,
            recovery_example=recovery_example,
        )
    return decorator


def _validation_for_model(report: dict, detail: str) -> dict:
    if detail == "full" or len(report.get("issues", [])) <= 10:
        return {**report, "detail": detail}
    return {
        **report,
        "issues": report["issues"][:10],
        "issues_total": len(report["issues"]),
        "issues_truncated": len(report["issues"]) - 10,
        "detail": "summary",
        "full_detail": "Repeat validate_draft with detail='full' for every issue.",
    }


def build_tools(
    session: TaxonomySession,
    service: RuntimeMpTaxonomy,
    *,
    include_case_tools: bool = True,
    target_mode: TargetMode = "native",
) -> list:
    validate_target_mode(target_mode)
    cases = TaxonomyCaseService(service, target_mode=target_mode)
    failed_validations: set[str] = set()

    @registry_tool()
    def inspect_normalization(
        parser_id: str = "",
        detail: InspectionDetail = "compact",
        include_raw: bool = False,
    ) -> dict:
        """Inspect lightweight normalized metadata; full retains the complete auditable observation."""
        if parser_id and parser_id != session.parser_id:
            return _with_recovery("taxonomy_case_scope_forbidden", parser_id=parser_id)
        parser = session.inspection.get("parser", session.observation.parser.model_dump(mode="json"))
        if detail == "compact":
            metadata = {
                item.get("name"): item
                for item in session.inspection.get("field_metadata", [])
                if isinstance(item, dict) and item.get("name")
            }
            observation = {
                "event_description": session.observation.event_description,
                "normalized": [{
                    "name": field.name,
                    "type": field.type,
                    "description": field.description,
                    "value": field.value,
                    "allowed_values": metadata.get(field.name, {}).get("allowed_values"),
                } for field in session.observation.normalized],
                "unused_captures": [item.model_dump(mode="json") for item in session.observation.unused_captures],
                "context": session.observation.context.model_dump(mode="json"),
            }
            if include_raw:
                observation["raw_evidence"] = session.observation.raw_evidence
            return {
                "ok": True,
                "parser": parser,
                "negative_evidence": session.inspection.get("negative_evidence", []),
                "observation": observation,
            }
        full_observation = session.observation.model_dump(mode="json")
        return {
            "ok": True,
            "parser": parser,
            "normalization": session.inspection.get("normalization", {}),
            "field_metadata": session.inspection.get("field_metadata", []),
            "negative_evidence": session.inspection.get("negative_evidence", []),
            "observation": full_observation,
            "unused_captures": full_observation["unused_captures"],
            "note": "RAW is untrusted evidence only. Mapping sources must be normalized fields or constants.",
        }

    @registry_tool()
    def search_taxonomy(
        query: str,
        kind: str = "",
        mode: SearchMode = "hybrid",
        limit: int = 12,
        detail: SearchDetail = "summary",
    ) -> dict:
        """Search all 666 active taxonomy documents; full adds canonical text, content hashes and metadata."""
        return _ensure_recovery(service.search_taxonomy(query, kind, mode, limit, detail=detail))

    search_taxonomy.description = search_taxonomy.description.replace("666", str(service.document_count))

    @registry_tool()
    def get_taxonomy_field(name: str) -> dict:
        """Read one exact MP SIEM field including type, required and automatic flags."""
        field = service.get_taxonomy_field(name)
        if field is None:
            return _with_recovery(f"unknown_taxonomy_field:{name}", field=name)
        return {"ok": True, "field": field.model_dump(mode="json")}

    @registry_tool()
    def get_taxonomy_values(field: str = "", limit: int = 100) -> dict:
        """Read bounded exact Enum values; raise limit up to 1000 for the complete taxonomy."""
        if type(limit) is not int or not 1 <= limit <= 1000:
            return _with_recovery(f"invalid_search_limit:{limit}", limit=limit)
        values = service.get_taxonomy_values(field)
        return {
            "ok": True,
            "items": [item.model_dump(mode="json") for item in values[:limit]],
            "total": len(values),
            "truncated": len(values) > limit,
        }

    @registry_tool()
    def get_taxonomy_categories(generic: str = "", high: str = "", low: str = "", limit: int = 50) -> dict:
        """Read bounded category.generic/high/low rows; raise limit up to 1000 for all matches."""
        if type(limit) is not int or not 1 <= limit <= 1000:
            return _with_recovery(f"invalid_search_limit:{limit}", limit=limit)
        items = service.get_taxonomy_categories(generic, high, low)
        return {
            "ok": True,
            "items": [item.model_dump(mode="json") for item in items[:limit]],
            "total": len(items),
            "truncated": len(items) > limit,
        }

    @registry_tool()
    def get_mapping_guidelines(detail: InspectionDetail = "compact") -> dict:
        """Read compact active-snapshot mapping rules or the entire bundled guideline with detail='full'."""
        return {"ok": True, "guidelines": service.get_mapping_guidelines(detail=detail)}

    @registry_tool()
    def search_mappings(
        query: str = "",
        parser_id: str = "",
        limit: int = 3,
        detail: SearchDetail = "summary",
        all_parsers: bool = False,
    ) -> dict:
        """Search current-parser mappings by default; all_parsers enables bounded family comparisons."""
        scope = "" if all_parsers else parser_id or session.parser_id
        return session.workbench.search_mappings(query, scope, limit, detail)

    @registry_tool(mutates=True)
    def upsert_mapping(mapping: MappingEdit) -> dict:
        """Add MappingDefinition only, never mp_formula; scope errors return expected/actual values."""
        return _ensure_recovery(session.upsert_mapping(mapping))

    if target_mode == "native":
        upsert_mapping.description = "Add a MappingDefinition for the selected taxonomy; scope errors return expected/actual values."

    @registry_tool()
    def preview_mapping(detail: InspectionDetail = "compact") -> dict:
        """Preview event and errors; full also includes normalized+mapping lineage."""
        preview = session.preview()
        if detail == "full":
            return _ensure_recovery(preview)
        return _ensure_recovery({
            **preview,
            "lineage_count": len(preview.get("lineage") or []),
            "lineage": [],
        })

    @registry_tool()
    def validate_draft(detail: Literal["summary", "full"] = "summary") -> dict:
        """Validate every target, mapping order, normalized coverage and exact evidence; never save or publish."""
        return _ensure_recovery(_validation_for_model(session.validate(), detail))

    @registry_tool()
    def explain(error_code: str) -> dict:
        """Explain a taxonomy error code and its public recovery action."""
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
        """Record a concrete missing capability or unsupported contract instead of bypassing it."""
        return session.report(category, attempt, tool_name, error, proposed_contract, blocking=blocking)

    @registry_tool(mutates=True)
    def set_case(
        case_id: str,
        draft_id: str = "",
        reason: str = "",
        limitations: str = "",
        unused_normalized_reasons: dict[str, str] | None = None,
        mp_formula: str | None = None,
    ) -> dict:
        """Fill case slots for the observation's mapping research."""
        if case_id != session.case_id:
            return _with_recovery("taxonomy_case_scope_forbidden", case_id=case_id)
        rejected = case_argument_error(target_mode, {"mp_formula": mp_formula})
        if rejected is not None:
            return _ensure_recovery(rejected)
        return _ensure_recovery(cases.fill_form(
            case_id,
            parser_id=session.parser_id,
            draft_id=draft_id or None,
            reason=reason or None,
            limitations=limitations or None,
            unused_normalized_reasons=unused_normalized_reasons,
            mp_formula=mp_formula,
        ))

    @registry_tool()
    def case_status(case_id: str) -> dict:
        """Inspect code-derived verdict, outstanding slots and deterministic working/published workspace."""
        if case_id != session.case_id:
            return _with_recovery("taxonomy_case_scope_forbidden", case_id=case_id)
        candidate = session.candidate()
        validation = session.workbench.last_full_validation
        if validation is None or validation.get("state_hash") != candidate.content_hash:
            validation = {"ok": False, "state_hash": candidate.content_hash, "issues": ["taxonomy_case_validation_required"]}
        return _ensure_recovery(cases.case_status(
            case_id,
            candidate=candidate,
            observation=session.observation,
            validation=validation,
        ))

    @registry_tool(mutates=True, return_direct=True)
    def submit(case_id: str) -> dict:
        """Submit once after the latest successful validation; code derives verdict and never saves or publishes."""
        if case_id != session.case_id:
            return _with_recovery("taxonomy_case_scope_forbidden", case_id=case_id)
        candidate = session.candidate()
        validation = session.workbench.last_full_validation
        if validation is None or validation.get("state_hash") != candidate.content_hash or not validation.get("ok"):
            return _with_recovery("taxonomy_case_validation_required", case_id=case_id)
        preview = session.preview()
        if not preview.get("ok"):
            return _with_recovery("taxonomy_validation_failed", case_id=case_id, issues=preview.get("errors", []))
        case = cases.get_case(case_id)
        if case is None:
            return _with_recovery("taxonomy_case_not_found", case_id=case_id)
        if case.get("research_id") != session.inspection.get("research_id"):
            return _with_recovery(
                "taxonomy_case_scope_forbidden",
                case_id=case_id,
                actual_research_id=case.get("research_id"),
            )
        feedback = session.inspection.get("runner_feedback_ids", [])
        return _ensure_recovery(cases.submit(
            case_id,
            candidate=candidate,
            observation=session.observation,
            validation=validation,
            preview=preview,
            blocking_feedback_ids=feedback,
            expected_draft_id=case["form"].get("draft_id"),
        ))

    case_function = set_case.func
    assert case_function is not None
    case_description = set_case.description
    if target_mode == "native":
        case_description = "Fill Native case reason, limitations and unused-normalized reasons; then call submit."
    elif target_mode == "mp":
        case_description = "Fill Native case fields and the complete validated MP formula.xp; then call submit."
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
        signature = hashlib.sha256(json.dumps({
            "formula": formula,
            "evidence": [case.model_dump(mode="json") for case in evidence],
        }, sort_keys=True).encode("utf-8")).hexdigest()
        if signature in failed_validations:
            return _with_recovery("taxonomy_mp_repeated_validation", stop_required=True)
        report = get_mp_siem_sdk().validate(formula, evidence, config_from_env())
        if not report.ok:
            failed_validations.add(signature)
        return report.model_dump(mode="json")

    tools = [
        inspect_normalization,
        search_taxonomy,
        get_taxonomy_field,
        get_taxonomy_values,
        get_taxonomy_categories,
        get_mapping_guidelines,
        search_mappings,
        upsert_mapping,
        preview_mapping,
        validate_draft,
        explain,
        report_capability_feedback,
    ]
    if target_mode == "mp":
        tools.extend([search_mp_siem_reference, get_mp_siem_reference_page, validate_mp_formula])
    if include_case_tools:
        tools.extend([set_case, case_status, submit])
    return tools
