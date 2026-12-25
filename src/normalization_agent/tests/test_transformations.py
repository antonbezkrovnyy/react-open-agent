import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from normalization_agent.domain.models.registry import FieldDefinition, NormalizationContext
from normalization_agent.domain.models.transformations import (
    SemanticCapability,
    SemanticExample,
    ExtractionRequest,
    TransformationContract,
    TransformationRequirement,
    TransformationTransition,
)
from normalization_agent.services import transformations as requirement_service
from normalization_agent.storage import transformations as requirement_repository
from normalization_agent.storage.db import session_scope, utcnow


pytestmark = pytest.mark.db


def test_capability_bundle_validation_rejects_empty_and_conflicting_shapes():
    with pytest.raises(ValueError, match="semantic_capability_required"):
        TransformationRequirement(parser_id="custom.event", base_parser_release=0, base_normalization_release=0)
    with pytest.raises(ValueError, match="semantic_capability_bundle_mismatch"):
        TransformationRequirement.model_validate({
            **requirement().model_dump(mode="json"),
            "semantic_capability": "different.capability",
        })
    duplicate = {
        "semantic_capability": "source.ip",
        "expected_contract": {"type": "ip"},
        "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
    }
    with pytest.raises(ValueError, match="semantic_capability_duplicate"):
        TransformationRequirement.model_validate({
            **requirement().model_dump(mode="json"),
            "capabilities": [duplicate, duplicate],
        })


def requirement(*, base_normalization_release=0, capability="source.ip") -> TransformationRequirement:
    return TransformationRequirement(
        parent_requirement_id="taxonomy-root",
        causation_ids=["taxonomy-root"],
        runtime_run_id=uuid4().hex,
        parser_id="custom.event",
        semantic_capability=capability,
        expected_contract=TransformationContract(type="ip"),
        evidence=[SemanticExample(raw="raw message", value="192.0.2.10")],
        base_parser_release=0,
        base_normalization_release=base_normalization_release,
    ).identified()


def test_extraction_request_requires_parser_goldens_and_valid_decomposition_contract():
    with pytest.raises(ValueError):
        ExtractionRequest(
            field="severity",
            expected_contract={"type": "string"},
            golden_tests=[],
        )
    with pytest.raises(ValueError, match="grammar_required_for_capture_decomposition"):
        ExtractionRequest(
            field="severity_label",
            expected_contract={"type": "string", "source_capture": "$.severity"},
            golden_tests=[{"raw": "raw message", "expected": {"severity_label": "info"}}],
        )

    accepted = ExtractionRequest(
        field="severity_label",
        expected_contract={
            "type": "string",
            "source_capture": "$.severity",
            "grammar": "%{INT:severity}",
            "keep_raw": True,
        },
        golden_tests=[{"raw": "raw message", "expected": {"severity_label": "info"}}],
    )
    assert accepted.expected_contract.grammar == "%{INT:severity}"
    assert accepted.golden_tests[0].expected == {"severity_label": "info"}


def test_semantic_context_changes_identity_and_drives_exact_proof():
    context = NormalizationContext(reference_time="2026-12-18T12:00:00+03:00", timezone="Europe/Moscow")
    first = requirement()
    second = first.model_copy(update={
        "evidence": [SemanticExample(
            raw="raw message",
            value="192.0.2.10",
            source_value="192.0.2.10",
            context=NormalizationContext(reference_time="2027-01-01T00:00:00Z", timezone="UTC"),
        )],
    }).identified()
    assert first.requirement_id != second.requirement_id

    contexts = []

    class ContextService:
        snapshot = SimpleNamespace(normalization_fields=[
            FieldDefinition(name="source_ip", type="ip", description="Source IP"),
        ])

        def normalize(self, parser_id, raw, context, **kwargs):
            contexts.append(context)
            return {
                "ok": True,
                "captures": {"source": "192.0.2.10"},
                "normalized": {"source_ip": "192.0.2.10"},
                "lineage": [{"field": "source_ip", "source_values": {"$.source": "192.0.2.10"}}],
                "errors": [],
            }

    original = first.evidence[0].model_copy(update={"context": context})
    capability = first.capabilities[0].model_copy(update={"evidence": [original]})
    proof = requirement_service.prove_capability(ContextService(), capability, parser_id=first.parser_id)

    assert proof["field"] == "source_ip"
    assert contexts == [context]
    assert "source_value" not in SemanticExample(raw="raw", value="x").model_dump(mode="json")
    assert "context" not in SemanticExample(raw="raw", value="x").model_dump(mode="json")


