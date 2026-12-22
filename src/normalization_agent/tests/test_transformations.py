from uuid import uuid4

import pytest

from normalization_agent.domain.models.transformations import (
    SemanticExample,
    TransformationContract,
    TransformationRequirement,
    TransformationTransition,
)
from normalization_agent.services import transformations as requirement_service
from normalization_agent.services.extraction import activate_requirement
from normalization_agent.services.runtime import NormalizationService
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


def test_legacy_activate_cannot_close_typed_transformation():
    created = requirement_service.create_requirement(requirement(capability="legacy.source_ip"))
    requirement_id = created["requirement"]["requirement_id"]
    legacy = activate_requirement(requirement_id, NormalizationService().parser_snapshot)
    assert legacy["error"] == "requirement_not_found"
    current = requirement_service.get_requirement(requirement_id)
    assert current["status"] == "pending"
    assert current["revision"] == 0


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
