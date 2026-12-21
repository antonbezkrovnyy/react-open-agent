"""JSON RuleBundle, target provenance and independently invalidated target states."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import RegistryModel
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from taxonomy_agent.domain.models.mp_siem import MpSiemRule


TargetName = Literal["native", "mp_siem_28.0"]
"""Targets implemented by the coordinated contour; no placeholder target identifiers."""


class VariantProvenance(RegistryModel):
    """Link one derived target variant to exact semantic and evidence identities."""

    spec_hash: str = Field(min_length=64, max_length=64, description="Semantic RuleSpec hash from which the variant was derived")
    evidence_hash: str = Field(min_length=64, max_length=64, description="Evidence hash from which the variant was derived")
    backend_version: str = Field(min_length=1, description="Deterministic backend contract version used for derivation")


class ValidationResult(RegistryModel):
    """Independent structural/target validation state and the identities it covered."""

    state: Literal["pending", "passed", "failed", "unsupported", "stale"] = Field(
        description="Current target validation state"
    )
    spec_hash: str = Field(default="", description="Spec hash covered by this result; empty only before the first run")
    evidence_hash: str = Field(default="", description="Evidence hash covered by this result; empty before the first run")
    errors: list[str] = Field(default_factory=list, description="Stable target validation diagnostics")

    def invalidate(self, spec_hash: str, evidence_hash: str, *, artifact_stale: bool = False) -> "ValidationResult":
        """Mark a completed validation stale when its artifact or covered identities are old."""
        mismatched = self.spec_hash and (self.spec_hash != spec_hash or self.evidence_hash != evidence_hash)
        if (artifact_stale or mismatched) and self.spec_hash:
            return self.model_copy(update={"state": "stale"})
        return self


class ReplayResult(RegistryModel):
    """Independent deterministic replay state and the identities it covered."""

    state: Literal["pending", "passed", "failed", "stale"] = Field(description="Current deterministic replay state")
    spec_hash: str = Field(default="", description="Spec hash covered by this result; empty only before the first run")
    evidence_hash: str = Field(default="", description="Evidence hash covered by this result; empty before the first run")
    errors: list[str] = Field(default_factory=list, description="Stable replay diagnostics")

    def invalidate(self, spec_hash: str, evidence_hash: str, *, artifact_stale: bool = False) -> "ReplayResult":
        """Mark a completed replay stale when its artifact or covered identities are old."""
        mismatched = self.spec_hash and (self.spec_hash != spec_hash or self.evidence_hash != evidence_hash)
        if (artifact_stale or mismatched) and self.spec_hash:
            return self.model_copy(update={"state": "stale"})
        return self


class ExternalResult(RegistryModel):
    """Independent external import/differential acceptance state."""

    state: Literal["not_applicable", "unavailable", "passed", "failed", "stale"] = Field(
        description="External acceptance state; unavailable never masquerades as passed"
    )
    spec_hash: str = Field(default="", description="Spec hash covered by this result; empty before the first attempted run")
    evidence_hash: str = Field(default="", description="Evidence hash covered by this result; empty before the first run")
    detail: str = Field(default="", description="External environment detail or failure diagnostics")

    def invalidate(self, spec_hash: str, evidence_hash: str, *, artifact_stale: bool = False) -> "ExternalResult":
        """Mark an attempted external result stale while preserving an unattempted unavailable state."""
        mismatched = self.spec_hash and (self.spec_hash != spec_hash or self.evidence_hash != evidence_hash)
        if (artifact_stale or mismatched) and self.spec_hash:
            return self.model_copy(update={"state": "stale"})
        return self


class TargetStates(RegistryModel):
    """Independent target validation, replay and external acceptance states."""

    validation: ValidationResult = Field(description="Structural and target-specific validation state")
    replay: ReplayResult = Field(description="Deterministic replay state")
    external: ExternalResult = Field(description="External import/differential acceptance state")

    def invalidate(self, spec_hash: str, evidence_hash: str, *, artifact_stale: bool = False) -> "TargetStates":
        """Invalidate each state independently without changing another target."""
        return self.model_copy(update={
            "validation": self.validation.invalidate(spec_hash, evidence_hash, artifact_stale=artifact_stale),
            "replay": self.replay.invalidate(spec_hash, evidence_hash, artifact_stale=artifact_stale),
            "external": self.external.invalidate(spec_hash, evidence_hash, artifact_stale=artifact_stale),
        })


class NativeReleaseIdentities(RegistryModel):
    """Published Native registry identities recorded only after their real publication."""

    parser_release: int = Field(ge=0, description="Published Parser Registry version")
    normalization_release: int = Field(ge=0, description="Published Normalization Registry version")
    taxonomy_release: int = Field(ge=0, description="Published Native taxonomy/mapping Registry version")
    parser_content_hash: str = Field(min_length=1, description="Published parser content identity")
    normalization_content_hash: str = Field(min_length=1, description="Published normalization content identity")
    taxonomy_content_hash: str = Field(min_length=1, description="Published taxonomy/mapping content identity")


class NativeLegacyReference(RegistryModel):
    """Describe legacy Native reference behavior separately from the new MP 28.0 target."""

    identifier: str = Field(min_length=1, description="Legacy Native taxonomy/reference identifier, if one is actually used")
    content_hash: str | None = Field(
        default=None,
        description="Legacy Native reference hash, independent of MP syntax and taxonomy hashes",
    )


class MpSyntaxReference(RegistryModel):
    """MP 28.0 syntax documentation identity, kept separate from taxonomy identity."""

    version: Literal["28.0"] = Field(default="28.0", description="MP SIEM syntax reference version")
    document_set: str = Field(min_length=1, description="Syntax documentation snapshot used by the backend")
    content_hash: str | None = Field(
        default=None,
        description="Optional SHA-256 identity of the syntax document set; not the taxonomy hash",
    )


class NativeVariant(RegistryModel):
    """Native target provenance and independent states without embedding a second runtime."""

    target: Literal["native"] = Field(default="native", description="Native target discriminator")
    provenance: VariantProvenance = Field(description="Spec/evidence identities and backend version")
    release: NativeReleaseIdentities | None = Field(
        default=None,
        description="Real published registry identities, or null for an offline candidate",
    )
    legacy_reference: NativeLegacyReference | None = Field(
        default=None,
        description="Optional legacy Native reference; never implicitly relabelled as MP 28.0",
    )
    states: TargetStates = Field(description="Independent Native validation, replay and external states")

    def invalidate(self, spec_hash: str, evidence_hash: str) -> "NativeVariant":
        """Invalidate Native results if this variant or its result identities are stale."""
        artifact_stale = self.provenance.spec_hash != spec_hash or self.provenance.evidence_hash != evidence_hash
        return self.model_copy(update={
            "states": self.states.invalidate(spec_hash, evidence_hash, artifact_stale=artifact_stale),
        })


class MpSiemVariant(RegistryModel):
    """MP SIEM 28.0 target provenance with separate syntax and taxonomy references."""

    target: Literal["mp_siem_28.0"] = Field(default="mp_siem_28.0", description="MP SIEM 28.0 target discriminator")
    provenance: VariantProvenance = Field(description="Spec/evidence identities and backend version")
    syntax_reference: MpSyntaxReference = Field(description="MP 28.0 syntax document identity")
    taxonomy_reference_hash: str | None = Field(
        default=None,
        description="Optional taxonomy reference hash; deliberately separate from syntax_reference.content_hash",
    )
    rule: MpSiemRule | None = Field(
        default=None,
        description="Generated typed MP AST, or null while the candidate has no completed lowering artifact",
    )
    formula: str | None = Field(
        default=None,
        description="Official formula.xp from deterministic lowering or an independently validated candidate; custom AST is optional",
    )
    expected_events: dict[str, dict[str, object]] = Field(
        default_factory=dict,
        description="MP-specific exact non-automatic events for supported positive evidence case ids",
    )
    expected_rejections: list[str] = Field(
        default_factory=list,
        description="Evidence case ids that MP must reject instead of producing a normalized event",
    )
    expected_unsupported: list[str] = Field(
        default_factory=list,
        description="Evidence case ids whose Native meaning the current MP lowering cannot preserve",
    )
    states: TargetStates = Field(description="Independent MP validation, replay and external states")

    @model_validator(mode="after")
    def check_artifact(self) -> "MpSiemVariant":
        if self.formula is None and self.rule is not None:
            raise ValueError("mp_artifact_state_invalid:rule_formula_pair")
        if self.states.validation.state == "passed" and self.formula is None:
            raise ValueError("mp_artifact_state_invalid:passed_without_artifact")
        if self.rule is not None and self.taxonomy_reference_hash is None:
            raise ValueError("mp_artifact_state_invalid:missing_taxonomy_hash")
        supported = set(self.expected_events).union(self.expected_rejections)
        conflicts = sorted(supported.intersection(self.expected_unsupported))
        duplicate_outcomes = sorted(set(self.expected_events).intersection(self.expected_rejections))
        if conflicts or duplicate_outcomes:
            raise ValueError(f"mp_evidence_conflict:{','.join(sorted(set(conflicts + duplicate_outcomes)))}")
        if self.states.replay.state == "passed" and self.expected_unsupported:
            raise ValueError("mp_artifact_not_ready:unsupported_evidence")
        return self

    def invalidate(self, spec_hash: str, evidence_hash: str) -> "MpSiemVariant":
        """Invalidate MP results if this variant or its result identities are stale."""
        artifact_stale = self.provenance.spec_hash != spec_hash or self.provenance.evidence_hash != evidence_hash
        return self.model_copy(update={
            "states": self.states.invalidate(spec_hash, evidence_hash, artifact_stale=artifact_stale),
        })


TargetVariant = Annotated[
    NativeVariant | MpSiemVariant,
    Field(discriminator="target"),
]
"""Closed set of actual coordinated target variants."""


class RuleBundle(RegistryModel):
    """One Semantic RuleSpec and its independently validated Native and MP 28.0 variants."""

    schema_version: Literal[1] = Field(default=1, description="JSON RuleBundle schema version")
    rule_id: str = Field(min_length=1, description="Coordinated rule identifier matching the Semantic RuleSpec")
    spec: SemanticRuleSpec = Field(description="Canonical target-neutral rule and semantic evidence")
    targets: list[TargetVariant] = Field(min_length=2, max_length=2, description="Exactly one Native and one MP 28.0 variant")

    @model_validator(mode="after")
    def check_bundle(self) -> "RuleBundle":
        if self.rule_id != self.spec.rule_id:
            raise ValueError(f"bundle_rule_id_mismatch:{self.rule_id}:{self.spec.rule_id}")
        if {item.target for item in self.targets} != {"native", "mp_siem_28.0"}:
            raise ValueError("bundle_target_set_invalid")
        return self

    def identified(self) -> "RuleBundle":
        """Return a bundle with canonical spec/evidence identities and target ordering."""
        return self.model_copy(update={
            "rule_id": self.spec.rule_id,
            "spec": self.spec.identified(),
            "targets": sorted(self.targets, key=lambda item: item.target),
        })

    def invalidate_stale(self) -> "RuleBundle":
        """Derive staleness independently for every target from current spec/evidence hashes."""
        identified = self.identified()
        return identified.model_copy(update={
            "targets": [
                item.invalidate(identified.spec.content_hash, identified.spec.evidence_hash)
                for item in identified.targets
            ],
        })

    def target(self, name: TargetName) -> NativeVariant | MpSiemVariant:
        """Return one target variant or raise a stable public error."""
        for item in self.targets:
            if item.target == name:
                return item
        raise ValueError(f"target_not_found:{name}")

    def with_target(self, variant: NativeVariant | MpSiemVariant) -> "RuleBundle":
        """Replace one target by discriminator without mutating the other target."""
        return self.model_copy(update={
            "targets": [variant if item.target == variant.target else item for item in self.targets],
        })