def test_closed_domain_contract_changes_identity_and_requires_exact_field_domain():
    open_requirement = requirement()
    assert "allowed_values" not in open_requirement.expected_contract.model_dump(mode="json")
    closed_data = open_requirement.model_dump(mode="json")
    domain = ["192.0.2.10", "192.0.2.11"]
    closed_data["expected_contract"]["allowed_values"] = domain
    closed_data["capabilities"][0]["expected_contract"]["allowed_values"] = domain
    closed_requirement = TransformationRequirement.model_validate(closed_data).identified()
    assert closed_requirement.requirement_id != open_requirement.requirement_id

    capability = SemanticCapability(
        semantic_capability="source.ip",
        expected_contract=TransformationContract(type="ip", source_capture="$.source", allowed_values=domain),
        evidence=[SemanticExample(raw="raw message", value="192.0.2.10", source_value="192.0.2.10")],
    )

    class DomainService:
        def __init__(self, allowed_values):
            self.snapshot = SimpleNamespace(normalization_fields=[
                FieldDefinition(
                    name="source_ip",
                    type="ip",
                    description="Source IP",
                    allowed_values=allowed_values,
                ),
            ])

        def normalize(self, parser_id, raw, context, **kwargs):
            return {
                "ok": True,
                "captures": {"source": "192.0.2.10"},
                "normalized": {"source_ip": "192.0.2.10"},
                "lineage": [{"field": "source_ip", "source_values": {"$.source": "192.0.2.10"}}],
                "errors": [],
            }

    assert requirement_service.prove_capability(
        DomainService(domain), capability, parser_id="custom.event",
    )["field"] == "source_ip"
    assert requirement_service.prove_capability(
        DomainService(["192.0.2.10"]), capability, parser_id="custom.event",
    )["field"] is None
    assert requirement_service.prove_capability(
        DomainService(None), capability, parser_id="custom.event",
    )["field"] is None


def test_capability_proof_enforces_nullability_and_numeric_bounds():
    capability = SemanticCapability(
        semantic_capability="source.score",
        expected_contract=TransformationContract(
            type="integer",
            minimum=0,
            maximum=10,
            source_capture="$.score",
        ),
        evidence=[SemanticExample(raw="raw message", value=11, source_value="11")],
    )

    class ConstraintService:
        snapshot = SimpleNamespace(normalization_fields=[
            FieldDefinition(name="score", type="integer", description="Score"),
        ])

        def __init__(self, normalized):
            self.normalized = normalized

        def normalize(self, parser_id, raw, context, **kwargs):
            return {
                "ok": True,
                "captures": {"score": "11"},
                "normalized": self.normalized,
                "lineage": [{"field": "score", "source_values": {"$.score": "11"}}],
                "errors": [],
            }

    assert requirement_service.prove_capability(
        ConstraintService({"score": 11}), capability, parser_id="custom.event", candidates=["score"],
    )["field"] is None

    nonnullable_none = capability.model_copy(update={
        "evidence": [SemanticExample(raw="raw message", value=None, source_value="11")],
    })
    assert requirement_service.prove_capability(
        ConstraintService({"score": None}), nonnullable_none, parser_id="custom.event", candidates=["score"],
    )["field"] is None
    assert requirement_service.prove_capability(
        ConstraintService({}), nonnullable_none, parser_id="custom.event", candidates=["score"],
    )["field"] is None

    nullable_none = nonnullable_none.model_copy(update={
        "expected_contract": nonnullable_none.expected_contract.model_copy(update={"nullable": True}),
    })
    assert requirement_service.prove_capability(
        ConstraintService({"score": None}), nullable_none, parser_id="custom.event", candidates=["score"],
    )["field"] == "score"
    assert requirement_service.prove_capability(
        ConstraintService({}), nullable_none, parser_id="custom.event", candidates=["score"],
    )["field"] == "score"


