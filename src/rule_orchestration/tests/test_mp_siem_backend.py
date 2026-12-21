from pathlib import Path

import pytest

from rule_orchestration.domain.models.bundle import MpSiemVariant, RuleBundle
from rule_orchestration.domain.models.errors import ERROR_CATALOG
from rule_orchestration.domain.models.operations import ValueReference
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.engine.mp_siem import (
    MP_BACKEND_VERSION,
    MpSiemUnsupportedError,
    expected_mp_events,
    expected_mp_rejections,
    expected_mp_unsupported,
    lower_mp_siem,
)
from rule_orchestration.services.controller import RuleController
from rule_orchestration.services.mp_siem import MpSiemBackend, render_mp_formula
from rule_orchestration.services.native import load_mp_siem_28_taxonomy
from rule_orchestration.services.rubackup import synthetic_rubackup_603_bundle
from taxonomy_agent.domain.models.mp_siem import MpRuleParseResult, MpSiemRule
from taxonomy_agent.engine.mp_siem import parse_mp_rule


MP28_HASH = "46690162f81b263d3a8e3b09b63e2aa202af0a52498616eff3e9173ec4e05972"
MP_ERROR_CODES = {
    "mp_unsupported_rule",
    "mp_unsupported_extraction",
    "mp_unsupported_operation",
    "mp_unsupported_event",
    "mp_taxonomy_mismatch",
    "mp_ast_round_trip_failed",
    "mp_artifact_state_invalid",
    "mp_artifact_not_ready",
}


def test_mp_error_catalog_covers_real_emitter_regressions() -> None:
    assert MP_ERROR_CODES <= set(ERROR_CATALOG)


def _golden_formula() -> str:
    path = (
        Path(__file__).parents[2]
        / "taxonomy_agent"
        / "tests"
        / "fixtures"
        / "rubackup_603_mp.rule"
    )
    return path.read_text(encoding="utf-8")


def test_lower_derives_actual_rule_from_spec_and_renders_existing_golden(spec: SemanticRuleSpec) -> None:
    rule = MpSiemBackend.lower(spec)
    assert isinstance(rule, MpSiemRule)
    assert rule == lower_mp_siem(spec)
    assert MpSiemBackend.render(rule) == _golden_formula()
    assert len(rule.assignments) == 13
    assert rule.text.parts[-1].target.name == "kv"


def test_rendered_formula_round_trips_to_the_generated_ast(spec: SemanticRuleSpec) -> None:
    rule = lower_mp_siem(spec)
    formula = MpSiemBackend.render(rule)
    parsed = parse_mp_rule(formula)
    assert parsed.ok, parsed.errors
    assert parsed.rule == rule
    assert MpSiemBackend.render(parsed.rule) == formula


def test_run_stores_typed_artifact_and_only_changes_mp_validation(spec: SemanticRuleSpec) -> None:
    initial = RuleController.create_bundle(spec)
    native_before = initial.target("native")
    run = MpSiemBackend.run(initial, load_mp_siem_28_taxonomy())
    mp = run.bundle.target("mp_siem_28.0")

    assert run.rule is not None and run.formula == _golden_formula()
    assert mp.rule == run.rule
    assert mp.formula == _golden_formula()
    assert mp.taxonomy_reference_hash == MP28_HASH
    assert mp.provenance.spec_hash == spec.content_hash
    assert mp.provenance.evidence_hash == spec.evidence_hash
    assert mp.provenance.backend_version == MP_BACKEND_VERSION
    assert mp.states.validation.state == "passed"
    assert mp.states.validation.spec_hash == spec.content_hash
    assert mp.states.validation.evidence_hash == spec.evidence_hash
    assert mp.states.validation.errors == []
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "unavailable"
    assert run.bundle.target("native") == native_before
    assert render_mp_formula(run.bundle) == _golden_formula()


