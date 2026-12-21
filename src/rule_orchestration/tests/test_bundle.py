import pytest

from rule_orchestration.domain.models.bundle import MpSiemVariant, NativeVariant, RuleBundle
from rule_orchestration.services.controller import RuleController
from rule_orchestration.services.mp_siem import render_mp_formula


def _passed_native(bundle: RuleBundle) -> RuleBundle:
    bundle = RuleController.record_validation(bundle, "native", "passed")
    return RuleController.record_replay(bundle, "native", "passed")


def test_target_results_are_independent(bundle: RuleBundle) -> None:
    bundle = _passed_native(bundle)
    bundle = RuleController.record_validation(bundle, "mp_siem_28.0", "failed", errors=["synthetic_mp_failure"])
    bundle = RuleController.record_external(
        bundle,
        "mp_siem_28.0",
        "unavailable",
        detail="Synthetic environment has no MP SDK.",
    )

    native = bundle.target("native")
    mp = bundle.target("mp_siem_28.0")
    assert native.states.validation.state == "passed"
    assert native.states.replay.state == "passed"
    assert native.states.external.state == "not_applicable"
    assert mp.states.validation.state == "failed"
    assert mp.states.validation.errors == ["synthetic_mp_failure"]
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "unavailable"
    assert mp.states.external.detail == "Synthetic environment has no MP SDK."

    restored = RuleController.loads(RuleController.dumps(bundle))
    assert restored == bundle
    assert isinstance(restored.target("native"), NativeVariant)
    assert isinstance(restored.target("mp_siem_28.0"), MpSiemVariant)


def test_spec_change_stales_only_completed_results(bundle: RuleBundle) -> None:
    bundle = _passed_native(bundle)
    bundle = RuleController.record_validation(bundle, "mp_siem_28.0", "failed")
    bundle = RuleController.record_external(bundle, "mp_siem_28.0", "unavailable", detail="No SDK.")
    changed_spec = bundle.spec.model_copy(update={"description": "Changed coordinated meaning"}).identified()

    changed = RuleController.update_spec(bundle, changed_spec)
    native = changed.target("native")
    mp = changed.target("mp_siem_28.0")
    assert native.states.validation.state == "stale"
    assert native.states.replay.state == "stale"
    assert native.states.external.state == "not_applicable"
    assert mp.states.validation.state == "stale"
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "stale"
    assert native.provenance.spec_hash == bundle.spec.content_hash
    assert native.provenance.spec_hash != changed.spec.content_hash


def test_evidence_only_change_invalidates_results_without_changing_spec_hash(bundle: RuleBundle) -> None:
    bundle = _passed_native(bundle)
    first_case = bundle.spec.evidence.cases[0]
    changed_case = first_case.model_copy(update={"raw": first_case.raw + " evidence-only change"})
    evidence = bundle.spec.evidence.model_copy(update={
        "cases": [changed_case, *bundle.spec.evidence.cases[1:]],
        "content_hash": "",
    }).identified()
    changed_spec = bundle.spec.model_copy(update={"evidence": evidence, "evidence_hash": ""}).identified()

    assert changed_spec.content_hash == bundle.spec.content_hash
    assert changed_spec.evidence_hash != bundle.spec.evidence_hash
    changed = RuleController.update_spec(bundle, changed_spec)
    assert changed.target("native").states.validation.state == "stale"
    assert changed.target("native").states.replay.state == "stale"


def test_stale_variant_cannot_receive_new_results(bundle: RuleBundle) -> None:
    bundle = _passed_native(bundle)
    changed_spec = bundle.spec.model_copy(update={"description": "New meaning"}).identified()
    changed = RuleController.update_spec(bundle, changed_spec)

    with pytest.raises(ValueError, match="target_provenance_stale"):
        RuleController.record_replay(changed, "native", "passed")

    fresh_native = RuleController.create_native_variant(changed.spec)
    changed = RuleController.replace_target(changed, fresh_native)
    changed = RuleController.record_validation(changed, "native", "passed")
    assert changed.target("native").states.validation.state == "passed"
    assert changed.target("native").states.replay.state == "pending"


