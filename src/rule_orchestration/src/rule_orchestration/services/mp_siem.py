"""Deterministic MP backend assembly, formula rendering and independent validation states."""

from dataclasses import dataclass
import hashlib

from mp_siem_sdk import MpGraphArtifact, MpValidationReport
from rule_orchestration.domain.models.bundle import MpSiemVariant, RuleBundle
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.engine.mp_siem import (
    COORDINATED_MP_TAXONOMY,
    MP_BACKEND_VERSION,
    MpSiemLoweringError,
    MpSiemUnsupportedError,
    expected_mp_events,
    expected_mp_rejections,
    lower_mp_siem,
)
from rule_orchestration.services.controller import RuleController
from rule_orchestration.services.native import load_mp_siem_28_taxonomy
from taxonomy_agent.domain.models.mp_siem import (
    MpSiemRule,
    MpSiemRuleVariant as TaxonomyMpSiemRuleVariant,
)
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.mp_siem import parse_mp_rule, render_mp_rule, validate_mp_variant


@dataclass(frozen=True)
class MpSiemRun:
    """Generated MP artifacts and a bundle with only MP validation updated."""

    rule: MpSiemRule | None
    formula: str | None
    bundle: RuleBundle
    artifact: MpGraphArtifact | None = None


class MpSiemBackend:
    """Lower, render and statically validate MP candidates without MP runtime replay."""

    @staticmethod
    def supply(
        bundle: RuleBundle,
        formula: str,
        artifact: MpGraphArtifact,
        validation: MpValidationReport,
    ) -> MpSiemRun:
        """Consume an official agent artifact without a second lowering or compilation."""
        mp = bundle.target("mp_siem_28.0")
        if not isinstance(mp, MpSiemVariant):
            raise MpSiemLoweringError("mp_artifact_state_invalid:target_variant")
        reference = load_mp_siem_28_taxonomy().identified()
        formula_hash = hashlib.sha256(formula.encode("utf-8")).hexdigest()
        if not formula.strip() or artifact.formula_sha256 != formula_hash or validation.formula_sha256 != formula_hash:
            raise MpSiemLoweringError("mp_artifact_state_invalid:formula_identity")
        if artifact.graph_sha256 != validation.graph_sha256:
            raise MpSiemLoweringError("mp_artifact_state_invalid:graph_identity")
        if not validation.ok or not validation.graph_ok or not validation.replay_ok:
            raise MpSiemLoweringError("mp_artifact_not_ready:official_validation")
        observed = {case.case_id: case for case in validation.cases}
        expected_ids = {case.case_id for case in bundle.spec.evidence.cases}
        if set(observed) != expected_ids or any(not case.ok for case in observed.values()):
            raise MpSiemLoweringError("mp_artifact_not_ready:evidence_coverage")
        upgraded = mp.model_copy(update={
            "provenance": mp.provenance.model_copy(update={"backend_version": MP_BACKEND_VERSION}),
            "rule": None,
            "formula": formula,
            "taxonomy_reference_hash": reference.content_hash,
            "expected_events": expected_mp_events(bundle.spec),
            "expected_rejections": expected_mp_rejections(bundle.spec),
        })
        current = RuleController.replace_target(bundle, upgraded)
        current = RuleController.record_validation(current, "mp_siem_28.0", "passed")
        current = RuleController.record_replay(current, "mp_siem_28.0", "passed")
        return MpSiemRun(rule=None, formula=formula, bundle=current, artifact=artifact)

    @staticmethod
    def lower(spec: SemanticRuleSpec) -> MpSiemRule:
        """Compile the existing Semantic RuleSpec into the taxonomy typed MP AST."""
        return lower_mp_siem(spec)

    @staticmethod
    def render(rule: MpSiemRule) -> str:
        """Return canonical formula.xp text for a generated typed rule."""
        return render_mp_rule(rule)

    @staticmethod
    def run(bundle: RuleBundle, taxonomy: TaxonomySnapshot) -> MpSiemRun:
        """Generate and validate an MP artifact while preserving Native and runtime states."""
        mp = bundle.target("mp_siem_28.0")
        if not isinstance(mp, MpSiemVariant):
            raise MpSiemLoweringError("mp_artifact_state_invalid:target_variant")
        reference = taxonomy.identified()
        upgraded = mp.model_copy(update={
            "provenance": mp.provenance.model_copy(update={"backend_version": MP_BACKEND_VERSION}),
            "rule": None,
            "formula": None,
            "taxonomy_reference_hash": reference.content_hash,
        })
        current = RuleController.replace_target(bundle, upgraded)
        if reference.taxonomy != COORDINATED_MP_TAXONOMY:
            code = f"mp_taxonomy_mismatch:expected={COORDINATED_MP_TAXONOMY}:actual={reference.taxonomy}"
            current = RuleController.record_validation(current, "mp_siem_28.0", "failed", errors=[code])
            return MpSiemRun(rule=None, formula=None, bundle=current)
        try:
            rule = lower_mp_siem(current.spec)
        except MpSiemUnsupportedError as error:
            current = RuleController.record_validation(current, "mp_siem_28.0", "unsupported", errors=[error.code])
            return MpSiemRun(rule=None, formula=None, bundle=current)

        formula = render_mp_rule(rule)
        errors = validate_mp_variant(
            TaxonomyMpSiemRuleVariant(
                target=COORDINATED_MP_TAXONOMY,
                syntax_version="28.0",
                taxonomy_reference_hash=reference.content_hash,
                semantic_spec_hash=current.spec.content_hash,
                rule=rule,
            ),
            reference,
        )
        parsed = parse_mp_rule(formula)
        if not parsed.ok:
            errors.append(f"mp_ast_round_trip_failed:parse:{':'.join(parsed.errors)}")
        elif parsed.rule != rule:
            errors.append("mp_ast_round_trip_failed:ast_mismatch")
        completed = current.target("mp_siem_28.0")
        if not isinstance(completed, MpSiemVariant):
            raise MpSiemLoweringError("mp_artifact_state_invalid:target_variant")
        completed = completed.model_copy(update={
            "rule": rule,
            "formula": formula,
            "expected_events": expected_mp_events(current.spec),
            "expected_rejections": expected_mp_rejections(current.spec),
        })
        current = RuleController.replace_target(current, completed)
        current = RuleController.record_validation(
            current,
            "mp_siem_28.0",
            "failed" if errors else "passed",
            errors=errors,
        )
        return MpSiemRun(rule=rule, formula=formula, bundle=current)


def render_mp_formula(bundle: RuleBundle) -> str:
    """Return the current generated formula.xp or reject absent, stale or tampered artifacts."""
    variant = bundle.target("mp_siem_28.0")
    if not isinstance(variant, MpSiemVariant):
        raise MpSiemLoweringError("mp_artifact_state_invalid:target_variant")
    if (
        variant.provenance.spec_hash != bundle.spec.content_hash
        or variant.provenance.evidence_hash != bundle.spec.evidence_hash
    ):
        raise MpSiemLoweringError("mp_artifact_not_ready:stale_provenance")
    if variant.formula is None:
        raise MpSiemLoweringError("mp_artifact_not_ready:mp_siem_28.0")
    if variant.rule is None:
        # Official SDK-validated formulas do not require a second custom AST representation.
        return variant.formula
    rendered = render_mp_rule(variant.rule)
    if rendered != variant.formula:
        raise MpSiemLoweringError("mp_artifact_state_invalid:formula_mismatch")
    return rendered
