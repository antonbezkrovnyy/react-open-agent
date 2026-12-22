"""Typed read-only findings derived from durable normalization traces and feedback."""

from typing import Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import RegistryModel, canonical_hash


class AnalysisEvidence(RegistryModel):
    """Existing trace and feedback identifiers supporting one finding."""

    trace_ids: list[str] = Field(default_factory=list, description="Durable normalization trace IDs")
    feedback_ids: list[int] = Field(default_factory=list, description="Existing normalization feedback IDs")

    @model_validator(mode="after")
    def check_evidence(self) -> "AnalysisEvidence":
        if not self.trace_ids and not self.feedback_ids:
            raise ValueError("analysis_finding_evidence_required")
        return self


class AnalysisFinding(RegistryModel):
    """One deterministic, evidence-bound maintenance finding without auto-apply semantics."""

    finding_id: str = Field(default="", description="Content-derived stable identity of the finding")
    category: Literal["trace_failure", "duplicate_tool_call", "open_feedback"] = Field(
        description="Closed category of the observed evidence pattern",
    )
    problem: str = Field(min_length=1, description="Observed problem derived only from stored evidence")
    minimal_change: str = Field(min_length=1, description="Smallest review or contract action to investigate")
    required_tests: list[str] = Field(min_length=1, description="Regression checks required before applying any change")
    affected_packages: list[str] = Field(min_length=1, description="Packages owning the required review")
    confidence: Literal["confirmed", "reproduced", "suspected"] = Field(
        description="Evidence strength assigned by deterministic analyzer rules",
    )
    evidence: AnalysisEvidence = Field(description="Trace and feedback IDs proving this finding")

    def identified(self) -> "AnalysisFinding":
        content = self.model_dump(mode="json", exclude={"finding_id"})
        return self.model_copy(update={"finding_id": canonical_hash(content)})
