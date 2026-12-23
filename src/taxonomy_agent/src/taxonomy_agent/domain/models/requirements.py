"""Taxonomy-owned semantic requirements and their upstream closing lineage."""

from typing import Literal

from normalization_agent.domain.models.transformations import SemanticCapability, SemanticExample, TransformationContract
from parser_agent.domain.models.primitives import PARSER_ID, RegistryModel, canonical_hash
from pydantic import Field, model_validator
from taxonomy_agent.domain.models.factory import FactoryRecordMetadata


SemanticRequirementStatus = Literal["pending", "waiting_normalization", "running", "succeeded", "failed", "blocked"]


class SemanticTransition(RegistryModel):
    """One append-only semantic requirement transition."""

    from_status: SemanticRequirementStatus = Field(description="Status before the transition")
    to_status: SemanticRequirementStatus = Field(description="Status after the transition")
    at: str = Field(description="ISO-8601 UTC timestamp")
    parser_release: int = Field(ge=0, description="Parser release associated with this checkpoint")
    normalization_release: int = Field(ge=0, description="Normalization release associated with this checkpoint")
    taxonomy_release: int = Field(ge=0, description="Taxonomy release associated with this checkpoint")
    note: str = Field(default="", description="Dependency, checkpoint or failure explanation")


class SemanticRequirement(RegistryModel):
    """Durable Taxonomy request for a semantic capability and its final mapping."""

    requirement_id: str = Field(default="", description="Content-derived identity assigned by identified()")
    upstream_requirement_id: str | None = Field(default=None, description="Normalization transformation identity")
    causation_ids: list[str] = Field(default_factory=list, description="Ordered external causation requirement IDs")
    runtime_run_id: str | None = Field(
        default=None,
        min_length=32,
        max_length=32,
        description="Optional external Gateway run shared by the complete chain",
    )
    sender: Literal["taxonomy"] = Field(default="taxonomy", description="Authenticated Taxonomy requirement sender")
    recipient: Literal["normalization"] = Field(default="normalization", description="Owning Normalization service")
    factory_record: FactoryRecordMetadata | None = Field(
        default=None,
        description="Immutable record identity required for Factory research/replay; null for MP requirements",
    )
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Parser scope requiring the semantic capability")
    semantic_capability: str | None = Field(default=None, description="First capability for backward-compatible reads")
    expected_contract: TransformationContract | None = Field(default=None, description="Contract of the first capability")
    evidence: list[SemanticExample] = Field(
        default_factory=list,
        description="Evidence of the first capability for backward-compatible reads",
    )
    capabilities: list[SemanticCapability] = Field(
        default_factory=list,
        description="All semantic fields required for this observation and parser scope",
    )
    blocking: bool = Field(default=True, description="Whether mapping cannot close without this capability")
    base_parser_release: int = Field(ge=0, description="Parser release on which the capability was missing")
    base_normalization_release: int = Field(ge=0, description="Normalization release on which the capability was missing")
    base_taxonomy_release: int = Field(ge=0, description="Taxonomy release on which the mapping was missing")
    parser_release: int = Field(default=0, ge=0, description="Parser release returned by the upstream chain")
    normalization_release: int = Field(default=0, ge=0, description="Normalization release returned by the upstream chain")
    normalization_field: str | None = Field(default=None, description="Actual normalized field selected by Normalization")
    taxonomy_release: int = Field(default=0, ge=0, description="Taxonomy release that proves the final mapping")
    revision: int = Field(default=0, ge=0, description="Optimistic-concurrency revision")
    status: SemanticRequirementStatus = Field(default="pending", description="Durable controller state")
    history: list[SemanticTransition] = Field(default_factory=list, description="Append-only checkpoint history")
    checkpoint: dict = Field(default_factory=dict, description="Durable upstream, case, draft and release identities")
    readback_evidence: dict | None = Field(default=None, description="Exact taxonomy mapping replay required before closing")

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

    def identified(self) -> "SemanticRequirement":
        payload = {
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
            "base_taxonomy_release": self.base_taxonomy_release,
        }
        if self.factory_record is not None:
            payload["factory_record"] = self.factory_record.model_dump(mode="json")
        identity = canonical_hash(payload)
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
