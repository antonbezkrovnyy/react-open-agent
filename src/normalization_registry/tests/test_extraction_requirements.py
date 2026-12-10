import pytest

from normalization_registry.extraction import (
    ExtractionRequirement,
    accept_requirement,
    activate_requirement,
    implement_requirement,
    propose_requirement,
    regression_pass_requirement,
)
from parser_registry.engine import build_snapshot, validate_snapshot
from parser_registry.domain import Atom, Composite, FieldSpec, Literal, ParserDefinition, make_layer


RAW = "denied 22"


def parser_snapshots():
    base = build_snapshot(
        literals=[
            Literal(name="ACTION", values=["denied"], negative_examples=["allowed"], description="Action"),
            Literal(name="SP", values=[" "], negative_examples=["\t"], description="Space"),
        ],
        atoms=[Atom(name="COUNT", pattern=r"[0-9]+", positive_examples=["22"], negative_examples=["many"], description="Count")],
        composites=[Composite(
            name="ACTION_COUNT",
            syntax="tree",
            pattern="%{ACTION:action}%{SP}%{COUNT}",
            positive_examples=[RAW],
            negative_examples=["allowed 22"],
            description="Action and uncaptured count",
        )],
        parsers=[ParserDefinition(
            parser_id="test.count",
            family="test",
            layers=[make_layer(id="root", composite="ACTION_COUNT")],
            required_fields=["action"],
            record_schema=[FieldSpec(name="action", source="$.action", description="Action")],
            evidence=[{"raw": RAW, "expected": {"action": "denied"}}],
            negative_evidence=["allowed 22"],
            description="Base parser without count capture",
        )],
        family_descriptions={"test": "Requirements"},
    )
    composite = base.composites[0].model_copy(update={"pattern": "%{ACTION:action}%{SP}%{COUNT:count}"})
    parser = base.parsers[0].model_copy(update={
        "required_fields": ["action", "count"],
        "record_schema": [
            base.parsers[0].record_schema[0],
            FieldSpec(name="count", source="$.count", type="integer", description="Extracted count"),
        ],
        "evidence": [base.parsers[0].evidence[0].model_copy(update={"expected": {"action": "denied", "count": "22"}})],
    })
    implemented = build_snapshot(base, composites=[composite], parsers=[parser]).model_copy(update={"version": 1})
    return base, implemented


def requirement(base_release=0) -> ExtractionRequirement:
    return ExtractionRequirement(
        family_id="test",
        parser_id="test.count",
        field="count",
        expected_contract={"type": "integer", "nullable": False, "minimum": 0, "maximum": 65535},
        evidence={"sample_rows": [RAW], "coverage": 1.0},
        golden_tests=[{"raw": RAW, "expected": {"count": "22"}}],
        impact={"blocked_records": 10, "family_volume": 100, "consumer": "detection.count_required", "priority": "high"},
        base_parser_release=base_release,
    )


def test_extraction_requirement_full_versioned_lifecycle(postgres_registry):

    base, implemented = parser_snapshots()
    assert validate_snapshot(implemented)["ok"] is True
    proposed = propose_requirement(base, requirement())
    assert proposed["ok"] is True
    artifact = proposed["requirement"]
    assert artifact["status"] == "evidence_validated"
    assert artifact["revision"] == 1
    assert artifact["history"][0]["to_status"] == "evidence_validated"

    duplicate = propose_requirement(base, requirement())
    assert duplicate["ok"] is True
    assert duplicate["deduplicated"] is True
    assert duplicate["requirement"]["requirement_id"] == artifact["requirement_id"]

    accepted = accept_requirement(artifact["requirement_id"], "Human accepted")
    assert accepted["requirement"]["status"] == "accepted"
    assert accept_requirement(artifact["requirement_id"])["ok"] is False
    implemented_result = implement_requirement(artifact["requirement_id"], implemented)
    assert implemented_result["requirement"]["status"] == "implemented"
    assert implemented_result["requirement"]["parser_release"] == 1
    regressed = regression_pass_requirement(artifact["requirement_id"], implemented)
    assert regressed["requirement"]["status"] == "regression_passed"
    activated = activate_requirement(artifact["requirement_id"], implemented)
    assert activated["requirement"]["status"] == "active"
    assert activated["requirement"]["revision"] == 5
    assert [event["to_status"] for event in activated["requirement"]["history"]] == [
        "evidence_validated",
        "accepted",
        "implemented",
        "regression_passed",
        "active",
    ]


