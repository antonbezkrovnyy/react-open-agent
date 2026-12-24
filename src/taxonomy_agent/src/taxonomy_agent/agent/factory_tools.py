"""Factory research tools; no save or publish capability is exposed to the model."""

from typing import Literal

from normalization_agent.domain.models.registry import FieldType
from taxonomy_agent.agent.factory_session import FactorySession
from taxonomy_agent.agent.tools import registry_tool
from taxonomy_agent.domain import explain_error
from taxonomy_agent.domain.models.factory import (
    FactoryEventType,
    FactoryMappingDefinition,
    FactoryMappingEvidence,
    FactoryModuleDefinition,
    FactoryModuleReuseReview,
    FactoryNegativeModuleEvidence,
    FactoryPositiveModuleEvidence,
    FactoryReuseReview,
)
from taxonomy_agent.domain.models.factory_research import FactoryMappingEdit, FactoryModuleEdit
from taxonomy_agent.domain.models.tool_results import ToolResult
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_cases import FactoryCaseService


def _recovery(code: str, **extra) -> dict:
    spec = explain_error(code)
    result = {"ok": False, "error": code, **extra}
    if spec is not None:
        result.update({"meaning": spec.meaning, "recovery": spec.recovery})
    return result


def _validated(result: dict) -> dict:
    return ToolResult.model_validate(result).model_dump(mode="json")