def test_structured_requirement_logs_drop_secret_raw_and_upstream_text(caplog):
    secret = "provider-secret-and-raw-message"
    caplog.set_level("INFO", logger="normalization_agent.requirements")

    requirement_service._log_event(
        "normalization_test_event",
        requirement_id="a" * 64,
        runtime_run_id="b" * 32,
        case_id="c" * 32,
        capability="severity.label",
        ok=False,
        note=secret,
        upstream={"error": secret},
        error=secret,
        result={"raw": secret},
    )

    messages = [record.message for record in caplog.records]
    assert len(messages) == 1
    assert secret not in messages[0]
    event = json.loads(messages[0])
    assert event["event"] == "normalization_test_event"
    assert event["requirement_id"] == "a" * 64
    assert event["runtime_run_id"] == "b" * 32
    assert event["case_id"] == "c" * 32
    assert event["capability"] == "severity.label"
    assert event["ok"] is False
    assert "note" not in event and "upstream" not in event and "error" not in event and "result" not in event


def test_capability_bundle_closes_all_fields_in_one_research():
    bundle_data = requirement().model_dump(mode="json")
    bundle_data["capabilities"] = [
        {
            "semantic_capability": "source.ip",
            "expected_contract": {"type": "ip"},
            "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
        },
        {
            "semantic_capability": "source.port",
            "expected_contract": {"type": "integer", "minimum": 0},
            "evidence": [{"raw": "raw message", "value": 14015}],
        },
    ]
    bundle = TransformationRequirement.model_validate(bundle_data)
    created = requirement_service.create_requirement(bundle)
    calls = {"research": 0}

    def research(current, checkpoint):
        calls["research"] += 1
        assert [item.semantic_capability for item in current.capabilities] == ["source.ip", "source.port"]
        return {
            "ok": True,
            "normalization_release": 1,
            "normalization_fields": {"source.ip": "source_ip", "source.port": "source_port"},
        }

    closed = requirement_service.execute_requirement(
        created["requirement"]["requirement_id"],
        expected_revision=0,
        capability_resolver=lambda current: {"satisfied": False, "field": "source_ip"},
        parser_create=lambda payload: {"ok": True, "requirement": {"requirement_id": f"parser-{payload['field']}", "revision": 0}},
        parser_execute=lambda parser_id, expected_revision, runtime_run_id: {
            "ok": True,
            "requirement": {"requirement_id": parser_id, "parser_release": 1, "status": "succeeded"},
        },
        research_runner=research,
        replay_runner=lambda current, release: {"ok": True, "readback": {"capabilities": current.checkpoint["capabilities"]}},
    )
    assert closed["ok"] is True, closed
    assert calls["research"] == 1
    assert closed["requirement"]["checkpoint"]["capabilities"]["source.ip"]["field"] == "source_ip"
    assert closed["requirement"]["checkpoint"]["capabilities"]["source.port"]["field"] == "source_port"


def test_already_satisfied_bundle_resolves_each_capability_independently():
    bundle_data = requirement().model_dump(mode="json")
    bundle_data["capabilities"] = [
        {
            "semantic_capability": "source.ip",
            "expected_contract": {"type": "ip", "source_capture": "$.ip"},
            "evidence": [{"raw": "raw message", "value": "192.0.2.10", "source_value": "192.0.2.10"}],
        },
        {
            "semantic_capability": "source.port",
            "expected_contract": {"type": "integer", "source_capture": "$.port"},
            "evidence": [{"raw": "raw message", "value": 14015, "source_value": "14015"}],
        },
    ]
    bundle_data.update({
        "semantic_capability": bundle_data["capabilities"][0]["semantic_capability"],
        "expected_contract": bundle_data["capabilities"][0]["expected_contract"],
        "evidence": bundle_data["capabilities"][0]["evidence"],
    })
    bundle = TransformationRequirement.model_validate(bundle_data)
    created = requirement_service.create_requirement(bundle)
    seen = []

    def resolver(current):
        capability = current.capabilities[0]
        seen.append(capability.semantic_capability)
        assert current.primary_capability == capability.semantic_capability
        assert current.primary_contract == capability.expected_contract
        assert current.evidence == capability.evidence
        assert len(current.capabilities) == 1
        return {
            "satisfied": True,
            "field": "source_ip" if capability.semantic_capability == "source.ip" else "source_port",
            "parser_release": 1,
            "normalization_release": 1,
        }

    def unexpected(*args):
        raise AssertionError("Satisfied capabilities must not trigger Parser or bundled research")

    closed = requirement_service.execute_requirement(
        created["requirement"]["requirement_id"],
        expected_revision=0,
        capability_resolver=resolver,
        parser_create=unexpected,
        parser_execute=unexpected,
        research_runner=unexpected,
        replay_runner=lambda current, release: {"ok": True, "readback": {"normalization_release": release}},
    )

    assert closed["ok"] is True, closed
    assert seen == ["source.ip", "source.port"]