def test_mp_expectations_preserve_evidence_semantics_and_mark_unsupported_cases(spec: SemanticRuleSpec) -> None:
    unsupported = expected_mp_unsupported(spec)
    events = expected_mp_events(spec)
    rejections = expected_mp_rejections(spec)

    assert unsupported == ["ipv6_naive_timestamp_with_context", "reject_invalid_source_ip"]
    assert "ipv6_naive_timestamp_with_context" not in events
    assert "reject_invalid_source_ip" not in events
    assert "reject_invalid_source_ip" not in rejections
    assert events["ipv4_full_aware_timestamp"]["time"] == "2026-12-18T12:34:56.000+03:00"
    assert events["hostname_missing_optional_user_and_src"]["time"] == "2026-12-18T12:00:00.000Z"
    assert set(rejections) == {"reject_missing_event_time", "reject_other_message_id"}

    # Stable IDs are labels, not hidden selectors for semantic expectations.
    renamed_case = next(
        case for case in spec.evidence.cases if case.case_id == "ipv4_full_aware_timestamp"
    ).model_copy(update={"case_id": "renamed_positive"})
    evidence = spec.evidence.model_copy(update={
        "cases": [renamed_case if case.case_id == "ipv4_full_aware_timestamp" else case for case in spec.evidence.cases],
        "content_hash": "",
    }).identified()
    renamed = spec.model_copy(update={"evidence": evidence, "evidence_hash": "", "content_hash": ""}).identified()
    assert expected_mp_events(renamed)["renamed_positive"] == events["ipv4_full_aware_timestamp"]


def test_synthetic_bundle_contains_generated_ast_and_json_round_trip(spec: SemanticRuleSpec) -> None:
    bundle = synthetic_rubackup_603_bundle()
    mp = bundle.target("mp_siem_28.0")
    assert mp.rule == lower_mp_siem(spec)
    assert mp.formula == _golden_formula()
    assert mp.taxonomy_reference_hash == MP28_HASH
    assert mp.states.validation.state == "passed"
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "unavailable"

    restored = RuleController.loads(RuleController.dumps(bundle))
    assert restored == bundle
    restored_mp = restored.target("mp_siem_28.0")
    assert isinstance(restored_mp.rule, MpSiemRule)
    assert render_mp_formula(restored) == _golden_formula()
    assert RuleController.dumps(restored) == RuleController.dumps(bundle)


def test_unfinished_candidate_has_no_artifact_and_cannot_fabricate_formula(spec: SemanticRuleSpec) -> None:
    candidate = RuleController.create_bundle(spec)
    mp = candidate.target("mp_siem_28.0")
    assert mp.rule is None and mp.formula is None
    assert mp.states.validation.state == "pending"
    with pytest.raises(ValueError, match="mp_artifact_not_ready:mp_siem_28.0"):
        render_mp_formula(candidate)


def test_public_render_rejects_stale_or_tampered_artifact(bundle: RuleBundle) -> None:
    mp = bundle.target("mp_siem_28.0")
    tampered = bundle.with_target(mp.model_copy(update={"formula": "TEXT = 'tampered'\n"}))
    with pytest.raises(ValueError, match="mp_artifact_state_invalid:formula_mismatch"):
        render_mp_formula(tampered)

    changed_spec = bundle.spec.model_copy(update={"description": "Changed semantic identity"}).identified()
    stale = RuleController.update_spec(bundle, changed_spec)
    with pytest.raises(ValueError, match="mp_artifact_not_ready:stale_provenance"):
        render_mp_formula(stale)


def test_variant_artifact_pair_and_completed_state_are_structurally_checked(spec: SemanticRuleSpec) -> None:
    completed = synthetic_rubackup_603_bundle().target("mp_siem_28.0").model_dump(mode="json")
    without_formula = dict(completed)
    without_formula["formula"] = None
    without_formula["states"]["validation"]["state"] = "pending"
    with pytest.raises(ValueError, match="mp_artifact_state_invalid:rule_formula_pair"):
        MpSiemVariant.model_validate(without_formula)
    without_formula["states"]["validation"]["state"] = "passed"
    without_formula["rule"] = None
    with pytest.raises(ValueError, match="mp_artifact_state_invalid:passed_without_artifact"):
        MpSiemVariant.model_validate(without_formula)

    official_only = dict(completed)
    official_only["rule"] = None
    variant = MpSiemVariant.model_validate(official_only)
    assert variant.formula is not None

    completed["taxonomy_reference_hash"] = None
    with pytest.raises(ValueError, match="mp_artifact_state_invalid:missing_taxonomy_hash"):
        MpSiemVariant.model_validate(completed)


