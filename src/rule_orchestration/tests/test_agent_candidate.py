import hashlib
import json

import pytest
from pydantic import ValidationError

from mp_siem_sdk import MpCaseResult, MpGraphArtifact, MpValidationReport
from rule_orchestration import (
    AgentCandidateRun,
    assemble_agent_candidate,
    replay_synthetic_rubackup_603,
    run_agent_candidate,
)
from rule_orchestration.domain.models.errors import ERROR_CATALOG
from rule_orchestration.domain.models.evidence import EvidenceCorpus
from rule_orchestration.domain.models.rule import SemanticRuleSpec
from rule_orchestration.services.controller import RuleController


Payload = dict[str, object]
Payloads = tuple[Payload, Payload, Payload]


def _payloads(spec: SemanticRuleSpec) -> Payloads:
    """Derive plain JSON mappings, not any package-local agent payload class."""
    payloads: Payloads = (
        {
            "rule_id": spec.rule_id,
            "description": spec.description,
            "extraction": spec.extraction.model_dump(mode="json"),
        },
        {
            "rule_id": spec.rule_id,
            "transformations": [item.model_dump(mode="json") for item in spec.transformations],
        },
        {
            "rule_id": spec.rule_id,
            "event": spec.event.model_dump(mode="json"),
        },
    )
    return json.loads(json.dumps(payloads))


def _run(spec: SemanticRuleSpec, evidence: EvidenceCorpus | None = None) -> AgentCandidateRun:
    parser, normalization, taxonomy = _payloads(spec)
    return run_agent_candidate(
        parser,
        normalization,
        taxonomy,
        evidence=spec.evidence if evidence is None else evidence,
    )


def test_assembler_validates_json_payloads_into_identical_canonical_spec(spec: SemanticRuleSpec) -> None:
    parser, normalization, taxonomy = _payloads(spec)

    assembled = assemble_agent_candidate(parser, normalization, taxonomy, evidence=spec.evidence)

    assert assembled == spec
    assert assembled.content_hash == spec.content_hash
    assert assembled.evidence_hash == spec.evidence_hash
    assert assembled.evidence.cases


def test_assembler_canonicalizes_collection_order(spec: SemanticRuleSpec) -> None:
    parser, normalization, taxonomy = _payloads(spec)
    extraction = parser["extraction"]
    assert isinstance(extraction, dict)
    extraction["captures"] = list(reversed(extraction["captures"]))  # type: ignore[arg-type]
    extraction["applicability"] = list(reversed(extraction["applicability"]))  # type: ignore[arg-type]
    normalization["transformations"] = list(reversed(normalization["transformations"]))  # type: ignore[arg-type]

    assembled = assemble_agent_candidate(parser, normalization, taxonomy, evidence=spec.evidence)

    assert assembled == spec


def test_run_agent_candidate_equals_combined_synthetic_replay(spec: SemanticRuleSpec) -> None:
    run = _run(spec)
    expected = replay_synthetic_rubackup_603()

    assert run.spec == spec
    assert run.mp.bundle.target("mp_siem_28.0").states.validation.state == "passed"
    assert run.native.replay is not None and run.native.replay.ok
    assert run.bundle == expected
    assert run.bundle.target("native").states == expected.target("native").states
    assert run.bundle.target("mp_siem_28.0").states == expected.target("mp_siem_28.0").states
    assert run.bundle.target("native").states.validation.state == "passed"
    assert run.bundle.target("native").states.replay.state == "passed"
    assert run.bundle.target("mp_siem_28.0").states.validation.state == "passed"
    assert run.bundle.target("mp_siem_28.0").states.replay.state == "pending"
    assert run.bundle.target("mp_siem_28.0").states.external.state == "unavailable"


def test_repeated_runs_and_bundle_json_round_trip_are_deterministic(spec: SemanticRuleSpec) -> None:
    first = _run(spec)
    second = _run(spec)

    assert first == second
    assert RuleController.dumps(first.bundle) == RuleController.dumps(second.bundle)
    restored = RuleController.loads(RuleController.dumps(first.bundle))
    assert restored == first.bundle
    assert RuleController.dumps(restored) == RuleController.dumps(first.bundle)


def test_explicit_nonempty_evidence_is_required(spec: SemanticRuleSpec) -> None:
    parser, normalization, taxonomy = _payloads(spec)

    with pytest.raises(ValueError, match="^coordinated_evidence_required$"):
        assemble_agent_candidate(parser, normalization, taxonomy, evidence=None)

    empty = spec.evidence.model_copy(update={"cases": []})
    with pytest.raises(ValueError, match="^coordinated_evidence_empty$"):
        assemble_agent_candidate(parser, normalization, taxonomy, evidence=empty)

    assert {"coordinated_evidence_required", "coordinated_evidence_empty"} <= set(ERROR_CATALOG)


@pytest.mark.parametrize(
    ("payload_index", "source"),
    [(1, "normalization"), (2, "taxonomy")],
)
def test_payload_scope_mismatch_is_rejected(
    spec: SemanticRuleSpec,
    payload_index: int,
    source: str,
) -> None:
    payloads = list(_payloads(spec))
    payloads[payload_index]["rule_id"] = "another.rule"

    with pytest.raises(ValueError, match="coordinated_rule_id_mismatch") as raised:
        assemble_agent_candidate(*payloads, evidence=spec.evidence)

    assert str(raised.value).startswith(f"coordinated_rule_id_mismatch:{source}:")
    assert "coordinated_rule_id_mismatch" in ERROR_CATALOG