def test_requirement_revision_history_and_replay_error_emitters():
    created = requirement_service.create_requirement(requirement(capability="guarded.source_ip"))
    current = TransformationRequirement.model_validate(created["requirement"])
    with session_scope() as session:
        missing_history = requirement_repository.update_requirement(session, current.model_copy(update={
            "status": "running",
            "revision": 1,
            "history": [],
        }))
    assert missing_history["error"] == "requirement_history_mismatch"

    stale = requirement_service.execute_requirement(
        current.requirement_id,
        expected_revision=99,
        capability_resolver=lambda current: pytest.fail("stale revision must not resolve"),
        parser_create=lambda payload: pytest.fail("stale revision must not create"),
        parser_execute=lambda *args: pytest.fail("stale revision must not execute"),
        research_runner=lambda *args: pytest.fail("stale revision must not research"),
        replay_runner=lambda *args: pytest.fail("stale revision must not replay"),
    )
    assert stale["error"] == "requirement_revision_conflict"

    failed = requirement_service.execute_requirement(
        current.requirement_id,
        expected_revision=0,
        capability_resolver=lambda current: {
            "satisfied": True,
            "field": "source_ip",
            "parser_release": 1,
            "normalization_release": 1,
        },
        parser_create=lambda payload: pytest.fail("satisfied capability must not create parser work"),
        parser_execute=lambda *args: pytest.fail("satisfied capability must not execute parser work"),
        research_runner=lambda *args: pytest.fail("satisfied capability must not research"),
        replay_runner=lambda *args: {"ok": False, "error": "requirement_replay_failed"},
    )
    assert failed["requirement"]["status"] == "failed"
    assert failed["requirement"]["history"][-1]["note"] == "requirement_replay_failed"


def test_storage_rejects_secondary_capability_mutation():
    bundle = TransformationRequirement.model_validate({
        **requirement().model_dump(mode="json"),
        "capabilities": [
            {
                "semantic_capability": "source.ip",
                "expected_contract": {"type": "ip"},
                "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
            },
            {
                "semantic_capability": "source.port",
                "expected_contract": {"type": "integer", "minimum": 0},
                "evidence": [{"raw": "raw message", "value": 14015}],
            },
        ],
    })
    created = requirement_service.create_requirement(bundle)
    current = TransformationRequirement.model_validate(created["requirement"])
    capabilities = list(current.capabilities)
    capabilities[1] = capabilities[1].model_copy(update={
        "evidence": [SemanticExample(raw="raw message", value=14016)],
    })
    mutated = current.model_copy(update={
        "status": "running",
        "revision": 1,
        "capabilities": capabilities,
        "history": [TransformationTransition(
            from_status="pending",
            to_status="running",
            at=utcnow(),
            parser_release=0,
            normalization_release=0,
            note="mutate secondary capability",
        )],
    })
    with session_scope() as session:
        rejected = requirement_repository.update_requirement(session, mutated)
    assert rejected["error"] == "requirement_payload_mutation_forbidden"


def test_existing_profile_closes_without_parser_or_new_release():
    created = requirement_service.create_requirement(requirement(base_normalization_release=1, capability="reuse.source_ip"))
    requirement_id = created["requirement"]["requirement_id"]

    def unexpected_parser(*args):
        raise AssertionError("existing profile must not escalate")

    closed = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        capability_resolver=lambda current: {
            "satisfied": True,
            "field": "source_ip",
            "parser_release": 7,
            "normalization_release": 1,
        },
        parser_create=unexpected_parser,
        parser_execute=unexpected_parser,
        research_runner=unexpected_parser,
        replay_runner=lambda current, release: {
            "ok": True,
            "readback": {"normalized": {"source_ip": "192.0.2.10"}, "normalization_release": release},
        },
    )
    assert closed["ok"] is True, closed
    assert closed["requirement"]["status"] == "succeeded"
    assert closed["requirement"]["parser_release"] == 7
    assert closed["requirement"]["normalization_release"] == 1
    assert closed["requirement"]["normalization_field"] == "source_ip"


