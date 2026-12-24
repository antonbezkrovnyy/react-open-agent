"""Normalization-owned semantic transformation requirements and durable checkpoints."""

from typing import Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import NAME, PARSER_ID, RegistryModel, canonical_hash
from parser_agent.domain.models.requirements import ExtractionContract, ExtractionGolden
from normalization_agent.domain.models.registry import NormalizationContext


TransformationStatus = Literal["pending", "running", "waiting_parser", "succeeded", "failed", "blocked"]


class TransformationContract(RegistryModel):
    """Semantic value constraints requested without prescribing a normalized field name."""

    type: str = Field(min_length=1, description="Expected scalar value type selected by the consumer")
    nullable: bool = Field(default=False, description="Whether the semantic value may be absent or null")
    minimum: float | None = Field(default=None, description="Optional inclusive numeric lower bound")
    maximum: float | None = Field(default=None, description="Optional inclusive numeric upper bound")
    grammar: str = Field(default="", max_length=2000, description="Optional deterministic grammar for parser capture")
    source_capture: str | None = Field(default=None, description="Optional existing capture JSON Pointer to decompose")
    keep_raw: bool = Field(default=False, description="Whether a decomposed capture must remain available")
    allowed_values: list[object] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Full closed domain required on the selected normalized field; null leaves the domain open",
    )


class SemanticExample(RegistryModel):
    """One RAW observation, its exact capture input and the semantic value it must produce."""

    raw: str = Field(min_length=1, description="One untrusted RAW observation")
    value: object = Field(description="Expected semantic value selected by Taxonomy evidence")
    source_value: object | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Exact source-capture value when it differs from the canonical expected output",
    )
    context: NormalizationContext | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Original reference time, timezone and rollover context required for exact replay",
    )


class ExtractionRequest(RegistryModel):
    """Model-writable request for Parser-owned extraction with deterministic replay evidence."""

    field: str = Field(pattern=NAME.pattern, description="Required capture field selected by Normalization")
    expected_contract: ExtractionContract = Field(description="Expected capture type and deterministic constraints")
    golden_tests: list[ExtractionGolden] = Field(
        min_length=1,
        description="RAW observations and expected captured values required before Parser closing",
    )


class SemanticCapability(RegistryModel):
    """One semantic field within a larger observation requirement bundle."""

    semantic_capability: str = Field(min_length=1, description="Consumer meaning required for this field")
    expected_contract: TransformationContract = Field(description="Semantic type and numeric constraints for this field")
    evidence: list[SemanticExample] = Field(min_length=1, description="RAW observations and expected values for this field")


class TransformationTransition(RegistryModel):
    """One append-only transformation checkpoint."""

    from_status: TransformationStatus = Field(description="Status before the transition")
    to_status: TransformationStatus = Field(description="Status after the transition")
    at: str = Field(description="ISO-8601 UTC timestamp")
    parser_release: int = Field(ge=0, description="Parser release associated with this checkpoint")
    normalization_release: int = Field(ge=0, description="Normalization release associated with this checkpoint")
    note: str = Field(default="", description="Checkpoint, dependency or failure explanation")


class TransformationRequirement(RegistryModel):
    """Durable request for a semantic capability owned and resolved by Normalization."""

    requirement_id: str = Field(default="", description="Content-derived identity assigned by identified()")
    parent_requirement_id: str | None = Field(default=None, description="Taxonomy semantic requirement identity")
    causation_ids: list[str] = Field(default_factory=list, description="Ordered root and intermediate requirement IDs")
    runtime_run_id: str | None = Field(
        default=None,
        min_length=32,
        max_length=32,
        description="Optional external Gateway run shared by the complete chain",
    )
    sender: Literal["taxonomy"] = Field(default="taxonomy", description="Authenticated Taxonomy requirement sender")
    recipient: Literal["normalization"] = Field(default="normalization", description="Owning Normalization service")
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Parser scope whose observations require the capability")
    semantic_capability: str | None = Field(
        default=None,
        description="First capability for backward-compatible single-field reads",
    )
    expected_contract: TransformationContract | None = Field(
        default=None,
        description="Contract of the first capability for backward-compatible single-field reads",
    )
    evidence: list[SemanticExample] = Field(
        default_factory=list,
        description="Evidence of the first capability for backward-compatible single-field reads",
    )
    capabilities: list[SemanticCapability] = Field(
        default_factory=list,
        description="All semantic fields required for this observation and parser scope",
    )
    blocking: bool = Field(default=True, description="Whether Taxonomy cannot close without this capability")
    base_parser_release: int = Field(ge=0, description="Parser release on which the capability was missing")
    base_normalization_release: int = Field(ge=0, description="Normalization release on which the capability was missing")
    parser_requirement_id: str | None = Field(default=None, description="Parser extraction identity when capture escalation is required")
    parser_release: int = Field(default=0, ge=0, description="Parser release that proved any required extraction")
    normalization_release: int = Field(default=0, ge=0, description="Normalization release that proves the actual field identity")
    normalization_field: str | None = Field(default=None, description="Actual normalized field selected by Normalization")
    revision: int = Field(default=0, ge=0, description="Optimistic-concurrency revision")
    status: TransformationStatus = Field(default="pending", description="Durable controller state")
    history: list[TransformationTransition] = Field(default_factory=list, description="Append-only checkpoint history")
    checkpoint: dict = Field(default_factory=dict, description="Durable partial case, draft, dependency and release identities")
    readback_evidence: dict | None = Field(default=None, description="Exact normalized replay required before successful closing")

    @model_validator(mode="after")
    def normalize_capability_bundle(self):
        if not self.capabilities:
            if self.semantic_capability is None or self.expected_contract is None or not self.evidence:
                raise ValueError("semantic_capability_required")
            self.capabilities = [SemanticCapability(
                semantic_capability=self.semantic_capability,
                expected_contract=self.expected_contract,
                evidence=self.evidence,
            )]
        names = [item.semantic_capability for item in self.capabilities]
        if len(set(names)) != len(names):
            raise ValueError("semantic_capability_duplicate")
        first = self.capabilities[0]
        if self.semantic_capability is None:
            self.semantic_capability = first.semantic_capability
        if self.expected_contract is None:
            self.expected_contract = first.expected_contract
        if not self.evidence:
            self.evidence = first.evidence
        if (
            self.semantic_capability != first.semantic_capability
            or self.expected_contract != first.expected_contract
            or self.evidence != first.evidence
        ):
            raise ValueError("semantic_capability_bundle_mismatch")
        return self

    def identified(self) -> "TransformationRequirement":
        identity = canonical_hash({
            "parent_requirement_id": self.parent_requirement_id,
            "causation_ids": self.causation_ids,
            "runtime_run_id": self.runtime_run_id,
            "sender": self.sender,
            "recipient": self.recipient,
            "parser_id": self.parser_id,
            "semantic_capability": self.semantic_capability,
            "expected_contract": self.primary_contract.model_dump(mode="json"),
            "evidence": [item.model_dump(mode="json") for item in self.evidence],
            "capabilities": [item.model_dump(mode="json") for item in self.capabilities],
            "blocking": self.blocking,
            "base_parser_release": self.base_parser_release,
            "base_normalization_release": self.base_normalization_release,
        })
        return self.model_copy(update={"requirement_id": identity})

    @property
    def primary_capability(self) -> str:
        assert self.semantic_capability is not None
        return self.semantic_capability

    @property
    def primary_contract(self) -> TransformationContract:
        assert self.expected_contract is not None
        return self.expected_contract

    @property
    def dedup_key(self) -> str:
        return self.requirement_id
