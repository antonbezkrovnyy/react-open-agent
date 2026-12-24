"""Agent-local Factory session; intentionally exposes no save or publish operation."""

from normalization_agent.domain.models.registry import FieldType
from normalization_agent.domain.models.transformations import SemanticCapability, SemanticExample, TransformationContract
from parser_agent.domain.models.primitives import PARSER_ID
from taxonomy_agent.domain.models.factory import FactoryInput, FactorySnapshot
from taxonomy_agent.services.factory_workbench import FactoryWorkbench
from taxonomy_agent.services.research import capability_problem


class FactorySession:
    """Bind one typed FactoryInput, local candidate and per-run feedback identity."""

    def __init__(
        self,
        message: str,
        record: FactoryInput,
        base: FactorySnapshot | None,
        *,
        run_id: str,
        case_id: str,
    ) -> None:
        self.message = message
        self.record = record
        self.base = base
        self.run_id = run_id
        self.case_id = case_id
        self.workbench = FactoryWorkbench(base, record)
        self.semantic_capabilities: list[SemanticCapability] = []

    @property
    def parser_id(self) -> str:
        return self.record.observation.parser.parser_id

    @property
    def raw(self) -> str:
        return self.record.observation.raw_evidence

    def candidate(self) -> FactorySnapshot | None:
        return self.workbench.candidate()

    def candidate_hash(self) -> str:
        return self.workbench.candidate_hash()

    def preview(self) -> dict:
        return self.workbench.preview()

    def validate(self) -> dict:
        return self.workbench.validate()

    def request_semantic_input(
        self,
        semantic_capability: str,
        expected_type: FieldType,
        capture_name: str,
        expected_value: object | None = None,
        allowed_values: list[object] | None = None,
    ) -> dict:
        """Queue a typed request backed by exact unused-capture or normalized-lineage evidence."""
        capability_name = semantic_capability.strip()
        if PARSER_ID.fullmatch(capability_name) is None:
            return {"ok": False, "error": "factory_semantic_capability_invalid", "capability": semantic_capability}
        pointer = capture_name if capture_name.startswith("$") else f"$.{capture_name}"
        capture_key = capture_name.removeprefix("$.")
        capture = next((item for item in self.record.observation.unused_captures if item.name == capture_key), None)
        if capture is not None:
            capture_value = capture.value
            normalized_value = capture.value
        else:
            normalized_matches = [
                item
                for item in self.record.observation.normalized
                if pointer in item.lineage.source_values
            ]
            source_values = [item.lineage.source_values[pointer] for item in normalized_matches]
            if not source_values:
                return {"ok": False, "error": "taxonomy_semantic_input_not_proven", "capture": capture_name}
            capture_value = source_values[0]
            if any(type(value) is not type(capture_value) or value != capture_value for value in source_values[1:]):
                return {"ok": False, "error": "taxonomy_semantic_input_not_proven", "capture": capture_name}
            normalized_value = normalized_matches[0].value
            if expected_value is None:
                typed_matches = [item for item in normalized_matches if item.type == expected_type]
                if not typed_matches:
                    return {"ok": False, "error": "taxonomy_semantic_input_not_proven", "capture": capture_name}
                normalized_value = typed_matches[0].value
                if any(
                    type(item.value) is not type(normalized_value) or item.value != normalized_value
                    for item in typed_matches[1:]
                ):
                    return {
                        "ok": False,
                        "error": "taxonomy_semantic_input_not_proven",
                        "capture": capture_name,
                        "recovery": "Provide expected_value explicitly to select the intended canonical projection.",
                    }
        capability = SemanticCapability(
            semantic_capability=capability_name,
            expected_contract=TransformationContract(
                type=expected_type,
                source_capture=pointer,
                allowed_values=allowed_values,
            ),
            evidence=[SemanticExample(
                raw=self.raw,
                value=normalized_value if expected_value is None else expected_value,
                source_value=capture_value,
                context=self.record.observation.context,
            )],
        )
        existing = next(
            (item for item in self.semantic_capabilities if item.semantic_capability == capability.semantic_capability),
            None,
        )
        if existing is not None and existing != capability:
            return {"ok": False, "error": "requirement_conflict", "capability": capability.semantic_capability}
        equivalent = next(
            (
                item
                for item in self.semantic_capabilities
                if item.semantic_capability != capability.semantic_capability
                and item.expected_contract == capability.expected_contract
                and item.evidence == capability.evidence
            ),
            None,
        )
        if equivalent is not None:
            return {
                "ok": False,
                "error": "requirement_conflict",
                "capability": capability.semantic_capability,
                "existing_capability": equivalent.semantic_capability,
                "recovery": "Use the existing equivalent capability or cancel it explicitly before requesting a different output.",
            }
        if existing is None:
            self.semantic_capabilities.append(capability)
        return {"ok": True, "capability": capability.model_dump(mode="json"), "unchanged": existing is not None}

    def cancel_semantic_input(self, semantic_capability: str) -> dict:
        """Cancel one local request before the durable root requirement is created."""
        existing = next(
            (item for item in self.semantic_capabilities if item.semantic_capability == semantic_capability),
            None,
        )
        if existing is None:
            return {"ok": False, "error": "requirement_not_found", "capability": semantic_capability}
        self.semantic_capabilities.remove(existing)
        return {"ok": True, "cancelled": semantic_capability}

    def report(
        self,
        category: str,
        attempt: str,
        tool_name: str = "",
        error: str = "",
        proposed_contract: str = "",
        *,
        blocking: bool = True,
    ) -> dict:
        return capability_problem(
            category=category,
            goal=self.message,
            attempt=attempt,
            run_id=self.run_id,
            case_id=self.case_id,
            tool_name=tool_name,
            error=error,
            evidence=[self.raw],
            proposed_contract=proposed_contract,
            blocking=blocking,
        )