def test_closed_payload_shape_is_enforced(spec: SemanticRuleSpec) -> None:
    parser, normalization, taxonomy = _payloads(spec)
    parser["agent_private_field"] = {"not": "part of the coordinated contract"}

    with pytest.raises(ValueError, match="coordinated_payload_invalid") as raised:
        assemble_agent_candidate(parser, normalization, taxonomy, evidence=spec.evidence)

    assert "parser" in str(raised.value)
    assert "agent_private_field" in str(raised.value)
    assert "coordinated_payload_invalid" in ERROR_CATALOG


def test_invalid_capture_and_value_references_use_canonical_errors(spec: SemanticRuleSpec) -> None:
    parser, normalization, taxonomy = _payloads(spec)
    transformations = normalization["transformations"]
    assert isinstance(transformations, list)
    source_text = next(item for item in transformations if item["output"] == "source_text")
    source_text["source"] = {"kind": "capture", "path": "kv.missing"}

    with pytest.raises(ValueError, match="unknown_capture_reference"):
        assemble_agent_candidate(parser, normalization, taxonomy, evidence=spec.evidence)

    parser, normalization, taxonomy = _payloads(spec)
    event = taxonomy["event"]
    assert isinstance(event, dict)
    event["source_ip"] = "account_name"
    with pytest.raises(ValueError, match="event_value_type_mismatch"):
        assemble_agent_candidate(parser, normalization, taxonomy, evidence=spec.evidence)

    event["source_ip"] = "missing_value"
    with pytest.raises(ValueError, match="unknown_value_reference"):
        assemble_agent_candidate(parser, normalization, taxonomy, evidence=spec.evidence)


def test_invalid_operation_and_event_types_are_rejected_by_canonical_models(spec: SemanticRuleSpec) -> None:
    parser, normalization, taxonomy = _payloads(spec)
    transformations = normalization["transformations"]
    assert isinstance(transformations, list)
    source_ip = next(item for item in transformations if item["output"] == "source_ip")
    source_ip["output_type"] = "string"

    with pytest.raises(ValidationError):
        assemble_agent_candidate(parser, normalization, taxonomy, evidence=spec.evidence)

    parser, normalization, taxonomy = _payloads(spec)
    event = taxonomy["event"]
    assert isinstance(event, dict)
    event["importance"] = "critical"
    with pytest.raises(ValidationError):
        assemble_agent_candidate(parser, normalization, taxonomy, evidence=spec.evidence)


def _official_artifact(spec: SemanticRuleSpec) -> tuple[str, MpGraphArtifact, MpValidationReport]:
    formula = "TEXT = 'agent supplied official formula'"
    formula_hash = hashlib.sha256(formula.encode()).hexdigest()
    graph_hash = hashlib.sha256(b'{"official": "graph"}').hexdigest()
    artifact = MpGraphArtifact(
        graph_bytes=b'{"official": "graph"}',
        graph_sha256=graph_hash,
        formula_sha256=formula_hash,
        config_fingerprint="config-test",
        environment_fingerprint="environment-test",
        automatic_fields=frozenset(),
    )
    cases = [
        MpCaseResult(case_id=case.case_id, ok=True, status="normalized")
        for case in spec.evidence.cases
    ]
    report = MpValidationReport(
        ok=True,
        graph_ok=True,
        replay_ok=True,
        formula_sha256=formula_hash,
        graph_sha256=graph_hash,
        config_fingerprint="config-test",
        environment_fingerprint="environment-test",
        cases=cases,
    )
    return formula, artifact, report


def test_supplied_official_artifact_is_not_lowered_or_compiled_again(spec: SemanticRuleSpec) -> None:
    parser, normalization, taxonomy = _payloads(spec)
    formula, artifact, report = _official_artifact(spec)
    run = run_agent_candidate(
        parser,
        normalization,
        taxonomy,
        evidence=spec.evidence,
        mp_artifact=artifact,
        mp_formula=formula,
        mp_validation=report,
    )
    assert run.mp.rule is None
    assert run.mp.formula == formula
    assert run.mp.artifact == artifact
    assert run.mp.bundle.target("mp_siem_28.0").states.validation.state == "passed"
    assert run.mp.bundle.target("mp_siem_28.0").states.replay.state == "passed"
    assert run.native.replay is not None and run.native.replay.ok


def test_supplied_artifact_requires_complete_identity_and_evidence(spec: SemanticRuleSpec) -> None:
    parser, normalization, taxonomy = _payloads(spec)
    formula, artifact, report = _official_artifact(spec)
    with pytest.raises(ValueError, match="coordinated_payload_invalid:mp_artifact"):
        run_agent_candidate(parser, normalization, taxonomy, evidence=spec.evidence, mp_formula=formula)

    incomplete = report.model_copy(update={"cases": report.cases[:-1], "ok": False, "replay_ok": False})
    with pytest.raises(ValueError, match="mp_artifact_not_ready:official_validation"):
        run_agent_candidate(
            parser,
            normalization,
            taxonomy,
            evidence=spec.evidence,
            mp_artifact=artifact,
            mp_formula=formula,
            mp_validation=incomplete,
        )
