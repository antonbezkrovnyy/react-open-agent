from importlib.resources import files

import pytest

from normalization_agent.engine.validate import validate_normalization
from parser_agent.engine import validate_snapshot
from rule_orchestration.domain.models.extraction import CaptureDefinition
from rule_orchestration.domain.models.operations import (
    CaptureReference,
    SplitAndIndex,
    StringConversion,
    ValueReference,
)
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.engine.native import (
    NATIVE_BACKEND_VERSION,
    NativeLoweringError,
    NativeUnsupportedError,
    lower_native,
)
from rule_orchestration.services.controller import RuleController
from rule_orchestration.services.native import NativeBackend, load_mp_siem_28_taxonomy
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.mapping import validate_mapping


def test_lower_builds_real_validated_native_artifacts(spec: SemanticRuleSpec) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    candidate = lower_native(spec, taxonomy)

    assert candidate.backend_version == NATIVE_BACKEND_VERSION
    assert candidate.spec_hash == spec.content_hash
    assert candidate.evidence_hash == spec.evidence_hash
    assert candidate.taxonomy_reference_hash == taxonomy.content_hash
    assert candidate.parser.version == 0
    assert candidate.normalization.version == 0
    assert candidate.taxonomy.version == 0
    assert candidate.taxonomy.taxonomy == "mp_siem_28.0"
    assert candidate.taxonomy.content_hash != taxonomy.content_hash

    envelope, cef = candidate.parser.parsers[0].layers
    assert envelope.mode == "probe"
    assert envelope.composite == "RUBACKUP_603_ENVELOPE"
    assert cef.mode == "fullmatch"
    assert cef.codec == "cef"
    assert cef.source.layer == "envelope"
    assert cef.source.path == "/$remainder"

    implementations = {item.implementation for item in candidate.normalization.transforms}
    assert implementations == {"split_slash_first_v1", "iso_datetime_v1"}
    rules = {item.field: item for item in candidate.normalization.normalization_profiles[0].rules}
    assert rules["source_text"].source == "transform:split_slash_first:$.src"
    assert rules["source_ip"].source == "transform:split_slash_first:$.src"
    assert rules["event_time"].source == "transform:iso_datetime:$.eventTime"
    assert rules["account_name"].required is False
    assert rules["source_text"].required is False
    assert rules["source_ip"].required is False

    mapping = candidate.taxonomy.mappings[0]
    assert mapping.taxonomy == "mp_siem_28.0"
    assert mapping.normalization_release == 0
    assert len(mapping.evidence) == 3
    assert [rule.target for rule in mapping.mappings] == [
        "time",
        "id",
        "event_src.vendor",
        "event_src.title",
        "event_src.category",
        "action",
        "object",
        "status",
        "importance",
        "subject",
        "subject.account.name",
        "object.type",
        "src.ip",
        "event_src.ip",
        "event_src.hostname",
        "msgid",
    ]
    assert mapping.unused_normalized_reasons["source_text"]

    assert validate_snapshot(candidate.parser)["ok"] is True
    assert validate_normalization(candidate.parser, candidate.normalization) == []
    normalized_fields = {
        field.name
        for case in mapping.evidence
        for field in case.input.normalized
    }
    assert validate_mapping(mapping, candidate.taxonomy, normalized_fields) == []


def test_lowering_is_deterministic(spec: SemanticRuleSpec) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    first = lower_native(spec, taxonomy)
    second = lower_native(spec, taxonomy)

    assert first == second
    assert first.parser.content_hash() == second.parser.content_hash()
    assert first.normalization.content_hash() == second.normalization.content_hash()
    assert first.taxonomy.content_hash == second.taxonomy.content_hash


def test_coordinated_loader_uses_only_28_snapshot() -> None:
    snapshot = load_mp_siem_28_taxonomy()
    assert snapshot.taxonomy == "mp_siem_28.0"
    assert snapshot.content_hash == snapshot.compute_content_hash()
    assert snapshot.fields
    assert snapshot.values
    assert snapshot.mappings == []


def test_legacy_80_reference_is_rejected_explicitly(spec: SemanticRuleSpec) -> None:
    resource = files("taxonomy_agent.reference").joinpath("mp_siem_8.0.json")
    legacy = TaxonomySnapshot.model_validate_json(resource.read_text(encoding="utf-8")).identified()
    with pytest.raises(
        NativeUnsupportedError,
        match="native_taxonomy_mismatch:expected=mp_siem_28.0:actual=mp_siem_8.0",
    ) as raised:
        lower_native(spec, legacy)
    assert raised.value.code.split(":", 1)[0] == "native_taxonomy_mismatch"


