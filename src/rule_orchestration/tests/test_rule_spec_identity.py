import json
from pathlib import Path

import pytest

from rule_orchestration.domain.models.evidence import EvidenceCorpus
from rule_orchestration.domain.models.operations import StringConversion, ValueReference
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.services.controller import RuleController
from rule_orchestration.services.rubackup import synthetic_rubackup_603_bundle


def test_identity_is_independent_of_collection_order(spec: SemanticRuleSpec) -> None:
    reversed_spec = spec.model_copy(update={
        "extraction": spec.extraction.model_copy(update={
            "envelope": spec.extraction.envelope.model_copy(update={
                "alternatives": list(reversed(spec.extraction.envelope.alternatives)),
            }),
            "captures": list(reversed(spec.extraction.captures)),
            "applicability": list(reversed(spec.extraction.applicability)),
        }),
        "transformations": list(reversed(spec.transformations)),
        "evidence": spec.evidence.model_copy(update={"cases": list(reversed(spec.evidence.cases))}),
        "content_hash": "",
        "evidence_hash": "",
    }).identified()

    assert reversed_spec.content_hash == spec.content_hash
    assert reversed_spec.evidence_hash == spec.evidence_hash
    assert RuleController.dumps(RuleController.create_bundle(reversed_spec)) == RuleController.dumps(
        RuleController.create_bundle(spec)
    )


def test_spec_and_evidence_hash_change_independently(spec: SemanticRuleSpec) -> None:
    changed_meaning = spec.model_copy(update={"description": "Changed semantic description", "content_hash": ""}).identified()
    assert changed_meaning.content_hash != spec.content_hash
    assert changed_meaning.evidence_hash == spec.evidence_hash

    first_case = spec.evidence.cases[0]
    changed_case = first_case.model_copy(update={"raw": first_case.raw + " synthetic suffix"})
    changed_evidence = spec.evidence.model_copy(update={
        "cases": [changed_case, *spec.evidence.cases[1:]],
        "content_hash": "",
    }).identified()
    changed_corpus = spec.model_copy(update={
        "evidence": changed_evidence,
        "content_hash": "",
        "evidence_hash": "",
    }).identified()
    assert changed_corpus.content_hash == spec.content_hash
    assert changed_corpus.evidence_hash != spec.evidence_hash


def test_spec_rejects_value_dependency_cycle(spec: SemanticRuleSpec) -> None:
    operations = [
        *spec.transformations,
        StringConversion(output="loop_a", source=ValueReference(name="loop_b"), required=True),
        StringConversion(output="loop_b", source=ValueReference(name="loop_a"), required=True),
    ]
    data = spec.model_copy(update={"transformations": operations, "content_hash": "", "evidence_hash": ""}).model_dump(
        mode="json"
    )
    with pytest.raises(ValueError, match="value_dependency_cycle"):
        SemanticRuleSpec.model_validate(data)


def test_spec_rejects_wrong_event_value_type(spec: SemanticRuleSpec) -> None:
    data = spec.model_copy(update={
        "event": spec.event.model_copy(update={"source_ip": "account_name"}),
        "content_hash": "",
        "evidence_hash": "",
    }).model_dump(mode="json")
    with pytest.raises(ValueError, match="event_value_type_mismatch"):
        SemanticRuleSpec.model_validate(data)


def test_spec_rejects_operation_input_type_mismatch(spec: SemanticRuleSpec) -> None:
    operations = [
        *spec.transformations,
        StringConversion(output="bad_ip_to_string", source=ValueReference(name="source_ip"), required=False),
    ]
    data = spec.model_copy(update={"transformations": operations, "content_hash": "", "evidence_hash": ""}).model_dump(
        mode="json"
    )
    with pytest.raises(ValueError, match="operation_input_type_mismatch"):
        SemanticRuleSpec.model_validate(data)


def test_serialized_hashes_cannot_be_tampered_with(spec: SemanticRuleSpec) -> None:
    data = spec.model_dump(mode="json")
    data["description"] = "Tampered without recomputing identity"
    with pytest.raises(ValueError, match="spec_content_hash_mismatch"):
        SemanticRuleSpec.model_validate(data)

    evidence_data = spec.evidence.model_dump(mode="json")
    evidence_data["cases"][0]["raw"] = "tampered"
    with pytest.raises(ValueError, match="evidence_content_hash_mismatch"):
        EvidenceCorpus.model_validate(evidence_data)

    data = spec.model_dump(mode="json")
    data["evidence_hash"] = "0" * 64
    with pytest.raises(ValueError, match="spec_evidence_hash_mismatch"):
        SemanticRuleSpec.model_validate(data)


def test_json_round_trip_is_deterministic_and_schema_versioned(spec: SemanticRuleSpec) -> None:
    bundle = RuleController.create_bundle(spec)
    first = RuleController.dumps(bundle)
    restored = RuleController.loads(first)
    second = RuleController.dumps(restored)

    assert first == second
    assert restored == bundle
    document = json.loads(first)
    assert document["schema_version"] == 1
    assert document["spec"]["schema_version"] == 1
    assert document["spec"]["evidence"]["schema_version"] == 1
    assert first.endswith("\n")


def test_rubackup_json_golden_is_byte_stable(spec: SemanticRuleSpec) -> None:
    golden = Path(__file__).parent / "fixtures" / "rubackup_603" / "v1.bundle.json"
    assert RuleController.dumps(synthetic_rubackup_603_bundle()) == golden.read_text(encoding="utf-8")