def test_storage_rejects_lifecycle_shortcuts_and_payload_mutation(postgres_registry):
    from normalization_registry import storage as normalization_storage
    from normalization_registry.extraction import RequirementTransition

    base, implemented = parser_snapshots()
    proposed = propose_requirement(base, requirement())
    requirement_id = proposed["requirement"]["requirement_id"]
    current = normalization_storage.get_requirement(requirement_id)["requirement"]
    shortcut = current.model_copy(update={
        "status": "active",
        "revision": current.revision + 1,
        "history": [*current.history, RequirementTransition(
            from_status=current.status,
            to_status="active",
            at="2026-12-05T00:00:00+00:00",
            parser_release=current.parser_release,
        )],
    })
    assert normalization_storage.update_requirement(shortcut)["error"] == "invalid_requirement_transition"
    assert normalization_storage.get_requirement(requirement_id)["requirement"].status == "evidence_validated"

    accept_requirement(requirement_id)
    accepted = normalization_storage.get_requirement(requirement_id)["requirement"]
    mutated = accepted.model_copy(update={
        "status": "implemented",
        "parser_release": implemented.version,
        "revision": accepted.revision + 1,
        "evidence": accepted.evidence.model_copy(update={"sample_rows": ["forged"]}),
        "history": [*accepted.history, RequirementTransition(
            from_status="accepted",
            to_status="implemented",
            at="2026-12-05T00:00:00+00:00",
            parser_release=implemented.version,
        )],
    })
    assert normalization_storage.update_requirement(mutated)["error"] == "requirement_payload_mutation_forbidden"
    assert normalization_storage.get_requirement(requirement_id)["requirement"].status == "accepted"


def test_pre_gates_reject_unproven_duplicate_and_semantic_payload(postgres_registry):
    base, implemented = parser_snapshots()
    invalid = ExtractionRequirement.model_validate({
        **requirement().model_dump(mode="json"),
        "golden_tests": [{"raw": RAW, "expected": {"count": "23"}}],
    })
    result = propose_requirement(base, invalid)
    assert result["ok"] is False
    assert "expected_value_not_in_raw" in result["errors"]

    low_coverage = ExtractionRequirement.model_validate({
        **requirement().model_dump(mode="json"),
        "evidence": {"sample_rows": [RAW], "coverage": 0.2},
    })
    assert "coverage_below_threshold" in propose_requirement(base, low_coverage)["errors"]
    stale = propose_requirement(base.model_copy(update={"version": 2}), requirement())
    assert "base_parser_release_mismatch" in stale["errors"]

    with pytest.raises(ValueError):
        ExtractionRequirement.model_validate({
            **requirement().model_dump(mode="json"),
            "class": "authentication_failure",
        })


def test_conflicting_requirement_is_rejected_instead_of_silently_deduplicated(postgres_registry):
    from normalization_registry import storage as normalization_storage

    base, implemented = parser_snapshots()
    original = propose_requirement(base, requirement())
    assert original["ok"] is True
    changed = ExtractionRequirement.model_validate({
        **requirement().model_dump(mode="json"),
        "expected_contract": {
            **requirement().expected_contract.model_dump(mode="json"),
            "grammar": "%{COUNT:count}",
        },
    })
    conflict = propose_requirement(base, changed)
    assert conflict["ok"] is False
    assert conflict["error"] == "requirement_conflict"
    assert conflict["existing_requirement_id"] == original["requirement"]["requirement_id"]
    stored = normalization_storage.list_requirements()
    assert len(stored) == 1
    assert stored[0]["expected_contract"]["grammar"] == ""
    assert stored[0]["status"] == "evidence_validated"


def test_implementation_requires_new_release_and_real_capture(postgres_registry):
    base, implemented = parser_snapshots()
    proposed = propose_requirement(base, requirement())
    requirement_id = proposed["requirement"]["requirement_id"]
    accept_requirement(requirement_id)
    same_release = implement_requirement(requirement_id, base)
    assert same_release["error"] == "new_parser_release_required"
    broken = implemented.model_copy(update={
        "parsers": [implemented.parsers[0].model_copy(update={
            "record_schema": [field for field in implemented.parsers[0].record_schema if field.name != "count"],
            "required_fields": ["action"],
        })],
    })
    assert implement_requirement(requirement_id, broken)["error"] == "required_field_not_in_output_contract"