def test_value_chaining_that_native_rules_cannot_represent_is_unsupported(spec: SemanticRuleSpec) -> None:
    operation = StringConversion(
        output="derived_account_name",
        source=ValueReference(name="source_text"),
        required=False,
    )
    changed = spec.model_copy(update={
        "transformations": [*spec.transformations, operation],
        "content_hash": "",
        "evidence_hash": "",
    }).identified()
    with pytest.raises(
        NativeUnsupportedError,
        match="native_unsupported_operation:string:value:source_text",
    ) as raised:
        lower_native(changed, load_mp_siem_28_taxonomy())
    assert raised.value.code.split(":", 1)[0] == "native_unsupported_operation"


def test_standalone_split_cannot_silently_drop_empty_part_contract(spec: SemanticRuleSpec) -> None:
    operation = SplitAndIndex(output="orphan_split", source=CaptureReference(path="kv.src"), required=False)
    changed = spec.model_copy(update={
        "transformations": [*spec.transformations, operation],
        "content_hash": "",
        "evidence_hash": "",
    }).identified()
    with pytest.raises(
        NativeUnsupportedError,
        match="native_unsupported_operation:split_and_index:orphan_split:empty_part_requires_ip_consumer",
    ):
        lower_native(changed, load_mp_siem_28_taxonomy())


def test_unknown_capture_namespace_is_unsupported(spec: SemanticRuleSpec) -> None:
    captures = [
        *spec.extraction.captures,
        CaptureDefinition(path="other.user", description="Unsupported capture namespace", required=False),
    ]
    operations = [
        item.model_copy(update={"source": CaptureReference(path="other.user")})
        if item.output == "account_name" else item
        for item in spec.transformations
    ]
    changed = spec.model_copy(update={
        "extraction": spec.extraction.model_copy(update={"captures": captures}),
        "transformations": operations,
        "content_hash": "",
        "evidence_hash": "",
    }).identified()
    with pytest.raises(NativeUnsupportedError, match="native_unsupported_capture:other.user") as raised:
        lower_native(changed, load_mp_siem_28_taxonomy())
    assert raised.value.code.split(":", 1)[0] == "native_unsupported_capture"


def test_native_capture_name_collision_is_unsupported(spec: SemanticRuleSpec) -> None:
    captures = [
        *spec.extraction.captures,
        CaptureDefinition(path="kv.name", description="Collides with the CEF event name", required=False),
    ]
    operations = [
        item.model_copy(update={"source": CaptureReference(path="kv.name")})
        if item.output == "account_name" else item
        for item in spec.transformations
    ]
    changed = spec.model_copy(update={
        "extraction": spec.extraction.model_copy(update={"captures": captures}),
        "transformations": operations,
        "content_hash": "",
        "evidence_hash": "",
    }).identified()
    with pytest.raises(NativeUnsupportedError, match="native_capture_collision:name:cef.name:kv.name") as raised:
        lower_native(changed, load_mp_siem_28_taxonomy())
    assert raised.value.code.split(":", 1)[0] == "native_capture_collision"


def test_existing_parser_gate_failure_is_typed(spec: SemanticRuleSpec) -> None:
    positive = next(item for item in spec.evidence.cases if item.kind == "positive")
    captures = {**positive.expected_captures, "cef.device_version": "wrong-version"}
    changed_case = positive.model_copy(update={"expected_captures": captures})
    cases = [changed_case if item.case_id == positive.case_id else item for item in spec.evidence.cases]
    changed = spec.model_copy(update={
        "evidence": spec.evidence.model_copy(update={"cases": cases, "content_hash": ""}),
        "content_hash": "",
        "evidence_hash": "",
    }).identified()
    with pytest.raises(NativeLoweringError, match="native_candidate_validation_failed:parser") as raised:
        lower_native(changed, load_mp_siem_28_taxonomy())
    assert raised.value.code.split(":", 1)[0] == "native_candidate_validation_failed"


def test_run_records_unsupported_without_touching_mp_target(spec: SemanticRuleSpec) -> None:
    operation = StringConversion(
        output="derived_account_name",
        source=ValueReference(name="source_text"),
        required=False,
    )
    changed = spec.model_copy(update={
        "transformations": [*spec.transformations, operation],
        "content_hash": "",
        "evidence_hash": "",
    }).identified()
    bundle = RuleController.create_bundle(changed)

    run = NativeBackend.run(bundle, load_mp_siem_28_taxonomy())
    assert run.candidate is None
    assert run.replay is None
    assert run.bundle.target("native").states.validation.state == "unsupported"
    assert run.bundle.target("native").states.validation.errors == [
        "native_unsupported_operation:string:value:source_text"
    ]
    assert run.bundle.target("mp_siem_28.0").states.validation.state == "pending"
