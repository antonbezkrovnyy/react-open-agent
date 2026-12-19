"""Versioned semantic evidence with explicit synthetic provenance."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import RegistryModel, canonical_hash
from rule_orchestration.domain.models.facts import ExpectedEventFacts


class EvidenceContext(RegistryModel):
    """Observation context needed by deterministic semantic conversions."""

    timezone: str | None = Field(
        default=None,
        description="IANA timezone required only for naive ISO datetime input; never defaults to current time",
    )


class EvidenceProvenance(RegistryModel):
    """State precisely what the evidence proves and what remains vendor-unconfirmed."""

    kind: Literal["synthetic_non_vendor_confirmed"] = Field(
        default="synthetic_non_vendor_confirmed",
        description="Marks the corpus as synthetic rather than observed vendor evidence",
    )
    source: str = Field(min_length=1, description="Documented formula or source from which the synthetic cases were derived")
    note: str = Field(min_length=1, description="Explicit limitation on the evidence's acceptance meaning")
    vendor_confirmed: Literal[False] = Field(default=False, description="Always false for the bundled synthetic corpus")


class PositiveEvidenceCase(RegistryModel):
    """One matching RAW observation with exact captures, typed values and event facts."""

    kind: Literal["positive"] = Field(default="positive", description="Discriminator for positive semantic evidence")
    case_id: str = Field(min_length=1, description="Stable case identifier used for ordering and diagnostics")
    raw: str = Field(min_length=1, description="Synthetic RAW input consumed later by Native lowering")
    context: EvidenceContext = Field(default_factory=EvidenceContext, description="Explicit observation context")
    expected_captures: dict[str, object] = Field(description="Expected present flattened captures; absent keys stay absent")
    expected_values: dict[str, object] = Field(description="Expected present typed logical values; optional absent values are omitted")
    expected_event: ExpectedEventFacts = Field(description="Complete target-neutral event expectation")


class NegativeEvidenceCase(RegistryModel):
    """One RAW observation that must fail with a stable neutral reason."""

    kind: Literal["negative"] = Field(default="negative", description="Discriminator for negative semantic evidence")
    case_id: str = Field(min_length=1, description="Stable case identifier used for ordering and diagnostics")
    raw: str = Field(min_length=1, description="Synthetic RAW input that must not produce a valid event")
    context: EvidenceContext = Field(default_factory=EvidenceContext, description="Explicit observation context")
    expected_error: Literal["no_match", "invalid_capture", "missing_required_value"] = Field(
        description="Target-neutral failure category expected from a conforming backend"
    )


EvidenceCase = Annotated[
    PositiveEvidenceCase | NegativeEvidenceCase,
    Field(discriminator="kind"),
]
"""Closed positive/negative evidence union."""


class EvidenceCorpus(RegistryModel):
    """Content-addressed semantic evidence independent of target-specific expected events."""

    schema_version: Literal[1] = Field(default=1, description="Evidence schema version for deterministic JSON compatibility")
    provenance: EvidenceProvenance = Field(description="Origin and confirmation limits of this corpus")
    cases: list[EvidenceCase] = Field(min_length=1, description="Positive and negative semantic observations")
    content_hash: str = Field(default="", description="Canonical SHA-256 over provenance and sorted cases")

    @model_validator(mode="after")
    def check_identity(self) -> "EvidenceCorpus":
        identifiers = [item.case_id for item in self.cases]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("duplicate_evidence_case_id")
        if self.content_hash and self.content_hash != self.compute_content_hash():
            raise ValueError("evidence_content_hash_mismatch")
        return self

    def compute_content_hash(self) -> str:
        """Return a hash independent of case ordering and excluding the hash field itself."""
        return canonical_hash({
            "schema_version": self.schema_version,
            "provenance": self.provenance.model_dump(mode="json"),
            "cases": [
                item.model_dump(mode="json")
                for item in sorted(self.cases, key=lambda case: case.case_id)
            ],
        })

    def identified(self) -> "EvidenceCorpus":
        """Return a canonically ordered copy carrying its current content hash."""
        ordered = sorted(self.cases, key=lambda case: case.case_id)
        with_order = self.model_copy(update={"cases": ordered, "content_hash": ""})
        return with_order.model_copy(update={"content_hash": with_order.compute_content_hash()})
