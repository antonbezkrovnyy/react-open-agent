"""Parser-owned extraction requirements with durable revisions and protected closing."""

from typing import Literal

from pydantic import Field, model_validator

from .primitives import NAME, PARSER_ID, RegistryModel, canonical_hash


ExtractionRequirementStatus = Literal["pending", "running", "succeeded", "failed", "blocked"]


class ExtractionContract(RegistryModel):
    """Parser-independent shape and constraints of one required captured field."""

    type: str = Field(min_length=1, description="Expected parser output scalar type")
    nullable: bool = Field(default=False, description="Whether the capture may be absent or null")
    minimum: float | None = Field(default=None, description="Optional inclusive numeric lower bound")
    maximum: float | None = Field(default=None, description="Optional inclusive numeric upper bound")
    grammar: str = Field(default="", max_length=2000, description="Optional deterministic grammar for capture decomposition")
    source_capture: str | None = Field(default=None, description="Optional JSON Pointer of an existing capture to decompose")
    keep_raw: bool = Field(default=False, description="Whether a decomposed source capture must remain available")

    @model_validator(mode="after")
    def check_decomposition(self):
        if self.source_capture is not None:
            if not self.source_capture.startswith("$.") or len(self.source_capture) == 2:
                raise ValueError("source_capture_must_be_json_pointer")
            if not self.grammar:
                raise ValueError("grammar_required_for_capture_decomposition")
            if not self.keep_raw:
                raise ValueError("raw_capture_must_be_preserved")
        elif self.keep_raw:
            raise ValueError("keep_raw_requires_source_capture")
        return self


class ExtractionGolden(RegistryModel):
    """One exact RAW observation and its required captured values."""

    raw: str = Field(min_length=1, description="One untrusted RAW line used for deterministic replay")
    expected: dict[str, object] = Field(min_length=1, description="Expected captures keyed by parser field name")


class ExtractionTransition(RegistryModel):
    """One append-only requirement status transition."""

    from_status: ExtractionRequirementStatus = Field(description="Status before the transition")
    to_status: ExtractionRequirementStatus = Field(description="Status after the transition")
    at: str = Field(description="ISO-8601 UTC transition timestamp")
    parser_release: int = Field(ge=0, description="Parser release associated with the transition")
    note: str = Field(default="", description="Machine-readable checkpoint or failure explanation")


class ExtractionRequirement(RegistryModel):
    """Durable parser-owned request for one missing capture and its replay evidence."""

    requirement_id: str = Field(default="", description="Content-derived identity assigned by identified()")
    parent_requirement_id: str | None = Field(default=None, description="Normalization transformation that requested this extraction")
    causation_ids: list[str] = Field(default_factory=list, description="Ordered root and intermediate requirement identities")
    runtime_run_id: str | None = Field(
        default=None,
        min_length=32,
        max_length=32,
        description="Optional external Gateway run shared by the complete requirement chain",
    )
    sender: Literal["normalization"] = Field(default="normalization", description="Authenticated upstream requirement sender")
    recipient: Literal["parser"] = Field(default="parser", description="Owning parser service required to execute the request")
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Parser definition that must provide the missing capture")
    field: str = Field(pattern=NAME.pattern, description="Required capture field selected by Normalization")
    expected_contract: ExtractionContract = Field(description="Type and deterministic constraints of the required capture")
    evidence: list[str] = Field(min_length=1, description="Untrusted RAW observations proving the missing capture")
    golden_tests: list[ExtractionGolden] = Field(min_length=1, description="Exact replay cases required before closing")
    blocking: bool = Field(default=True, description="Whether the upstream transformation cannot close without this capture")
    base_parser_release: int = Field(ge=0, description="Parser release on which the missing capture was established")
    parser_release: int = Field(default=0, ge=0, description="Parser release that proves and closes the requirement")
    revision: int = Field(default=0, ge=0, description="Optimistic-concurrency revision incremented by every transition")
    status: ExtractionRequirementStatus = Field(default="pending", description="Durable controller state")
    history: list[ExtractionTransition] = Field(default_factory=list, description="Append-only checkpoint history")
    checkpoint: dict = Field(default_factory=dict, description="Durable partial case, draft and release identities used for resume")
    readback_evidence: dict | None = Field(default=None, description="Exact parser replay output required before successful closing")

    def identified(self) -> "ExtractionRequirement":
        identity = canonical_hash({
            "parent_requirement_id": self.parent_requirement_id,
            "causation_ids": self.causation_ids,
            "runtime_run_id": self.runtime_run_id,
            "sender": self.sender,
            "recipient": self.recipient,
            "parser_id": self.parser_id,
            "field": self.field,
            "expected_contract": self.expected_contract.model_dump(mode="json"),
            "evidence": self.evidence,
            "golden_tests": [item.model_dump(mode="json") for item in self.golden_tests],
            "blocking": self.blocking,
            "base_parser_release": self.base_parser_release,
        })
        return self.model_copy(update={"requirement_id": identity})

    @property
    def dedup_key(self) -> str:
        return self.requirement_id
