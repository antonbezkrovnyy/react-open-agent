from dataclasses import replace

import pytest

from rule_orchestration.domain.models.bundle import RuleBundle
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.engine.native import (
    NativeLoweringError,
    NativeReplayCase,
    NativeReplayReport,
    lower_native,
    replay_native,
)
from rule_orchestration.services.native import NativeBackend, load_mp_siem_28_taxonomy


def _expected_target(time: str, **optional: object) -> dict[str, object]:
    return {
        "time": time,
        "id": "PT_Astra_RuBackup_syslog_603_Pool_group_deleted",
        "event_src.vendor": "astra",
        "event_src.title": "rubackup",
        "event_src.category": "Backup server",
        "action": "remove",
        "object": "resource",
        "status": "success",
        "importance": "info",
        "subject": "account",
        "object.type": "pool group",
        "msgid": "603",
        **optional,
    }


def _report(spec: SemanticRuleSpec) -> NativeReplayReport:
    return replay_native(lower_native(spec, load_mp_siem_28_taxonomy()), spec)


def _by_id(report: NativeReplayReport) -> dict[str, NativeReplayCase]:
    return {case.case_id: case for case in report.cases}


def test_exact_replay_accepts_three_positives_and_three_negatives(spec: SemanticRuleSpec) -> None:
    report = _report(spec)
    assert report.ok is True
    assert report.spec_hash == spec.content_hash
    assert report.evidence_hash == spec.evidence_hash
    assert report.taxonomy_reference_hash == load_mp_siem_28_taxonomy().content_hash
    assert len(report.cases) == 6
    assert [case.case_id for case in report.cases] == [
        "hostname_missing_optional_user_and_src",
        "ipv4_full_aware_timestamp",
        "ipv6_naive_timestamp_with_context",
        "reject_invalid_source_ip",
        "reject_missing_event_time",
        "reject_other_message_id",
    ]
    assert all(case.errors == [] for case in report.cases)


def test_positive_target_events_are_exact_against_28_taxonomy(spec: SemanticRuleSpec) -> None:
    cases = _by_id(_report(spec))

    hostname = cases["hostname_missing_optional_user_and_src"]
    assert hostname.mapping is not None
    assert hostname.mapping.event == _expected_target(
        "2026-12-18T12:00:00Z",
        **{"event_src.hostname": "backup01.example.com"},
    )
    assert "subject.account.name" not in hostname.mapping.event
    assert "src.ip" not in hostname.mapping.event
    assert "event_src.ip" not in hostname.mapping.event

    ipv4 = cases["ipv4_full_aware_timestamp"]
    assert ipv4.mapping is not None
    assert ipv4.mapping.event == _expected_target(
        "2026-12-18T09:34:56Z",
        **{
            "subject.account.name": "admin",
            "src.ip": "192.0.2.10",
            "event_src.ip": "192.0.2.1",
        },
    )

    ipv6 = cases["ipv6_naive_timestamp_with_context"]
    assert ipv6.mapping is not None
    assert ipv6.mapping.event == _expected_target(
        "2026-12-18T09:34:56Z",
        **{
            "subject.account.name": "backup-operator",
            "src.ip": "2001:db8::20",
            "event_src.ip": "2001:db8::1",
        },
    )


def test_positive_neutral_values_and_optional_absence_are_exact(spec: SemanticRuleSpec) -> None:
    cases = _by_id(_report(spec))
    expected_events = {case.case_id: case.expected_event for case in spec.evidence.cases if case.kind == "positive"}

    hostname = cases["hostname_missing_optional_user_and_src"]
    assert hostname.event == expected_events[hostname.case_id]
    assert hostname.values == {
        "event_source": "backup01.example.com",
        "event_time": "2026-12-18T12:00:00+00:00",
    }
    assert "account_name" not in hostname.values
    assert "source_text" not in hostname.values
    assert "source_ip" not in hostname.values
    assert "kv.user" not in hostname.captures
    assert "kv.src" not in hostname.captures

    for case_id in ("ipv4_full_aware_timestamp", "ipv6_naive_timestamp_with_context"):
        case = cases[case_id]
        assert case.event == expected_events[case_id]
        assert case.normalization.ok is True
        assert case.mapping is not None and case.mapping.ok is True


def test_negative_cases_map_to_fixture_error_categories(spec: SemanticRuleSpec) -> None:
    cases = _by_id(_report(spec))

    invalid_ip = cases["reject_invalid_source_ip"]
    assert invalid_ip.expected_error == "invalid_capture"
    assert invalid_ip.normalization.ok is False
    assert invalid_ip.normalization.errors == ["source_ip:invalid_field_type:expected=ip"]
    assert invalid_ip.mapping is None

    missing_time = cases["reject_missing_event_time"]
    assert missing_time.expected_error == "missing_required_value"
    assert missing_time.normalization.ok is False
    assert missing_time.normalization.errors == [
        "parser_context_not_proven:missing_required_fields:eventTime"
    ]
    assert missing_time.mapping is None

    other_id = cases["reject_other_message_id"]
    assert other_id.expected_error == "no_match"
    assert other_id.normalization.ok is False
    assert other_id.normalization.errors == [
        "parser_context_not_proven:not_applicable:signature_id:actual=604"
    ]
    assert other_id.mapping is None


