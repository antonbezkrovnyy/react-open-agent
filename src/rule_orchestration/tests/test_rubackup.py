from rule_orchestration.domain.models.bundle import (
    MpSiemVariant,
    NativeLegacyReference,
    NativeReleaseIdentities,
    NativeVariant,
)
from rule_orchestration.domain.models.operations import IpConversion, IsoDateTimeConversion, SplitAndIndex, StringConversion
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.services.controller import RuleController
from rule_orchestration.services.rubackup import synthetic_rubackup_603_bundle


def test_synthetic_fixture_is_explicitly_not_vendor_confirmed(spec: SemanticRuleSpec) -> None:
    provenance = spec.evidence.provenance
    assert provenance.kind == "synthetic_non_vendor_confirmed"
    assert provenance.vendor_confirmed is False
    assert "not vendor-confirmed" in provenance.note
    assert len(spec.evidence.cases) == 6


def test_rubackup_extraction_and_operations_are_closed_and_typed(spec: SemanticRuleSpec) -> None:
    assert spec.extraction.envelope.kind == "probe_envelope"
    assert spec.extraction.body.kind == "cef"
    assert spec.extraction.envelope.remainder == "cef"
    assert [item.format for item in spec.extraction.envelope.alternatives] == ["hostname", "ipv4", "ipv6"]
    assert spec.extraction.body.extension.pair_separator == " "
    assert spec.extraction.body.extension.key_value_separator == "="
    assert spec.extraction.body.extension.quote == ""

    operations = {item.output: item for item in spec.transformations}
    assert isinstance(operations["account_name"], StringConversion)
    assert isinstance(operations["source_text"], SplitAndIndex)
    assert operations["source_text"].delimiter == "/"
    assert operations["source_text"].index == 0
    assert isinstance(operations["source_ip"], IpConversion)
    assert isinstance(operations["event_time"], IsoDateTimeConversion)
    assert operations["event_time"].naive == "require_context_timezone"
    assert operations["event_time"].aware == "preserve_offset"

    for path in spec.capture_paths():
        assert not path.startswith("$")
        assert "[" not in path
        assert path.count(".") == 1


def test_shared_semantics_have_no_mp_assignments_or_target_fields(spec: SemanticRuleSpec) -> None:
    serialized = spec.model_dump_json()
    for target_only in ("subject.account.name", "src.ip", "event_src.", "KEYVALUE(", "csv(", "action =", "object.type"):
        assert target_only not in serialized
    assert spec.event.operation == "delete"
    assert spec.event.object_kind == "pool_group"
    assert spec.event.product == "Astra RuBackup"


def test_positive_evidence_is_directly_consumable_by_later_native_lowering(spec: SemanticRuleSpec) -> None:
    by_id = {item.case_id: item for item in spec.evidence.cases}
    ipv4 = by_id["ipv4_full_aware_timestamp"]
    assert ipv4.kind == "positive"
    assert ipv4.raw.startswith("192.0.2.1 RuBackup: CEF:0|RuBackup|RuBackup|1.0|603|")
    assert ipv4.expected_values["source_text"] == "192.0.2.10"
    assert ipv4.expected_event.account_name == "admin"

    ipv6 = by_id["ipv6_naive_timestamp_with_context"]
    assert ipv6.context.timezone == "Europe/Moscow"
    assert ipv6.expected_values["event_time"] == "2026-12-18T12:34:56+03:00"

    hostname = by_id["hostname_missing_optional_user_and_src"]
    assert "kv.user" not in hostname.expected_captures
    assert "kv.src" not in hostname.expected_captures
    assert "account_name" not in hostname.expected_values
    assert "source_ip" not in hostname.expected_values
    assert hostname.expected_event.account_name is None
    assert hostname.expected_event.source_ip is None

    assert by_id["reject_other_message_id"].expected_error == "no_match"
    assert by_id["reject_invalid_source_ip"].expected_error == "invalid_capture"
    assert by_id["reject_missing_event_time"].expected_error == "missing_required_value"


def test_mp_target_is_28_with_separate_syntax_and_taxonomy_hashes(spec: SemanticRuleSpec) -> None:
    bundle = RuleController.create_bundle(
        spec,
        mp_syntax_hash="a" * 64,
        mp_taxonomy_hash="b" * 64,
    )
    mp = bundle.target("mp_siem_28.0")
    assert isinstance(mp, MpSiemVariant)
    assert mp.target == "mp_siem_28.0"
    assert mp.syntax_reference.version == "28.0"
    assert mp.syntax_reference.content_hash == "a" * 64
    assert mp.taxonomy_reference_hash == "b" * 64
    assert mp.syntax_reference.content_hash != mp.taxonomy_reference_hash
    assert mp.states.external.state == "unavailable"


def test_native_legacy_reference_is_explicit_and_not_mp_target(spec: SemanticRuleSpec) -> None:
    bundle = RuleController.create_bundle(
        spec,
        native_legacy_reference=NativeLegacyReference(identifier="mp_siem_8.0", content_hash="c" * 64),
    )
    native = bundle.target("native")
    assert isinstance(native, NativeVariant)
    assert native.legacy_reference is not None
    assert native.legacy_reference.identifier == "mp_siem_8.0"
    assert native.legacy_reference.content_hash == "c" * 64
    assert bundle.target("mp_siem_28.0").target == "mp_siem_28.0"


def test_native_release_identities_round_trip_when_publication_exists(spec: SemanticRuleSpec) -> None:
    release = NativeReleaseIdentities(
        parser_release=3,
        normalization_release=2,
        taxonomy_release=1,
        parser_content_hash="parser-hash",
        normalization_content_hash="normalization-hash",
        taxonomy_content_hash="taxonomy-hash",
    )
    bundle = RuleController.create_bundle(spec, native_release=release)
    restored = RuleController.loads(RuleController.dumps(bundle))
    native = restored.target("native")
    assert isinstance(native, NativeVariant)
    assert native.release == release
    assert native.release.parser_release == 3
    assert native.states.validation.state == "pending"


def test_default_bundle_is_an_offline_candidate() -> None:
    bundle = synthetic_rubackup_603_bundle()
    native = bundle.target("native")
    mp = bundle.target("mp_siem_28.0")
    assert native.release is None
    assert native.legacy_reference is None
    assert native.states.validation.state == "pending"
    assert native.states.replay.state == "pending"
    assert native.states.external.state == "not_applicable"
    assert mp.syntax_reference.content_hash is None
    assert mp.taxonomy_reference_hash == "46690162f81b263d3a8e3b09b63e2aa202af0a52498616eff3e9173ec4e05972"
    assert mp.rule is not None
    assert mp.formula is not None
    assert mp.states.validation.state == "passed"
    assert mp.states.replay.state == "pending"
    assert mp.states.external.state == "unavailable"