def test_capture_decomposition_requires_grammar_and_preserves_source(postgres_registry):
    from normalization_registry.tests.examples.solaris_normalization import ACCEPTED, solaris_release

    implemented = solaris_release()
    parser = next(item for item in implemented.parsers if item.parser_id == ACCEPTED)
    base_parser = parser.model_copy(update={
        "required_fields": [name for name in parser.required_fields if name != "protocol_revision"],
        "record_schema": [field for field in parser.record_schema if field.name != "protocol_revision"],
    })
    base = implemented.model_copy(update={
        "parsers": [base_parser if item.parser_id == ACCEPTED else item for item in implemented.parsers],
    })
    implemented = implemented.model_copy(update={"version": base.version + 1})
    raw = parser.evidence[0].raw
    requirement = ExtractionRequirement(
        family_id=parser.family,
        parser_id=ACCEPTED,
        field="protocol_revision",
        expected_contract={
            "type": "integer",
            "nullable": False,
            "grammar": "^ssh([12])$ -> group(1)",
            "source_capture": "$.protocol_token",
            "keep_raw": True,
        },
        evidence={"sample_rows": [raw], "coverage": 1.0},
        golden_tests=[{"raw": raw, "expected": {"protocol_revision": "2"}}],
        impact={"blocked_records": 1, "family_volume": 1, "consumer": "detection.sshv1_forbidden"},
        base_parser_release=base.version,
    )
    proposed = propose_requirement(base, requirement)
    assert proposed["ok"] is True
    requirement_id = proposed["requirement"]["requirement_id"]
    accept_requirement(requirement_id)

    wrong_type = implemented.model_copy(update={
        "parsers": [item.model_copy(update={
            "record_schema": [field.model_copy(update={"type": "string"}) if field.name == "protocol_revision" else field for field in item.record_schema],
        }) if item.parser_id == ACCEPTED else item for item in implemented.parsers],
    })
    assert implement_requirement(requirement_id, wrong_type)["error"] == "output_contract_type_mismatch"

    removed_token = implemented.model_copy(update={
        "parsers": [item.model_copy(update={
            "record_schema": [field for field in item.record_schema if field.name != "protocol_token"],
        }) if item.parser_id == ACCEPTED else item for item in implemented.parsers],
    })
    assert implement_requirement(requirement_id, removed_token)["error"] == "raw_capture_not_preserved"
    assert implement_requirement(requirement_id, implemented)["ok"] is True


def test_capture_decomposition_contract_rejects_missing_grammar_or_raw_preservation():
    from normalization_registry.extraction import ExpectedFieldContract

    with pytest.raises(ValueError, match="grammar_required_for_capture_decomposition"):
        ExpectedFieldContract(type="integer", source_capture="$.protocol_token", keep_raw=True)
    with pytest.raises(ValueError, match="raw_capture_must_be_preserved"):
        ExpectedFieldContract(type="integer", grammar="^ssh([12])$", source_capture="$.protocol_token")