def build_factory_tools(session: FactorySession, service: RuntimeNativeTaxonomy) -> list:
    """Build only observation, registry, validation, feedback and case-form tools."""
    cases = FactoryCaseService(service)

    def module_definition(edit: FactoryModuleEdit) -> FactoryModuleDefinition:
        return FactoryModuleDefinition(
            name=edit.name,
            description=edit.description,
            aliases=edit.aliases,
            fields=edit.fields,
            applicability=edit.applicability,
            mappings=edit.mappings,
            positive_evidence=[FactoryPositiveModuleEvidence(
                input=session.record.observation,
                expected_values=edit.expected_values,
            )],
            negative_evidence=[FactoryNegativeModuleEvidence(
                input=edit.negative_input or session.record.observation,
                reason=edit.negative_reason,
            )],
        )

    def mapping_definition(edit: FactoryMappingEdit) -> FactoryMappingDefinition:
        return FactoryMappingDefinition(
            parser_id=edit.parser_id,
            normalization_release=edit.normalization_release,
            mappings=edit.mappings,
            unused_normalized_reasons=edit.unused_normalized_reasons,
            evidence=[FactoryMappingEvidence(
                input=session.record,
                expected_core=edit.expected_core,
                expected_modules=edit.expected_modules,
            )],
        )

    @registry_tool()
    def inspect_factory_observation(detail: Literal["compact", "full"] = "compact") -> dict:
        """Inspect normalized evidence and trusted metadata; RAW is shown only with detail='full'."""
        record = session.record
        normalized = [{
            "name": item.name,
            "type": item.type,
            "description": item.description,
            "value": item.value,
            "lineage": item.lineage.model_dump(mode="json"),
        } for item in record.observation.normalized]
        observation = {
            "parser": record.observation.parser.model_dump(mode="json"),
            "event_description": record.observation.event_description,
            "normalized": normalized,
            "unused_captures": [item.model_dump(mode="json") for item in record.observation.unused_captures],
            "context": record.observation.context.model_dump(mode="json"),
        }
        if detail == "full":
            observation["raw_evidence"] = record.observation.raw_evidence
            observation["record"] = record.model_dump(mode="json")
        return {"ok": True, "observation": observation, "note": "Mapping sources must be normalized fields or constants."}

    @registry_tool()
    def search_factory_registry(query: str = "", limit: int = 5) -> dict:
        """Reuse-first search over event types, modules and mappings in the current candidate."""
        if type(limit) is not int or not 1 <= limit <= 20:
            return _recovery("invalid_search_limit", limit=limit)
        return session.workbench.search(query, limit=limit)

    @registry_tool()
    def get_factory_candidate() -> dict:
        """Read the complete local candidate; an empty registry requires model-authored origin_v1 first."""
        candidate = session.candidate()
        if candidate is None:
            return {
                "ok": True,
                "candidate": None,
                "required": "origin_v1",
                "note": "Create model-authored origin_v1 before event types, Core mappings or other modules.",
            }
        return {"ok": True, "candidate": candidate.model_dump(mode="json")}

    @registry_tool(mutates=True)
    def upsert_factory_event_type(definition: dict, reuse_review: dict | None = None) -> dict:
        """Add or evolve one canonical event type and module_refs with reuse-first review."""
        review = None if reuse_review is None else FactoryReuseReview.model_validate(reuse_review)
        return session.workbench.upsert_event_type(
            FactoryEventType.model_validate(definition),
            reuse_review=review,
        )

    @registry_tool(mutates=True)
    def upsert_factory_module(definition: dict, reuse_review: dict | None = None) -> dict:
        """Add a reusable module; conditions use normalized fields, parser/family scopes use parser_ids/families."""
        edit = FactoryModuleEdit.model_validate(definition)
        review = None if reuse_review is None else FactoryModuleReuseReview.model_validate(reuse_review)
        return session.workbench.upsert_module(module_definition(edit), reuse_review=review)

    @registry_tool(mutates=True)
    def upsert_factory_mapping(definition: dict) -> dict:
        """Add Core rules and expected outputs; controller attaches the current record as exact evidence."""
        edit = FactoryMappingEdit.model_validate(definition)
        return session.workbench.upsert_mapping(mapping_definition(edit))

    @registry_tool()
    def preview_factory() -> dict:
        """Replay the current candidate on the exact typed observation and return complete result/errors."""
        return session.preview()

    @registry_tool()
    def validate_factory(detail: Literal["summary", "full"] = "summary") -> dict:
        """Validate all registry definitions, evidence and preview; never save or publish."""
        report = session.validate()
        if detail == "full" or len(report.get("issues", [])) <= 10:
            return {**report, "detail": detail}
        return {
            **report,
            "issues": report["issues"][:10],
            "issues_total": len(report["issues"]),
            "issues_truncated": len(report["issues"]) - 10,
            "detail": "summary",
            "full_detail": "Repeat validate_factory with detail='full' for every issue.",
        }

    @registry_tool()
    def set_factory_case(reason: str | None = None, limitations: str | None = None) -> dict:
        """Set semantic reason and optional limitations; blocked outcomes require a concrete limitation."""
        return cases.fill_form(session.case_id, parser_id=session.parser_id, reason=reason, limitations=limitations)

    @registry_tool()
    def factory_case_status() -> dict:
        """Return outstanding case-form work and a code-derived verdict preview."""
        return cases.case_status(session.case_id, candidate=session.candidate())

    @registry_tool()
    def submit_factory_case() -> dict:
        """Submit once after the latest successful validation; publication remains a later controller action."""
        candidate = session.candidate()
        if candidate is None:
            return _recovery("factory_required_module_missing:origin_v1")
        validation = session.workbench.last_full_validation
        if validation is None or validation.get("state_hash") != session.candidate_hash():
            return _recovery("factory_case_validation_required")
        return cases.submit(
            session.case_id,
            candidate=candidate,
            validation=validation,
            preview=session.preview(),
        )

    @registry_tool()
    def request_factory_semantic_input(
        semantic_capability: str,
        expected_type: FieldType,
        capture_name: str,
    ) -> dict:
        """Request one typed capability through the shared Exchange using only an exact unused capture."""
        return session.request_semantic_input(semantic_capability, expected_type, capture_name)

    @registry_tool()
    def report_factory_feedback(
        category: str,
        attempt: str,
        tool_name: str = "",
        error: str = "",
        proposed_contract: str = "",
        blocking: bool = True,
    ) -> dict:
        """Record concrete capability evidence without inventing a registry fix or closing the feedback."""
        return session.report(
            category,
            attempt,
            tool_name=tool_name,
            error=error,
            proposed_contract=proposed_contract,
            blocking=blocking,
        )

    return [
        inspect_factory_observation,
        search_factory_registry,
        get_factory_candidate,
        upsert_factory_event_type,
        upsert_factory_module,
        upsert_factory_mapping,
        preview_factory,
        validate_factory,
        set_factory_case,
        factory_case_status,
        submit_factory_case,
        request_factory_semantic_input,
        report_factory_feedback,
    ]
