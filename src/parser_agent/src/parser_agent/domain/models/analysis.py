"""Read-only trace-analysis contract: evidence-bound findings without code mutation rights."""
from typing import Literal

from pydantic import Field, model_validator

from .primitives import RegistryModel, canonical_hash


FINDING_CATEGORY = Literal["concurrency", "error_contract", "architecture", "budget", "tests", "docs"]
FINDING_CONFIDENCE = Literal["confirmed", "reproduced", "suspected", "interpretation"]


class FindingEvidence(RegistryModel):
    """Explicit references to facts visible to the analyzer; inferred motivations are forbidden."""

    trace_ids: list[str] = Field(default_factory=list, description="Stored observation trace IDs supporting the finding")
    feedback_ids: list[int] = Field(default_factory=list, description="Open feedback record IDs supporting the finding")
    file: str = Field(default="", description="Source file only when explicitly identified by evidence")
    function: str = Field(default="", description="Source function only when explicitly identified by evidence")
    error: str = Field(default="", description="Actual error code or exception observed in evidence")
    event: str = Field(default="", description="Trace event, feedback fact or reproduction reference")

    @model_validator(mode="after")
    def check_reference(self):
        if not self.trace_ids and not self.feedback_ids:
            raise ValueError("analysis_finding_evidence_required")
        return self


class TypedFinding(RegistryModel):
    """One evidence-bound engineering finding; never an authorization to modify code."""

    finding_id: str = Field(default="", description="Content-derived finding identity assigned by code")
    category: FINDING_CATEGORY = Field(description="Closed engineering category of the finding")
    evidence: FindingEvidence = Field(description="Trace and feedback references proving the finding")
    problem: str = Field(min_length=1, description="Observed root problem, not an invented symptom or motivation")
    minimal_change: str = Field(min_length=1, description="Smallest suggested engineering action for external review")
    required_tests: list[str] = Field(min_length=1, description="Required behavioral and regression checks")
    affected_packages: list[str] = Field(min_length=1, description="Packages affected by the suggested change")
    confidence: FINDING_CONFIDENCE = Field(description="Evidence strength: observed, reproduced, suspected or interpretative")

    def identified(self) -> "TypedFinding":
        identity = canonical_hash(self.model_dump(mode="json", exclude={"finding_id"}))
        return self.model_copy(update={"finding_id": identity})


class TraceAnalysisReport(RegistryModel):
    """LLM response schema for the tool-less read-only analyzer."""

    findings: list[TypedFinding] = Field(default_factory=list, description="Only findings supported by supplied traces or open feedback")