def test_json_load_derives_stale_even_if_serialized_state_claims_passed(bundle: RuleBundle) -> None:
    bundle = _passed_native(bundle)
    changed_spec = bundle.spec.model_copy(update={"description": "New meaning"}).identified()
    changed = RuleController.update_spec(bundle, changed_spec)
    native = changed.target("native")
    forged_states = native.states.model_copy(update={
        "validation": native.states.validation.model_copy(update={"state": "passed"}),
    })
    forged = changed.with_target(native.model_copy(update={"states": forged_states}))

    restored = RuleController.loads(RuleController.dumps(forged))
    assert restored.target("native").states.validation.state == "stale"


def test_replace_one_target_does_not_change_other_target(bundle: RuleBundle) -> None:
    bundle = RuleController.record_validation(bundle, "mp_siem_28.0", "failed")
    replacement = RuleController.create_native_variant(
        bundle.spec,
        release=bundle.target("native").release,
    )
    changed = RuleController.replace_target(bundle, replacement)
    assert changed.target("native").states.validation.state == "pending"
    assert changed.target("mp_siem_28.0").states.validation.state == "failed"


def test_bundle_rejects_mismatched_rule_id(bundle: RuleBundle) -> None:
    data = bundle.model_dump(mode="json")
    data["rule_id"] = "another.rule"
    with pytest.raises(ValueError, match="bundle_rule_id_mismatch"):
        RuleBundle.model_validate(data)


def test_bundle_rejects_invalid_target_set(bundle: RuleBundle) -> None:
    native = bundle.target("native")
    data = bundle.model_copy(update={"targets": [native, native]}).model_dump(mode="json")
    with pytest.raises(ValueError, match="bundle_target_set_invalid"):
        RuleBundle.model_validate(data)


def test_official_formula_without_custom_ast_is_a_valid_artifact(bundle: RuleBundle) -> None:
    mp = bundle.target("mp_siem_28.0")
    supplied = mp.model_copy(update={"rule": None, "formula": "TEXT = 'officially validated example'"})
    changed = RuleController.record_validation(bundle.with_target(supplied), "mp_siem_28.0", "passed")
    assert render_mp_formula(changed) == "TEXT = 'officially validated example'"
    restored = RuleController.loads(RuleController.dumps(changed))
    assert restored.target("mp_siem_28.0").rule is None
    assert render_mp_formula(restored) == "TEXT = 'officially validated example'"


@pytest.mark.parametrize("change", ["formula", "taxonomy"])
def test_artifact_change_and_failed_validation_reset_downstream_results(
    bundle: RuleBundle,
    change: str,
) -> None:
    mp = bundle.target("mp_siem_28.0").model_copy(update={
        "rule": None,
        "formula": "TEXT = 'old official artifact'",
        "expected_unsupported": [],
    })
    current = RuleController.replace_target(bundle, mp)
    current = RuleController.record_validation(current, "mp_siem_28.0", "passed")
    current = RuleController.record_replay(current, "mp_siem_28.0", "passed")
    current = RuleController.record_external(current, "mp_siem_28.0", "passed")
    old = current.target("mp_siem_28.0")
    changed = old.model_copy(update=(
        {"formula": "TEXT = 'new official artifact'"}
        if change == "formula" else {"taxonomy_reference_hash": "0" * 64}
    ))

    reset = RuleController.replace_target(current, changed)
    states = reset.target("mp_siem_28.0").states
    assert states.validation.state == "pending"
    assert states.replay.state == "pending"
    assert states.external.state == "unavailable"

    failed = RuleController.record_validation(reset, "mp_siem_28.0", "failed")
    states = failed.target("mp_siem_28.0").states
    assert states.validation.state == "failed"
    assert states.replay.state == "pending"
    assert states.external.state == "unavailable"


def test_target_lookup_has_stable_error_for_broken_bundle(bundle: RuleBundle) -> None:
    broken = RuleBundle.model_construct(
        schema_version=1,
        rule_id=bundle.rule_id,
        spec=bundle.spec,
        targets=[],
    )
    with pytest.raises(ValueError, match="target_not_found"):
        broken.target("native")