def test_replay_preserves_parser_normalization_and_taxonomy_lineage(spec: SemanticRuleSpec) -> None:
    cases = _by_id(_report(spec))
    for case_id in ("hostname_missing_optional_user_and_src", "ipv4_full_aware_timestamp", "ipv6_naive_timestamp_with_context"):
        case = cases[case_id]
        assert [layer["mode"] for layer in case.normalization.parser_trace] == ["probe", "fullmatch"]
        assert [layer["kind"] for layer in case.normalization.parser_trace] == ["pattern", "codec"]
        assert {item.field for item in case.normalization.lineage} == set(case.normalization.normalized)
        assert case.observation is not None
        assert {item.name for item in case.observation.normalized} == set(case.normalization.normalized)
        assert case.mapping is not None
        assert {item.field for item in case.mapping.lineage} == set(case.mapping.event)

    ipv4 = cases["ipv4_full_aware_timestamp"]
    normalized = {item.field: item for item in ipv4.normalization.lineage}
    assert normalized["source_text"].transform == "split_slash_first"
    assert normalized["source_ip"].transform == "split_slash_first"
    assert normalized["source_ip"].source_values == {"$.src": "192.0.2.10/backup/pool"}
    assert normalized["event_time"].transform == "iso_datetime"
    assert normalized["event_time"].context["timezone"] is None

    mapped = {item.field: item for item in ipv4.mapping.lineage}
    assert mapped["time"].normalized_lineage == normalized["event_time"]
    assert mapped["src.ip"].normalized_lineage == normalized["source_ip"]
    assert mapped["subject.account.name"].normalized_lineage == normalized["account_name"]
    assert mapped["event_src.ip"].normalized_lineage == normalized["event_source"]
    assert mapped["event_src.ip"].condition.format == "ip"
    assert mapped["id"].source_kind == "constant"
    assert mapped["msgid"].constant == "603"


def test_repeated_lowering_and_replay_are_equal(spec: SemanticRuleSpec) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    first_candidate = lower_native(spec, taxonomy)
    second_candidate = lower_native(spec, taxonomy)
    first = replay_native(first_candidate, spec)
    second = replay_native(second_candidate, spec)

    assert first_candidate == second_candidate
    assert first == second
    assert first.ok is True and second.ok is True


def test_run_updates_only_native_states_and_preserves_offline_release(spec: SemanticRuleSpec, bundle: RuleBundle) -> None:
    run = NativeBackend.run(bundle, load_mp_siem_28_taxonomy())
    native = run.bundle.target("native")
    mp = run.bundle.target("mp_siem_28.0")

    assert run.candidate is not None
    assert run.replay is not None and run.replay.ok is True
    assert native.provenance.backend_version == "wp3-native-lowering"
    assert native.release is None
    assert native.states.validation.state == "passed"
    assert native.states.replay.state == "passed"
    assert native.states.external.state == "not_applicable"
    assert mp.rule is not None
    assert mp.states.validation.state == "passed"
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "unavailable"


def test_failed_native_rerun_never_preserves_previous_replay_success(
    spec: SemanticRuleSpec,
    bundle: RuleBundle,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = NativeBackend.run(bundle, load_mp_siem_28_taxonomy())
    assert first.bundle.target("native").states.replay.state == "passed"

    def fail_lowering(*_args):
        raise NativeLoweringError("native_candidate_validation_failed:synthetic_rerun")

    monkeypatch.setattr("rule_orchestration.services.native.lower_native", fail_lowering)
    second = NativeBackend.run(first.bundle, load_mp_siem_28_taxonomy())
    native = second.bundle.target("native")
    assert second.candidate is None and second.replay is None
    assert native.states.validation.state == "failed"
    assert native.states.replay.state == "pending"
    assert native.states.external.state == "not_applicable"


def test_replay_rejects_candidate_from_other_spec_identity(spec: SemanticRuleSpec) -> None:
    candidate = lower_native(spec, load_mp_siem_28_taxonomy())
    changed = spec.model_copy(update={"description": "Changed semantic identity", "content_hash": ""}).identified()
    with pytest.raises(NativeLoweringError, match="native_spec_identity_mismatch"):
        replay_native(candidate, changed)


def test_target_evidence_tampering_produces_stable_replay_mismatch(spec: SemanticRuleSpec) -> None:
    candidate = lower_native(spec, load_mp_siem_28_taxonomy())
    mapping = candidate.taxonomy.mappings[0]
    first = mapping.evidence[0].model_copy(update={"expected_event": {}})
    tampered_mapping = mapping.model_copy(update={"evidence": [first, *mapping.evidence[1:]]})
    tampered_taxonomy = candidate.taxonomy.model_copy(update={
        "mappings": [tampered_mapping],
        "content_hash": "",
    }).identified()
    tampered_candidate = replace(candidate, taxonomy=tampered_taxonomy)

    report = replay_native(tampered_candidate, spec)
    assert report.ok is False
    hostname = _by_id(report)["hostname_missing_optional_user_and_src"]
    assert hostname.ok is False
    assert "native_replay_mismatch:hostname_missing_optional_user_and_src:target_event" in hostname.errors
    assert hostname.errors[0].split(":", 1)[0] == "native_replay_mismatch"