def test_proven_existing_capture_is_researched_without_parser_escalation():
    created = requirement_service.create_requirement(requirement(capability="existing.capture"))
    requirement_id = created["requirement"]["requirement_id"]

    def unexpected_parser(*args):
        raise AssertionError("existing proven capture must not invoke Parser")

    closed = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        capability_resolver=lambda current: {
            "satisfied": False,
            "field": "source_ip",
            "capture_proven": True,
            "parser_release": 0,
        },
        parser_create=unexpected_parser,
        parser_execute=unexpected_parser,
        research_runner=lambda current, checkpoint: {
            "ok": True,
            "normalization_release": 1,
            "normalization_fields": {"existing.capture": "source_ip"},
            "case_id": "case-normalization",
        },
        replay_runner=lambda current, release: {
            "ok": True,
            "readback": {"normalized": {"source_ip": "192.0.2.10"}, "normalization_release": release},
        },
    )

    assert closed["ok"] is True, closed
    assert closed["requirement"]["normalization_release"] == 1
    assert closed["requirement"]["normalization_field"] == "source_ip"
    assert closed["requirement"]["parser_requirement_id"] is None
    assert "waiting_parser" not in [item["to_status"] for item in closed["requirement"]["history"]]


def test_parser_create_failure_persists_structured_evidence_without_research(caplog):
    created = requirement_service.create_requirement(requirement(capability="invalid.parser.contract"))
    requirement_id = created["requirement"]["requirement_id"]
    runtime_run_id = created["requirement"]["runtime_run_id"]
    caplog.set_level("INFO", logger="normalization_agent.requirements")

    def unexpected(*args):
        raise AssertionError("failed Parser creation must not execute Parser or Normalization research")

    failed = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        capability_resolver=lambda current: {"satisfied": False, "field": "source_ip"},
        parser_create=lambda payload: {
            "ok": False,
            "error": "requirement_research_failed",
            "exception_type": "UnprocessableEntity",
        },
        parser_execute=unexpected,
        research_runner=unexpected,
        replay_runner=unexpected,
    )

    assert failed["requirement"]["status"] == "failed"
    assert failed["requirement"]["history"][-1]["note"] == "requirement_research_failed"
    assert failed["requirement"]["checkpoint"]["stage"] == "parser_create_failed"
    capability = failed["requirement"]["checkpoint"]["capabilities"]["invalid.parser.contract"]
    assert capability["status"] == "parser_create_failed"
    assert capability["upstream"]["exception_type"] == "UnprocessableEntity"
    events = [
        json.loads(record.message)
        for record in caplog.records
        if record.name == "normalization_agent.requirements"
    ]
    assert any(
        item["event"] == "normalization_parser_requirement_created"
        and item["runtime_run_id"] == runtime_run_id
        and item["ok"] is False
        for item in events
    )
    assert all("raw message" not in record.message for record in caplog.records)


def test_parser_escalation_resumes_normalization_and_returns_actual_field():
    created = requirement_service.create_requirement(requirement(capability="escalated.source_ip"))
    requirement_id = created["requirement"]["requirement_id"]
    calls = {"create": 0, "execute": 0}

    def parser_create(payload):
        calls["create"] += 1
        assert payload["parent_requirement_id"] == requirement_id
        assert payload["causation_ids"] == ["taxonomy-root", requirement_id]
        assert payload["golden_tests"] == [{"raw": "raw message", "expected": {"source_ip": "192.0.2.10"}}]
        return {"ok": True, "requirement": {"requirement_id": "parser-1", "revision": 0}}

    def parser_execute(parser_id, expected_revision, runtime_run_id):
        calls["execute"] += 1
        assert parser_id == "parser-1"
        assert expected_revision == 0
        return {
            "ok": True,
            "requirement": {"requirement_id": parser_id, "parser_release": 1, "status": "succeeded"},
            "readback": {"captures": {"source_ip": "192.0.2.10"}},
        }

    closed = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        capability_resolver=lambda current: {"satisfied": False, "field": "source_ip"},
        parser_create=parser_create,
        parser_execute=parser_execute,
        research_runner=lambda current, checkpoint: {
            "ok": True,
            "normalization_release": 2,
            "normalization_field": "source_ip",
            "case_id": "case-norm",
            "draft_id": "draft-norm",
        },
        replay_runner=lambda current, release: {
            "ok": True,
            "readback": {"normalized": {"source_ip": "192.0.2.10"}, "normalization_release": release},
        },
    )
    assert closed["ok"] is True, closed
    assert calls == {"create": 1, "execute": 1}
    assert closed["requirement"]["parser_requirement_id"] == "parser-1"
    assert closed["requirement"]["parser_release"] == 1
    assert closed["requirement"]["normalization_release"] == 2
    assert closed["requirement"]["normalization_field"] == "source_ip"
    assert "waiting_parser" in [event["to_status"] for event in closed["requirement"]["history"]]