def test_agent_request_extraction_uses_typed_requirement_and_parser_feedback(postgres_registry, monkeypatch):
    from normalization_registry import agent as normalization_agent
    from langchain_core.messages import AIMessage
    from normalization_registry.schemas import NormalizationSnapshot
    from normalization_registry.workbench import normalization_work

    base, implemented = parser_snapshots()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            request = next(item for item in captured["tools"] if item.name == "request_extraction")
            result = request.invoke({
                "summary": "Нужен синтаксический capture count",
                "requirement": {
                    "field": "count",
                    "expected_contract": {"type": "integer", "nullable": False},
                    "evidence": {"sample_rows": [RAW], "coverage": 1.0},
                    "golden_tests": [{"raw": RAW, "expected": {"count": "22"}}],
                    "impact": {"blocked_records": 1, "family_volume": 1, "consumer": "detection.count_required", "priority": "high"},
                },
            })
            assert result["ok"] is True
            assert result["target_agent"] == "parser"
            captured["result"] = result
            from normalization_registry.agent.response import NormalizationResponse
            response = NormalizationResponse(
                decision="blocked",
                parser_id="test.count",
                reason="Extraction requirement created.",
                limitations=["Parser must provide the missing capture."],
            )
            return {"messages": [AIMessage(content=response.model_dump_json())]}

    monkeypatch.setattr(normalization_agent, "make_model", lambda: object())
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None: captured.setdefault("tools", tools) and FakeAgent())
    normalization_agent.suggest(
        "Запроси capture count",
        RAW,
        "test.count",
        normalization_work(NormalizationSnapshot(), "test.count"),
        parser_snapshot=base,
        normalization_snapshot=NormalizationSnapshot(),
    )
    artifact = captured["result"]["requirement"]
    assert artifact["status"] == "evidence_validated"
    incoming = postgres_registry.list_feedback(None, agent="parser", inbox=True)
    linked = next(item for item in incoming if item["details"].get("requirement_id") == artifact["requirement_id"])
    assert linked["target_agent"] == "parser"
    assert linked["details"]["parser_id"] == "test.count"
    from normalization_registry.feedback import list_feedback
    outgoing = next(item for item in list_feedback("open", category="extraction_requirement") if item["details"].get("requirement_id") == artifact["requirement_id"])
    assert outgoing["target_agent"] == "parser"
    assert outgoing["details"]["parser_id"] == "test.count"


def test_workspace_requirement_is_linked_to_parser_inbox(postgres_registry):
    from web.server.normalization_service import NormalizationRegistryService

    base, implemented = parser_snapshots()
    service = NormalizationRegistryService()
    service._parser_snapshot = base
    result = service.create_requirement({
        "parser_id": "test.count",
        "field": "count",
        "expected_contract": {"type": "integer", "nullable": False},
        "evidence": {"sample_rows": [RAW], "coverage": 1.0},
        "golden_tests": [{"raw": RAW, "expected": {"count": "22"}}],
        "impact": {"blocked_records": 1, "family_volume": 1, "consumer": "detection.count_required", "priority": "high"},
    })
    assert result["ok"] is True
    assert result["target_agent"] == "parser"
    requirement_id = result["requirement"]["requirement_id"]
    inbox = postgres_registry.list_feedback(None, agent="parser", target_agent="parser", inbox=True)
    assert any(item["details"].get("requirement_id") == requirement_id for item in inbox)


def test_requirement_impact_requires_consumer_and_consistent_volume():
    from normalization_registry.extraction import RequirementImpact

    with pytest.raises(ValueError, match="consumer"):
        RequirementImpact.model_validate({
            "blocked_records": 1,
            "family_volume": 1,
            "priority": "normal",
        })
    with pytest.raises(ValueError, match="blocked_records_cannot_exceed_family_volume"):
        RequirementImpact(
            blocked_records=10,
            family_volume=1,
            consumer="detection.count_required",
        )
    valid = RequirementImpact(
        blocked_records=1,
        family_volume=10,
        consumer="detection.count_required",
    )
    assert valid.consumer == "detection.count_required"


def test_rejection_requires_reason_and_records_transition(postgres_registry):
    from normalization_registry.extraction import reject_requirement

    base, implemented = parser_snapshots()
    proposed = propose_requirement(base, requirement())
    requirement_id = proposed["requirement"]["requirement_id"]
    assert reject_requirement(requirement_id, "")["error"] == "rejection_note_required"
    rejected = reject_requirement(requirement_id, "accepted_no_change: поле уже не нужно consumer")
    assert rejected["ok"] is True
    assert rejected["requirement"]["status"] == "rejected"
    assert rejected["requirement"]["revision"] == 2
    assert rejected["requirement"]["history"][-1]["note"].startswith("accepted_no_change")


