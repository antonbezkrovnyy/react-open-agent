"""Factory research tools; no save or publish capability is exposed to the model."""

from typing import Annotated, Literal

from normalization_agent.domain.models.registry import FieldType
from pydantic import Field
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


FACTORY_TOOL_EXAMPLES = {
    "upsert_factory_module": {
        "definition": {
            "name": "account_subject_v1",
            "description": "Account actor that performed the observed action",
            "aliases": [],
            "fields": [{
                "name": "subject_name",
                "type": "string",
                "description": "Name of the account that performed the action",
                "consumer": "Find events initiated by a particular account",
            }],
            "applicability": {
                "parser_ids": [],
                "families": [],
                "all_of": [{"field": "actor_user", "present": True}],
                "none_of": [],
            },
            "mappings": [{
                "target": "subject_name",
                "source_kind": "normalized_field",
                "source": "actor_user",
            }],
            "expected_values": {"subject_name": "alice"},
            "negative_reason": "The observation has no actor_user, so no account actor is proven",
        },
        "reuse_review": {
            "name": "account_subject_v1",
            "considered": ["origin_v1"],
            "reason": "origin_v1 stores observer facts and cannot represent the acting account",
        },
    },
    "upsert_factory_event_type": {
        "definition": {
            "value": "resource_deleted",
            "description": "A resource was deleted by an account",
            "aliases": [],
            "module_refs": ["origin_v1", "account_subject_v1"],
        },
        "reuse_review": {
            "value": "resource_deleted",
            "considered": ["resource_updated"],
            "reason": "The observed action is deletion, not an update",
        },
    },
    "upsert_factory_mapping": {
        "definition": {
            "parser_id": "vendor.event",
            "normalization_release": 1,
            "mappings": [
                {"target": "event_type", "source_kind": "constant", "constant": "resource_deleted"},
                {"target": "event_timestamp", "source_kind": "normalized_field", "source": "event_time"},
                {"target": "event_severity", "source_kind": "normalized_field", "source": "severity_label"},
                {"target": "message", "source_kind": "normalized_field", "source": "event_name"},
            ],
            "expected_core": {
                "record_id": "123e4567-e89b-12d3-a456-426655440000",
                "tenant_id": "tenant-a",
                "schema_version": 2,
                "received_timestamp": "2026-01-01T00:00:00Z",
                "raw_reference": "archive://records/1",
                "event_timestamp": "2026-01-01T00:00:00Z",
                "event_type": ["resource_deleted"],
                "event_modules": ["origin_v1"],
                "event_severity": "info",
                "message": "Resource deleted",
            },
            "expected_modules": {"origin_v1": {"observer_host": "192.0.2.1"}},
        },
    },
}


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
                input=session.record.observation,
                reason=edit.negative_reason,
            )],
        )

    def mapping_definition(edit: FactoryMappingEdit) -> FactoryMappingDefinition:
        parser = session.record.observation.parser
        return FactoryMappingDefinition(
            parser_id=parser.parser_id if edit.parser_id is None else edit.parser_id,
            normalization_release=(
                parser.normalization_release if edit.normalization_release is None else edit.normalization_release
            ),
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
    def get_factory_candidate(detail: Literal["compact", "full"] = "compact") -> dict:
        """Read the local candidate; compact omits stored evidence, while full is for targeted audits only."""
        candidate = session.candidate()
        if candidate is None:
            return {
                "ok": True,
                "candidate": None,
                "detail": detail,
                "required": "origin_v1",
                "note": "Create model-authored origin_v1 before event types, Core mappings or other modules.",
            }
        exclude = {
            "modules": {"__all__": {"positive_evidence", "negative_evidence"}},
            "mappings": {"__all__": {"evidence"}},
        }
        payload = candidate.model_dump(mode="json", exclude=exclude)
        if detail == "full":
            payload["mappings"] = [
                mapping.model_dump(mode="json")
                for mapping in candidate.mappings
                if mapping.parser_id == session.parser_id
            ]
        return {
            "ok": True,
            "candidate": payload,
            "detail": detail,
            "note": "Compact omits stored evidence; full scopes mapping evidence to the current parser only.",
        }

    @registry_tool(mutates=True, recovery_example=FACTORY_TOOL_EXAMPLES["upsert_factory_event_type"])
    def upsert_factory_event_type(definition: FactoryEventType, reuse_review: FactoryReuseReview | None = None) -> dict:
        """Add or evolve one canonical event type and module_refs with reuse-first review."""
        return session.workbench.upsert_event_type(definition, reuse_review=reuse_review)

    @registry_tool(mutates=True, recovery_example=FACTORY_TOOL_EXAMPLES["upsert_factory_module"])
    def upsert_factory_module(definition: FactoryModuleEdit, reuse_review: FactoryModuleReuseReview | None = None) -> dict:
        """Add a reusable module; conditions use normalized fields, parser/family scopes use parser_ids/families."""
        return session.workbench.upsert_module(module_definition(definition), reuse_review=reuse_review)

    @registry_tool(mutates=True, recovery_example=FACTORY_TOOL_EXAMPLES["upsert_factory_mapping"])
    def upsert_factory_mapping(definition: FactoryMappingEdit) -> dict:
        """Add Core rules and expected outputs; controller attaches the current record as exact evidence."""
        return session.workbench.upsert_mapping(mapping_definition(definition))

    @registry_tool()
    def preview_factory() -> dict:
        """Replay the current candidate on the exact typed observation and return complete result/errors."""
        result = session.preview()
        errors = result.get("errors") or []
        if result.get("ok") is False and errors and isinstance(errors[0], str):
            recovery = _recovery(errors[0])
            return {**result, **recovery}
        return result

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
        expected_value: object | None = None,
        allowed_values: Annotated[
            list[object] | None,
            Field(description="Complete closed domain to declare on the normalized field; null means no domain declaration"),
        ] = None,
    ) -> dict:
        """Request exact capture semantics, an optional canonical projection or a complete closed domain."""
        return session.request_semantic_input(
            semantic_capability,
            expected_type,
            capture_name,
            expected_value,
            allowed_values,
        )

    @registry_tool()
    def cancel_factory_semantic_input(semantic_capability: str) -> dict:
        """Cancel a wrong queued request before durable creation; do not replace it with synonym capabilities."""
        return session.cancel_semantic_input(semantic_capability)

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
        cancel_factory_semantic_input,
        report_factory_feedback,
    ]