def test_parser_golden_tests_use_source_value_instead_of_canonical_output():
    payload = requirement().model_dump(mode="json")
    capability = {
        "semantic_capability": "severity.canonical_label",
        "expected_contract": {
            "type": "string",
            "source_capture": "$.severity",
            "grammar": "%{INT:severity}",
            "keep_raw": True,
            "allowed_values": ["info", "warning"],
        },
        "evidence": [{"raw": "raw message", "value": "info", "source_value": "6"}],
    }
    payload.update({
        "semantic_capability": capability["semantic_capability"],
        "expected_contract": capability["expected_contract"],
        "evidence": capability["evidence"],
        "capabilities": [capability],
    })
    created = requirement_service.create_requirement(TransformationRequirement.model_validate(payload).identified())
    requirement_id = created["requirement"]["requirement_id"]
    calls = {}

    def parser_create(parser_payload):
        calls["create"] = parser_payload
        return {"ok": True, "requirement": {"requirement_id": "parser-severity", "revision": 0}}

    closed = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        capability_resolver=lambda current: {"satisfied": False, "field": "severity_label"},
        parser_create=parser_create,
        parser_execute=lambda parser_id, expected_revision, runtime_run_id: {
            "ok": True,
            "requirement": {"requirement_id": parser_id, "parser_release": 1, "status": "succeeded"},
        },
        research_runner=lambda current, checkpoint: {
            "ok": True,
            "normalization_release": 1,
            "normalization_field": "severity_label",
        },
        replay_runner=lambda current, release: {"ok": True, "readback": {"normalized": {"severity_label": "info"}}},
    )

    assert closed["ok"] is True, closed
    assert calls["create"]["field"] == "severity"
    assert calls["create"]["golden_tests"] == [{"raw": "raw message", "expected": {"severity": "6"}}]
    assert calls["create"]["expected_contract"]["type"] == "string"
    assert calls["create"]["expected_contract"]["source_capture"] == "$.severity"
    assert calls["create"]["expected_contract"]["grammar"] == "%{INT:severity}"
    assert calls["create"]["expected_contract"]["keep_raw"] is True
    assert "allowed_values" not in calls["create"]["expected_contract"]


def test_invalid_decomposition_stops_before_parser_create():
    payload = requirement().model_dump(mode="json")
    capability = {
        "semantic_capability": "severity.canonical_label",
        "expected_contract": {
            "type": "string",
            "source_capture": "$.severity",
            "allowed_values": ["info", "warning"],
        },
        "evidence": [{"raw": "raw message", "value": "info", "source_value": "6"}],
    }
    payload.update({
        "semantic_capability": capability["semantic_capability"],
        "expected_contract": capability["expected_contract"],
        "evidence": capability["evidence"],
        "capabilities": [capability],
    })
    created = requirement_service.create_requirement(TransformationRequirement.model_validate(payload).identified())
    calls = []

    def unexpected(*args):
        calls.append(args)
        raise AssertionError("Invalid decomposition must not reach Parser")

    failed = requirement_service.execute_requirement(
        created["requirement"]["requirement_id"],
        expected_revision=0,
        capability_resolver=lambda current: {"satisfied": False, "field": "severity_label"},
        parser_create=unexpected,
        parser_execute=unexpected,
        research_runner=unexpected,
        replay_runner=unexpected,
    )

    assert failed["requirement"]["status"] == "failed"
    assert "grammar_required_for_capture_decomposition" in failed["requirement"]["history"][-1]["note"]
    assert calls == []


