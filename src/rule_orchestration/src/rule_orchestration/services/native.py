"""Coordinated Native backend assembly and direct MP 28.0 reference loading."""

from dataclasses import dataclass
from importlib.resources import files

from rule_orchestration.domain.models.bundle import NativeVariant, RuleBundle
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.engine.native import (
    NATIVE_BACKEND_VERSION,
    NativeCandidate,
    NativeLoweringError,
    NativeReplayReport,
    NativeUnsupportedError,
    lower_native,
    replay_native,
)
from rule_orchestration.services.controller import RuleController
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot


@dataclass(frozen=True)
class NativeRun:
    """Candidate artifacts, exact replay and an independently updated RuleBundle."""

    candidate: NativeCandidate | None
    replay: NativeReplayReport | None
    bundle: RuleBundle


def load_mp_siem_28_taxonomy() -> TaxonomySnapshot:
    """Load the coordinated 28.0 data directly, independently of upstream loader evolution."""
    resource = files("taxonomy_agent.reference").joinpath("mp_siem_28.0.json")
    snapshot = TaxonomySnapshot.model_validate_json(resource.read_text(encoding="utf-8")).identified()
    if snapshot.taxonomy != "mp_siem_28.0":
        raise NativeLoweringError(f"native_taxonomy_mismatch:expected=mp_siem_28.0:actual={snapshot.taxonomy}")
    return snapshot


class NativeBackend:
    """Compile and replay Native candidates without publication, storage, LLM or a second runtime."""

    @staticmethod
    def lower(spec: SemanticRuleSpec, taxonomy: TaxonomySnapshot) -> NativeCandidate:
        """Build real version-zero parser, normalization and taxonomy definitions."""
        return lower_native(spec, taxonomy)

    @staticmethod
    def replay(candidate: NativeCandidate, spec: SemanticRuleSpec) -> NativeReplayReport:
        """Replay the linked corpus through the lowered definitions."""
        return replay_native(candidate, spec)

    @staticmethod
    def run(bundle: RuleBundle, taxonomy: TaxonomySnapshot) -> NativeRun:
        """Record independent WP3 validation/replay states without changing the MP target."""
        native = bundle.target("native")
        if not isinstance(native, NativeVariant):
            raise NativeLoweringError("native_candidate_validation_failed:target_variant")
        upgraded = native.model_copy(update={
            "provenance": native.provenance.model_copy(update={"backend_version": NATIVE_BACKEND_VERSION}),
        })
        current = RuleController.replace_target(bundle, upgraded)
        try:
            candidate = lower_native(current.spec, taxonomy)
        except NativeUnsupportedError as error:
            current = RuleController.record_validation(current, "native", "unsupported", errors=[error.code])
            return NativeRun(candidate=None, replay=None, bundle=current)
        except NativeLoweringError as error:
            current = RuleController.record_validation(current, "native", "failed", errors=[error.code])
            return NativeRun(candidate=None, replay=None, bundle=current)
        report = replay_native(candidate, current.spec)
        current = RuleController.record_validation(current, "native", "passed")
        errors = [error for case in report.cases for error in case.errors]
        current = RuleController.record_replay(
            current,
            "native",
            "passed" if report.ok else "failed",
            errors=errors,
        )
        return NativeRun(candidate=candidate, replay=report, bundle=current)
