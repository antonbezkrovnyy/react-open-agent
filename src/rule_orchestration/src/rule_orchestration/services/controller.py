"""Deterministic RuleBundle assembly, status transitions and JSON serialization."""

import json
from collections.abc import Sequence
from typing import Literal

from rule_orchestration.domain.models.bundle import (
    ExternalResult,
    MpSiemVariant,
    MpSyntaxReference,
    NativeLegacyReference,
    NativeReleaseIdentities,
    NativeVariant,
    ReplayResult,
    RuleBundle,
    TargetName,
    TargetStates,
    ValidationResult,
    VariantProvenance,
)
from rule_orchestration.domain.models.rule import SemanticRuleSpec


BACKEND_VERSION = "wp2-deterministic-contract"
"""Version recorded in variants produced by this WP2 contract-only backend."""


class RuleController:
    """Build and update RuleBundles without LLM calls, storage or target execution."""

    @staticmethod
    def create_bundle(
        spec: SemanticRuleSpec,
        *,
        native_release: NativeReleaseIdentities | None = None,
        native_legacy_reference: NativeLegacyReference | None = None,
        mp_syntax_hash: str | None = None,
        mp_taxonomy_hash: str | None = None,
    ) -> RuleBundle:
        """Create an offline candidate bundle with both actual target variants."""
        identified = spec.identified()
        bundle = RuleBundle(
            rule_id=identified.rule_id,
            spec=identified,
            targets=[
                RuleController.create_native_variant(
                    identified,
                    release=native_release,
                    legacy_reference=native_legacy_reference,
                ),
                RuleController.create_mp_siem_variant(
                    identified,
                    syntax_hash=mp_syntax_hash,
                    taxonomy_hash=mp_taxonomy_hash,
                ),
            ],
        )
        return bundle.invalidate_stale()

    @staticmethod
    def create_native_variant(
        spec: SemanticRuleSpec,
        *,
        release: NativeReleaseIdentities | None = None,
        legacy_reference: NativeLegacyReference | None = None,
    ) -> NativeVariant:
        """Create a Native candidate variant; published identities remain optional and explicit."""
        identified = spec.identified()
        return NativeVariant(
            provenance=VariantProvenance(
                spec_hash=identified.content_hash,
                evidence_hash=identified.evidence_hash,
                backend_version=BACKEND_VERSION,
            ),
            release=release,
            legacy_reference=legacy_reference,
            states=TargetStates(
                validation=ValidationResult(state="pending"),
                replay=ReplayResult(state="pending"),
                external=ExternalResult(
                    state="not_applicable",
                    detail="No separate Native external acceptance is configured for this offline candidate.",
                ),
            ),
        )

    @staticmethod
    def create_mp_siem_variant(
        spec: SemanticRuleSpec,
        *,
        syntax_hash: str | None = None,
        taxonomy_hash: str | None = None,
        syntax_document_set: str = "docs/mp_siem_28.0",
    ) -> MpSiemVariant:
        """Create an MP 28.0 variant with independent syntax and taxonomy reference identities."""
        identified = spec.identified()
        return MpSiemVariant(
            provenance=VariantProvenance(
                spec_hash=identified.content_hash,
                evidence_hash=identified.evidence_hash,
                backend_version=BACKEND_VERSION,
            ),
            syntax_reference=MpSyntaxReference(
                document_set=syntax_document_set,
                content_hash=syntax_hash,
            ),
            taxonomy_reference_hash=taxonomy_hash,
            states=TargetStates(
                validation=ValidationResult(state="pending"),
                replay=ReplayResult(state="pending"),
                external=ExternalResult(
                    state="unavailable",
                    detail="MP import and differential replay have not run; SDK, KB and test MP SIEM are not confirmed.",
                ),
            ),
        )

    @staticmethod
    def update_spec(bundle: RuleBundle, spec: SemanticRuleSpec) -> RuleBundle:
        """Install a new canonical spec and stale completed results from older identities."""
        return bundle.model_copy(update={
            "rule_id": spec.rule_id,
            "spec": spec.identified(),
        }).invalidate_stale()

    @staticmethod
    def _fresh_states(target: TargetName) -> TargetStates:
        """No result survives a new artifact or a new upstream validation/replay run."""
        return TargetStates(
            validation=ValidationResult(state="pending"),
            replay=ReplayResult(state="pending"),
            external=ExternalResult(
                state="not_applicable" if target == "native" else "unavailable",
                detail="No external result exists for the current artifact and replay run.",
            ),
        )

    @staticmethod
    def replace_target(bundle: RuleBundle, variant: NativeVariant | MpSiemVariant) -> RuleBundle:
        """Replace a current target and reset results when any artifact/reference identity changes."""
        RuleController._require_current(bundle, variant)
        previous = bundle.target(variant.target)
        if previous.model_dump(mode="json", exclude={"states"}) != variant.model_dump(mode="json", exclude={"states"}):
            variant = variant.model_copy(update={"states": RuleController._fresh_states(variant.target)})
        return bundle.with_target(variant).invalidate_stale()

    @staticmethod
    def record_validation(
        bundle: RuleBundle,
        target: TargetName,
        state: Literal["passed", "failed", "unsupported"],
        *,
        errors: Sequence[str] = (),
    ) -> RuleBundle:
        """Record code-derived validation without changing replay or external acceptance."""
        variant = RuleController._current_target(bundle, target)
        states = RuleController._fresh_states(target).model_copy(update={
            "validation": ValidationResult(
                state=state,
                spec_hash=bundle.spec.content_hash,
                evidence_hash=bundle.spec.evidence_hash,
                errors=list(errors),
            ),
        })
        return bundle.with_target(variant.model_copy(update={"states": states}))

    @staticmethod
    def record_replay(
        bundle: RuleBundle,
        target: TargetName,
        state: Literal["passed", "failed"],
        *,
        errors: Sequence[str] = (),
    ) -> RuleBundle:
        """Record deterministic replay independently of validation and external acceptance."""
        variant = RuleController._current_target(bundle, target)
        if isinstance(variant, MpSiemVariant) and state == "passed" and variant.expected_unsupported:
            raise ValueError("mp_artifact_not_ready:unsupported_evidence")
        states = variant.states.model_copy(update={
            "replay": ReplayResult(
                state=state,
                spec_hash=bundle.spec.content_hash,
                evidence_hash=bundle.spec.evidence_hash,
                errors=list(errors),
            ),
            "external": RuleController._fresh_states(target).external,
        })
        return bundle.with_target(variant.model_copy(update={"states": states}))

    @staticmethod
    def record_external(
        bundle: RuleBundle,
        target: TargetName,
        state: Literal["unavailable", "passed", "failed"],
        *,
        detail: str = "",
    ) -> RuleBundle:
        """Record an external attempt or unavailability without inferring success."""
        variant = RuleController._current_target(bundle, target)
        states = variant.states.model_copy(update={
            "external": ExternalResult(
                state=state,
                spec_hash=bundle.spec.content_hash,
                evidence_hash=bundle.spec.evidence_hash,
                detail=detail,
            ),
        })
        return bundle.with_target(variant.model_copy(update={"states": states}))

    @staticmethod
    def dumps(bundle: RuleBundle) -> str:
        """Serialize canonical, stale-aware RuleBundle JSON with stable recursive key ordering."""
        current = bundle.invalidate_stale()
        return json.dumps(
            current.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        ) + "\n"

    @staticmethod
    def loads(text: str) -> RuleBundle:
        """Parse RuleBundle JSON and derive staleness before returning it to consumers."""
        return RuleBundle.model_validate_json(text).invalidate_stale()

    @staticmethod
    def _current_target(bundle: RuleBundle, target: TargetName) -> NativeVariant | MpSiemVariant:
        variant = bundle.target(target)
        RuleController._require_current(bundle, variant)
        return variant

    @staticmethod
    def _require_current(bundle: RuleBundle, variant: NativeVariant | MpSiemVariant) -> None:
        if (
            variant.provenance.spec_hash != bundle.spec.content_hash
            or variant.provenance.evidence_hash != bundle.spec.evidence_hash
        ):
            raise ValueError(f"target_provenance_stale:{variant.target}")