def test_parser_pending_and_resume_do_not_duplicate_requirement():
    created = requirement_service.create_requirement(requirement(capability="pending.source_ip"))
    requirement_id = created["requirement"]["requirement_id"]
    calls = {"create": 0, "execute": 0}

    def parser_create(payload):
        calls["create"] += 1
        return {"ok": True, "requirement": {"requirement_id": "parser-1", "revision": 0}}

    def parser_execute(parser_id, expected_revision, runtime_run_id):
        calls["execute"] += 1
        if calls["execute"] == 1:
            return {"ok": False, "requirement": {"requirement_id": parser_id, "status": "running"}}
        return {
            "ok": True,
            "requirement": {"requirement_id": parser_id, "parser_release": 1, "status": "succeeded"},
        }

    pending = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        capability_resolver=lambda current: {"satisfied": False, "field": "source_ip"},
        parser_create=parser_create,
        parser_execute=parser_execute,
        research_runner=lambda current, checkpoint: {"ok": True, "normalization_release": 1, "normalization_field": "source_ip"},
        replay_runner=lambda current, release: {"ok": True, "readback": {"normalized": {}}},
    )
    assert pending["error"] == "parser_requirement_pending"
    assert pending["requirement"]["status"] == "waiting_parser"
    recovered = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=pending["requirement"]["revision"],
        capability_resolver=lambda current: {"satisfied": False, "field": "source_ip"},
        parser_create=parser_create,
        parser_execute=parser_execute,
        research_runner=lambda current, checkpoint: {"ok": True, "normalization_release": 1, "normalization_field": "source_ip"},
        replay_runner=lambda current, release: {"ok": True, "readback": {"normalized": {"source_ip": "192.0.2.10"}}},
    )
    assert recovered["ok"] is True, recovered
    assert calls == {"create": 1, "execute": 2}


def test_failed_research_reuses_closed_parser_dependency():
    created = requirement_service.create_requirement(requirement(capability="resumable.source_ip"))
    requirement_id = created["requirement"]["requirement_id"]
    calls = {"create": 0, "execute": 0, "resolve": 0, "research": 0}

    def parser_create(payload):
        calls["create"] += 1
        return {"ok": True, "requirement": {"requirement_id": "parser-1", "revision": 0}}

    def parser_execute(parser_id, expected_revision, runtime_run_id):
        calls["execute"] += 1
        return {
            "ok": True,
            "requirement": {"requirement_id": parser_id, "revision": 9, "parser_release": 7, "status": "succeeded"},
            "readback": {"captures": {"source_ip": "192.0.2.10"}},
        }

    def resolve(current):
        calls["resolve"] += 1
        return {"satisfied": False, "field": "source_ip"}

    def research(current, checkpoint):
        calls["research"] += 1
        if calls["research"] == 1:
            return {"ok": False, "error": "normalization_maintenance_failed"}
        return {"ok": True, "normalization_release": 7, "normalization_field": "source_ip"}

    failed = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        capability_resolver=resolve,
        parser_create=parser_create,
        parser_execute=parser_execute,
        research_runner=research,
        replay_runner=lambda current, release: {"ok": True, "readback": {"normalized": {}}},
    )
    assert failed["requirement"]["status"] == "failed"
    assert failed["requirement"]["checkpoint"]["capabilities"]["resumable.source_ip"]["status"] == "parser_succeeded"

    recovered = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=failed["requirement"]["revision"],
        capability_resolver=resolve,
        parser_create=parser_create,
        parser_execute=parser_execute,
        research_runner=research,
        replay_runner=lambda current, release: {
            "ok": True,
            "readback": {"normalized": {"source_ip": "192.0.2.10"}},
        },
    )
    assert recovered["ok"] is True, recovered
    assert recovered["requirement"]["status"] == "succeeded"
    assert recovered["requirement"]["parser_release"] == 7
    assert calls == {"create": 1, "execute": 1, "resolve": 1, "research": 2}


def test_storage_rejects_success_without_normalized_readback():
    created = requirement_service.create_requirement(requirement(capability="unproven.source_ip"))
    current = TransformationRequirement.model_validate(created["requirement"]).model_copy(update={
        "status": "running",
        "normalization_release": 1,
        "normalization_field": "source_ip",
        "revision": 1,
        "history": [TransformationTransition(
            from_status="pending",
            to_status="running",
            at=utcnow(),
            parser_release=0,
            normalization_release=1,
            note="start",
        )],
    })
    with session_scope() as session:
        started = requirement_repository.update_requirement(session, current)
        assert started["ok"] is True
    current = TransformationRequirement.model_validate(started["requirement"])
    closing = current.model_copy(update={
        "status": "succeeded",
        "revision": 2,
        "history": [*current.history, TransformationTransition(
            from_status="running",
            to_status="succeeded",
            at=utcnow(),
            parser_release=0,
            normalization_release=1,
            note="unproven close",
        )],
    })
    with session_scope() as session:
        rejected = requirement_repository.update_requirement(session, closing)
        assert rejected["error"] == "requirement_readback_required"