def test_non_rubackup_rule_and_extraction_shapes_are_typed_unsupported(spec: SemanticRuleSpec) -> None:
    other_rule = spec.model_copy(update={"rule_id": "other.rule", "content_hash": ""}).identified()
    with pytest.raises(MpSiemUnsupportedError, match="mp_unsupported_rule:rule_id:other.rule") as raised:
        lower_mp_siem(other_rule)
    assert raised.value.code == "mp_unsupported_rule:rule_id:other.rule"

    alternatives = [item for item in spec.extraction.envelope.alternatives if item.format != "hostname"]
    changed_extraction = spec.extraction.model_copy(update={
        "envelope": spec.extraction.envelope.model_copy(update={"alternatives": alternatives}),
    })
    changed = spec.model_copy(update={
        "extraction": changed_extraction,
        "content_hash": "",
        "evidence_hash": "",
    }).identified()
    with pytest.raises(MpSiemUnsupportedError, match="mp_unsupported_extraction:envelope"):
        lower_mp_siem(changed)


def test_non_rubackup_operations_and_event_references_are_typed_unsupported(spec: SemanticRuleSpec) -> None:
    operations = [
        item.model_copy(update={"source": ValueReference(name="source_text")})
        if item.output == "account_name" else item
        for item in spec.transformations
    ]
    changed = spec.model_copy(update={
        "transformations": operations,
        "content_hash": "",
        "evidence_hash": "",
    }).identified()
    with pytest.raises(MpSiemUnsupportedError, match="mp_unsupported_operation:account_name"):
        lower_mp_siem(changed)

    changed_event = spec.event.model_copy(update={"account_name": "event_source"})
    changed = spec.model_copy(update={
        "event": changed_event,
        "content_hash": "",
        "evidence_hash": "",
    }).identified()
    with pytest.raises(MpSiemUnsupportedError, match="mp_unsupported_event:value_references"):
        lower_mp_siem(changed)


def test_unsupported_run_records_no_artifact_and_preserves_native(spec: SemanticRuleSpec) -> None:
    changed = spec.model_copy(update={"rule_id": "other.rule", "content_hash": ""}).identified()
    initial = RuleController.create_bundle(changed)
    native_before = initial.target("native")
    run = MpSiemBackend.run(initial, load_mp_siem_28_taxonomy())
    mp = run.bundle.target("mp_siem_28.0")
    assert run.rule is None and run.formula is None
    assert mp.rule is None and mp.formula is None
    assert mp.states.validation.state == "unsupported"
    assert mp.states.validation.errors == ["mp_unsupported_rule:rule_id:other.rule"]
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "unavailable"
    assert run.bundle.target("native") == native_before


def test_wrong_taxonomy_is_failed_without_artifact_or_runtime_success(spec: SemanticRuleSpec) -> None:
    legacy = load_mp_siem_28_taxonomy().model_copy(update={
        "taxonomy": "mp_siem_8.0",
        "content_hash": "",
    }).identified()
    run = MpSiemBackend.run(RuleController.create_bundle(spec), legacy)
    mp = run.bundle.target("mp_siem_28.0")
    assert mp.rule is None and mp.formula is None
    assert mp.states.validation.state == "failed"
    assert mp.states.validation.errors == [
        "mp_taxonomy_mismatch:expected=mp_siem_28.0:actual=mp_siem_8.0"
    ]
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "unavailable"


def test_round_trip_failure_is_validation_failure_not_replay_success(
    spec: SemanticRuleSpec,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "rule_orchestration.services.mp_siem.parse_mp_rule",
        lambda _source: MpRuleParseResult(ok=False, errors=["synthetic_parse"]),
    )
    run = MpSiemBackend.run(RuleController.create_bundle(spec), load_mp_siem_28_taxonomy())
    mp = run.bundle.target("mp_siem_28.0")
    assert mp.rule is not None and mp.formula is not None
    assert mp.states.validation.state == "failed"
    assert mp.states.validation.errors == ["mp_ast_round_trip_failed:parse:synthetic_parse"]
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "unavailable"


def test_mp_evidence_cannot_require_normalization_and_rejection_for_same_case(spec: SemanticRuleSpec) -> None:
    variant = RuleController.create_bundle(spec).target("mp_siem_28.0").model_copy(update={
        "expected_events": {"case-x": {}},
        "expected_rejections": ["case-x"],
    })
    with pytest.raises(ValueError, match="mp_evidence_conflict:case-x"):
        variant.check_artifact()
    assert "mp_evidence_conflict" in ERROR_CATALOG