def test_requirements_expose_stale_active_parser_release_without_rewrite(postgres_registry):
    from normalization_registry import storage as normalization_storage
    from web.server.normalization_service import NormalizationRegistryService

    base, implemented = parser_snapshots()
    proposed = propose_requirement(base, requirement())
    requirement_id = proposed["requirement"]["requirement_id"]
    accept_requirement(requirement_id)
    implement_requirement(requirement_id, implemented)
    regression_pass_requirement(requirement_id, implemented)
    activate_requirement(requirement_id, implemented)

    service = NormalizationRegistryService()
    service._parser_snapshot = implemented
    current = service.requirements()
    assert current["items"][0]["stale_active"] is False
    service._parser_snapshot = implemented.model_copy(update={"version": 2})
    stale = service.requirements()["items"][0]
    assert stale["stale_active"] is True
    assert stale["parser_release"] == 1
    assert stale["current_parser_release"] == 2
    assert normalization_storage.get_requirement(requirement_id)["requirement"].status == "active"
    revalidated = service.requirement_action(requirement_id, "revalidate", "Проверить новый parser release")
    assert revalidated["ok"] is True
    assert revalidated["requirement"]["status"] == "accepted"
    assert revalidated["requirement"]["revision"] == 6
    assert implement_requirement(requirement_id, service.parser_snapshot)["ok"] is True
    assert regression_pass_requirement(requirement_id, service.parser_snapshot)["ok"] is True
    reactivated = activate_requirement(requirement_id, service.parser_snapshot)
    assert reactivated["requirement"]["status"] == "active"
    assert reactivated["requirement"]["parser_release"] == 2


def test_rejected_requirement_reopens_with_versioned_history(postgres_registry):
    from normalization_registry.extraction import reject_requirement

    base, implemented = parser_snapshots()
    proposed = propose_requirement(base, requirement())
    requirement_id = proposed["requirement"]["requirement_id"]
    reject_requirement(requirement_id, "consumer отозвал требование")
    reopened = propose_requirement(base, requirement())
    assert reopened["ok"] is True
    assert reopened["reopened"] is True
    artifact = reopened["requirement"]
    assert artifact["requirement_id"] == requirement_id
    assert artifact["status"] == "evidence_validated"
    assert artifact["revision"] == 3
    assert artifact["history"][-1]["from_status"] == "rejected"
    assert artifact["history"][-1]["to_status"] == "evidence_validated"


def test_pre_gate_applies_numeric_range_after_type_coercion(postgres_registry):
    base, implemented = parser_snapshots()
    raw = "denied 70000"
    invalid = ExtractionRequirement.model_validate({
        **requirement().model_dump(mode="json"),
        "evidence": {"sample_rows": [raw], "coverage": 1.0},
        "golden_tests": [{"raw": raw, "expected": {"count": "70000"}}],
    })
    result = propose_requirement(base, invalid)
    assert result["ok"] is False
    assert "expected_value_above_maximum" in result["errors"]


def test_pre_gate_uses_typed_raw_literals_for_booleans(postgres_registry):
    base, implemented = parser_snapshots()
    raw = "denied true"
    valid = ExtractionRequirement.model_validate({
        **requirement().model_dump(mode="json"),
        "expected_contract": {"type": "boolean", "nullable": False},
        "evidence": {"sample_rows": [raw], "coverage": 1.0},
        "golden_tests": [{"raw": raw, "expected": {"count": True}}],
    })
    result = propose_requirement(base, valid)
    assert result["ok"] is True

    wrong_case = ExtractionRequirement.model_validate({
        **valid.model_dump(mode="json"),
        "evidence": {"sample_rows": ["denied True"], "coverage": 1.0},
        "golden_tests": [{"raw": "denied True", "expected": {"count": True}}],
    })
    rejected = propose_requirement(base, wrong_case)
    assert rejected["ok"] is False
    assert "expected_value_not_in_raw" in rejected["errors"]


def test_pre_gate_enforces_requirement_resource_limits(postgres_registry):
    from normalization_registry import storage as normalization_storage

    base, implemented = parser_snapshots()
    raw = "x" * 10001
    oversized = ExtractionRequirement.model_validate({
        **requirement().model_dump(mode="json"),
        "expected_contract": {"type": "string", "nullable": False},
        "evidence": {"sample_rows": [raw], "coverage": 1.0},
        "golden_tests": [{"raw": raw, "expected": {"count": "x"}}],
    })
    result = propose_requirement(base, oversized)
    assert result["ok"] is False
    assert "golden_raw_too_large" in result["errors"]
    assert normalization_storage.list_requirements() == []

    oversized_sample = ExtractionRequirement.model_validate({
        **requirement().model_dump(mode="json"),
        "evidence": {"sample_rows": [RAW, raw], "coverage": 1.0},
    })
    sample_result = propose_requirement(base, oversized_sample)
    assert sample_result["ok"] is False
    assert "sample_raw_too_large" in sample_result["errors"]
    assert "golden_raw_too_large" not in sample_result["errors"]
    assert normalization_storage.list_requirements() == []
