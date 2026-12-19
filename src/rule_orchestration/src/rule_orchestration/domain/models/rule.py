"""Semantic RuleSpec identity and structural type/lineage validation."""

from typing import Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import RegistryModel, canonical_hash
from rule_orchestration.domain.models.evidence import EvidenceCorpus, PositiveEvidenceCase
from rule_orchestration.domain.models.extraction import CapturePath, ExtractionGraph
from rule_orchestration.domain.models.facts import EventFacts
from rule_orchestration.domain.models.operations import (
    CaptureReference,
    SemanticOperation,
    ValueReference,
)


class SemanticRuleSpec(RegistryModel):
    """Target-neutral extraction, typed transformations, event facts and semantic evidence."""

    schema_version: Literal[1] = Field(default=1, description="Semantic RuleSpec schema version")
    rule_id: str = Field(min_length=1, description="Stable coordinated-rule identifier independent of backend releases")
    description: str = Field(min_length=1, description="Human-readable meaning and applicability of the rule")
    extraction: ExtractionGraph = Field(description="Closed probe-plus-CEF extraction graph and capture schema")
    transformations: list[SemanticOperation] = Field(description="Closed typed semantic operation graph")
    event: EventFacts = Field(description="Neutral event semantics referencing transformation outputs")
    evidence: EvidenceCorpus = Field(description="Semantic corpus with no target-specific assignments")
    content_hash: str = Field(default="", description="Canonical SHA-256 excluding evidence and this field")
    evidence_hash: str = Field(default="", description="Canonical SHA-256 of the linked EvidenceCorpus")

    @model_validator(mode="after")
    def check_contract(self) -> "SemanticRuleSpec":
        output_types: dict[str, str] = {}
        for operation in self.transformations:
            if operation.output in output_types:
                raise ValueError(f"duplicate_value_output:{operation.output}")
            output_types[operation.output] = operation.output_type
        for operation in self.transformations:
            self._check_input(operation.source, output_types)
        dependencies = {
            operation.output: {operation.source.name} if isinstance(operation.source, ValueReference) else set()
            for operation in self.transformations
        }
        pending = set(output_types)
        while pending:
            ready = {name for name in pending if not dependencies[name].intersection(pending)}
            if not ready:
                raise ValueError("value_dependency_cycle")
            pending.difference_update(ready)
        self._check_value_type(self.event.account_name, "string", output_types)
        self._check_value_type(self.event.event_source, "string", output_types)
        self._check_value_type(self.event.source_ip, "ip", output_types)
        self._check_value_type(self.event.event_time, "timestamp", output_types)
        for case in self.evidence.cases:
            if not isinstance(case, PositiveEvidenceCase):
                continue
            for path in case.expected_captures:
                self.extraction.capture(path)
            for name in case.expected_values:
                if name not in output_types:
                    raise ValueError(f"unknown_value_reference:{name}")
            for field_name in (
                "event_kind",
                "actor",
                "operation",
                "object_kind",
                "result",
                "product",
                "source_category",
                "importance",
            ):
                if getattr(case.expected_event, field_name) != getattr(self.event, field_name):
                    raise ValueError(f"evidence_event_fact_mismatch:{case.case_id}:{field_name}")
        if self.content_hash and self.content_hash != self.compute_content_hash():
            raise ValueError("spec_content_hash_mismatch")
        if self.evidence_hash and self.evidence_hash != self.compute_evidence_hash():
            raise ValueError("spec_evidence_hash_mismatch")
        return self

    def _check_input(self, source: CaptureReference | ValueReference, output_types: dict[str, str]) -> None:
        if isinstance(source, CaptureReference):
            capture = self.extraction.capture(source.path)
            if capture.value_type != "string":
                raise ValueError(f"operation_input_type_mismatch:{source.path}")
            return
        if source.name not in output_types:
            raise ValueError(f"unknown_value_reference:{source.name}")
        if output_types[source.name] != "string":
            raise ValueError(f"operation_input_type_mismatch:{source.name}")

    @staticmethod
    def _check_value_type(name: str, expected: str, output_types: dict[str, str]) -> None:
        if name not in output_types:
            raise ValueError(f"unknown_value_reference:{name}")
        if output_types[name] != expected:
            raise ValueError(f"event_value_type_mismatch:{name}:expected={expected}")

    def compute_content_hash(self) -> str:
        """Hash semantic meaning while deliberately excluding the linked evidence corpus."""
        operations = sorted(self.transformations, key=lambda item: item.output)
        return canonical_hash({
            "schema_version": self.schema_version,
            "rule_id": self.rule_id,
            "description": self.description,
            "extraction": self.extraction.identified().model_dump(mode="json"),
            "transformations": [item.model_dump(mode="json") for item in operations],
            "event": self.event.model_dump(mode="json"),
        })

    def compute_evidence_hash(self) -> str:
        """Return the independently invalidated evidence identity."""
        return self.evidence.compute_content_hash()

    def identified(self) -> "SemanticRuleSpec":
        """Return a canonically ordered copy with fresh spec and evidence hashes."""
        ordered = self.model_copy(update={
            "extraction": self.extraction.identified(),
            "transformations": sorted(self.transformations, key=lambda item: item.output),
            "evidence": self.evidence.identified(),
            "content_hash": "",
            "evidence_hash": "",
        })
        return ordered.model_copy(update={
            "content_hash": ordered.compute_content_hash(),
            "evidence_hash": ordered.compute_evidence_hash(),
        })

    def capture_paths(self) -> tuple[CapturePath, ...]:
        """Expose stable flattened capture references for later Native lowering."""
        return tuple(item.path for item in self.extraction.captures)
