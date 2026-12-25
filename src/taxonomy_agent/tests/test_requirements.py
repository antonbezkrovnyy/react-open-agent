import pytest

from normalization_agent.domain.models.transformations import SemanticExample, TransformationContract
from taxonomy_agent.domain.models.factory import FactoryRecordMetadata
from taxonomy_agent.domain.models.requirements import SemanticRequirement, SemanticTransition
from taxonomy_agent.services import requirements as requirement_service
from taxonomy_agent.storage import requirements as requirement_repository
from taxonomy_agent.storage.db import session_scope, utcnow


def test_semantic_bundle_validation_rejects_empty_and_conflicting_shapes():
    with pytest.raises(ValueError, match="semantic_capability_required"):
        SemanticRequirement(
            parser_id="custom.event",
            base_parser_release=0,
            base_normalization_release=0,
            base_taxonomy_release=0,
        )
    with pytest.raises(ValueError, match="semantic_capability_bundle_mismatch"):
        SemanticRequirement.model_validate({
            **requirement().model_dump(mode="json"),
            "semantic_capability": "different.capability",
        })
    duplicate = {
        "semantic_capability": "source.ip",
        "expected_contract": {"type": "ip"},
        "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
    }
    with pytest.raises(ValueError, match="semantic_capability_duplicate"):
        SemanticRequirement.model_validate({
            **requirement().model_dump(mode="json"),
            "capabilities": [duplicate, duplicate],
        })


def requirement() -> SemanticRequirement:
    return SemanticRequirement(
        causation_ids=[],
        runtime_run_id="d" * 32,
        parser_id="custom.event",
        semantic_capability="source.ip",
        expected_contract=TransformationContract(type="ip"),
        evidence=[SemanticExample(raw="raw message", value="192.0.2.10")],
        base_parser_release=0,
        base_normalization_release=0,
        base_taxonomy_release=0,
    ).identified()


def test_taxonomy_bundle_uses_one_upstream_and_one_research(taxonomy_service):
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
    bundle = SemanticRequirement.model_validate(bundle_data)
    created = requirement_service.create_requirement(bundle)
    calls = {"execute": 0, "research": 0}

    def upstream(upstream_id, expected_revision, runtime_run_id):
        calls["execute"] += 1
        return {
            "ok": True,
            "requirement": {
                "requirement_id": upstream_id,
                "parser_release": 1,
                "normalization_release": 1,
                "normalization_field": "source_ip",
                "status": "succeeded",
            },
        }

    def research(current, checkpoint):
        calls["research"] += 1
        assert len(current.capabilities) == 2
        return {"ok": True, "taxonomy_release": 1}

    closed = requirement_service.execute_requirement(
        created["requirement"]["requirement_id"],
        expected_revision=0,
        normalization_create=lambda payload: {"ok": True, "requirement": {"requirement_id": "normalization-1", "revision": 0}},
        normalization_execute=upstream,
        research_runner=research,
        replay_runner=lambda current, release: {"ok": True, "readback": {"event": {"src.ip": "192.0.2.10"}}},
    )
    assert closed["ok"] is True, closed
    assert calls == {"execute": 1, "research": 1}


def test_requirement_transition_history_and_revision_guards(taxonomy_service):
    with session_scope() as session:
        with pytest.raises(ValueError, match="^invalid_requirement_transition$"):
            requirement_repository.save_requirement(session, requirement().model_copy(update={
                "status": "running",
                "revision": 1,
            }))

    created = requirement_service.create_requirement(requirement())
    current = SemanticRequirement.model_validate(created["requirement"])
    with session_scope() as session:
        invalid = requirement_repository.update_requirement(session, current.model_copy(update={
            "status": "running",
            "revision": 1,
            "history": [SemanticTransition(
                from_status="pending",
                to_status="running",
                at=utcnow(),
                parser_release=0,
                normalization_release=0,
                taxonomy_release=0,
                note="skip dependency",
            )],
        }))
        assert invalid["error"] == "invalid_requirement_transition"

        missing_history = requirement_repository.update_requirement(session, current.model_copy(update={
            "status": "waiting_normalization",
            "revision": 1,
            "history": [],
        }))
        assert missing_history["error"] == "requirement_history_mismatch"

    stale = requirement_service.execute_requirement(
        current.requirement_id,
        expected_revision=99,
        normalization_create=lambda payload: pytest.fail("stale revision must not create upstream"),
        normalization_execute=lambda *args: pytest.fail("stale revision must not execute upstream"),
        research_runner=lambda *args: pytest.fail("stale revision must not research"),
        replay_runner=lambda *args: pytest.fail("stale revision must not replay"),
    )
    assert stale["error"] == "requirement_revision_conflict"
    assert stale["actual_revision"] == 0


def test_storage_rejects_secondary_capability_mutation(taxonomy_service):
    bundle = SemanticRequirement.model_validate({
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
    current = SemanticRequirement.model_validate(created["requirement"])
    capabilities = list(current.capabilities)
    capabilities[1] = capabilities[1].model_copy(update={
        "evidence": [SemanticExample(raw="raw message", value=14016)],
    })
    mutated = current.model_copy(update={
        "status": "waiting_normalization",
        "revision": 1,
        "capabilities": capabilities,
        "history": [SemanticTransition(
            from_status="pending",
            to_status="waiting_normalization",
            at=utcnow(),
            parser_release=0,
            normalization_release=0,
            taxonomy_release=0,
            note="mutate secondary capability",
        )],
    })
    with session_scope() as session:
        rejected = requirement_repository.update_requirement(session, mutated)
    assert rejected["error"] == "requirement_payload_mutation_forbidden"


def test_storage_rejects_factory_record_identity_mutation(taxonomy_service):
    record_metadata = FactoryRecordMetadata(
        record_id="123e4567-e89b-12d3-a456-426655440000",
        tenant_id="factory-smoke-tenant",
        received_timestamp="2026-12-18T12:35:00+03:00",
        raw_reference="synthetic://record",
    )
    initial = requirement().model_copy(update={"factory_record": record_metadata})
    created = requirement_service.create_requirement(initial)
    current = SemanticRequirement.model_validate(created["requirement"]).model_copy(update={
        "status": "waiting_normalization",
        "revision": 1,
        "factory_record": record_metadata.model_copy(update={"tenant_id": "other-tenant"}),
        "history": [SemanticTransition(
            from_status="pending",
            to_status="waiting_normalization",
            at=utcnow(),
            parser_release=0,
            normalization_release=0,
            taxonomy_release=0,
            note="mutate record identity",
        )],
    })
    with session_scope() as session:
        rejected = requirement_repository.update_requirement(session, current)
    assert rejected["error"] == "requirement_payload_mutation_forbidden"


@pytest.mark.cross_agent
@pytest.mark.mp
@pytest.mark.reference_mp_siem_8_0
@pytest.mark.baseline
def test_full_reverse_chain_closes_after_exact_replay(taxonomy_service):
    created = requirement_service.create_requirement(requirement())
    requirement_id = created["requirement"]["requirement_id"]
    calls = {"create": 0, "execute": 0}

    def normalization_create(payload):
        calls["create"] += 1
        assert payload["parent_requirement_id"] == requirement_id
        assert payload["causation_ids"] == [requirement_id]
        assert payload["evidence"][0]["value"] == "192.0.2.10"
        return {"ok": True, "requirement": {"requirement_id": "normalization-1", "revision": 0}}

    def normalization_execute(upstream_id, expected_revision, runtime_run_id):
        calls["execute"] += 1
        assert upstream_id == "normalization-1"
        assert expected_revision == 0
        assert runtime_run_id == "d" * 32
        return {
            "ok": True,
            "requirement": {
                "requirement_id": upstream_id,
                "parser_release": 1,
                "normalization_release": 2,
                "normalization_field": "source_ip",
                "status": "succeeded",
            },
            "readback": {"normalized": {"source_ip": "192.0.2.10"}},
        }

    closed = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        normalization_create=normalization_create,
        normalization_execute=normalization_execute,
        research_runner=lambda current, checkpoint: {
            "ok": True,
            "taxonomy_release": 3,
            "case_id": "case-taxonomy",
            "draft_id": "draft-taxonomy",
        },
        replay_runner=lambda current, release: {
            "ok": True,
            "readback": {"event": {"src.ip": "192.0.2.10"}, "taxonomy_release": release},
        },
    )
    assert closed["ok"] is True, closed
    assert calls == {"create": 1, "execute": 1}
    assert closed["requirement"]["status"] == "succeeded"
    assert closed["requirement"]["upstream_requirement_id"] == "normalization-1"
    assert closed["requirement"]["normalization_field"] == "source_ip"
    assert closed["requirement"]["taxonomy_release"] == 3
    assert "waiting_normalization" in [event["to_status"] for event in closed["requirement"]["history"]]


def test_followup_semantic_request_resumes_as_second_durable_round(taxonomy_service):
    created = requirement_service.create_requirement(requirement())
    root_id = created["requirement"]["requirement_id"]
    calls = {"create": [], "execute": [], "research": [], "replay": []}

    def normalization_create(payload):
        calls["create"].append(payload)
        upstream_id = f"normalization-{len(calls['create'])}"
        return {"ok": True, "requirement": {"requirement_id": upstream_id, "revision": 0}}

    def normalization_execute(upstream_id, expected_revision, runtime_run_id):
        calls["execute"].append((upstream_id, expected_revision, runtime_run_id))
        if upstream_id == "normalization-2" and len([item for item in calls["execute"] if item[0] == upstream_id]) == 1:
            return {"ok": False, "requirement": {"requirement_id": upstream_id, "status": "waiting_parser"}}
        second = upstream_id == "normalization-2"
        return {
            "ok": True,
            "requirement": {
                "requirement_id": upstream_id,
                "revision": 4 if second else 3,
                "parser_release": 1,
                "normalization_release": 3 if second else 2,
                "normalization_field": "source_port" if second else "source_ip",
                "status": "succeeded",
            },
        }

    def research(current, checkpoint):
        calls["research"].append(current.requirement_id)
        if current.requirement_id == root_id:
            return {
                "ok": False,
                "error": "factory_semantic_input_required",
                "capabilities": [{
                    "semantic_capability": "source.port",
                    "expected_contract": {"type": "integer", "source_capture": "$.port"},
                    "evidence": [{"raw": "raw message", "value": 14015, "source_value": "14015"}],
                }],
            }
        return {"ok": True, "taxonomy_release": 4, "case_id": "factory-case", "research_id": 2}

    def replay(current, release):
        calls["replay"].append((current.requirement_id, release))
        return {"ok": True, "readback": {"requirement_id": current.requirement_id, "taxonomy_release": release}}

    pending = requirement_service.execute_requirement(
        root_id,
        expected_revision=0,
        normalization_create=normalization_create,
        normalization_execute=normalization_execute,
        research_runner=research,
        replay_runner=replay,
    )

    assert pending["ok"] is False
    assert pending["error"] == "normalization_requirement_pending"
    assert pending["requirement"]["status"] == "running"
    followup_id = pending["requirement"]["checkpoint"]["followup_requirement_id"]
    assert followup_id != root_id
    assert pending["followup"]["requirement"]["status"] == "waiting_normalization"
    assert len(requirement_service.list_requirements()) == 2
    assert calls["research"] == [root_id]

    closed = requirement_service.execute_requirement(
        root_id,
        expected_revision=pending["requirement"]["revision"],
        normalization_create=normalization_create,
        normalization_execute=normalization_execute,
        research_runner=research,
        replay_runner=replay,
    )

    assert closed["ok"] is True, closed
    assert closed["requirement"]["status"] == "succeeded"
    assert closed["requirement"]["normalization_release"] == 3
    assert closed["requirement"]["taxonomy_release"] == 4
    assert closed["requirement"]["checkpoint"]["followup_requirement_id"] == followup_id
    followup = requirement_service.get_requirement(followup_id)
    assert followup["status"] == "succeeded"
    assert followup["causation_ids"] == [root_id]
    assert followup["runtime_run_id"] == "d" * 32
    assert followup["base_normalization_release"] == 2
    assert len(calls["create"]) == 2
    assert calls["research"] == [root_id, followup_id]
    assert calls["replay"] == [(followup_id, 4), (root_id, 4)]
    assert len(requirement_service.list_requirements()) == 2


def test_followup_real_research_failure_fails_both_requirements(taxonomy_service):
    created = requirement_service.create_requirement(requirement())
    root_id = created["requirement"]["requirement_id"]

    def research(current, checkpoint):
        if current.requirement_id == root_id:
            return {
                "ok": False,
                "error": "factory_semantic_input_required",
                "capabilities": [{
                    "semantic_capability": "source.port",
                    "expected_contract": {"type": "integer"},
                    "evidence": [{"raw": "raw message", "value": 14015}],
                }],
            }
        return {"ok": False, "error": "taxonomy_release_not_published"}

    def execute(upstream_id, expected_revision, runtime_run_id):
        second = upstream_id == "normalization-2"
        return {
            "ok": True,
            "requirement": {
                "requirement_id": upstream_id,
                "parser_release": 1,
                "normalization_release": 2 if second else 1,
                "normalization_field": "source_port" if second else "source_ip",
                "status": "succeeded",
            },
        }

    failed = requirement_service.execute_requirement(
        root_id,
        expected_revision=0,
        normalization_create=lambda payload: {
            "ok": True,
            "requirement": {"requirement_id": f"normalization-{payload['semantic_capability']}", "revision": 0},
        },
        normalization_execute=execute,
        research_runner=research,
        replay_runner=lambda current, release: {"ok": True, "readback": {}},
    )

    assert failed["ok"] is False
    assert failed["error"] == "taxonomy_release_not_published"
    assert failed["requirement"]["status"] == "failed"
    followup_id = failed["requirement"]["checkpoint"]["followup_requirement_id"]
    assert requirement_service.get_requirement(followup_id)["status"] == "failed"
    assert failed["followup"]["error"] == "taxonomy_release_not_published"


def test_zero_upstream_readback_cannot_start_taxonomy_research(taxonomy_service):
    created = requirement_service.create_requirement(requirement())
    calls = {"research": 0}

    def research(current, checkpoint):
        calls["research"] += 1
        return {"ok": True, "taxonomy_release": 1}

    closed = requirement_service.execute_requirement(
        created["requirement"]["requirement_id"],
        expected_revision=0,
        normalization_create=lambda payload: {
            "ok": True,
            "requirement": {"requirement_id": "normalization-1", "revision": 0},
        },
        normalization_execute=lambda *args: {
            "ok": True,
            "requirement": {
                "requirement_id": "normalization-1",
                "parser_release": 0,
                "normalization_release": 0,
                "normalization_field": None,
                "status": "succeeded",
            },
        },
        research_runner=research,
        replay_runner=lambda current, release: {"ok": True, "readback": {}},
    )

    assert closed["ok"] is False and closed["error"] == "requirement_readback_required"
    assert closed["requirement"]["status"] == "failed"
    assert calls["research"] == 0


def test_pending_upstream_resumes_without_duplicate_requirement(taxonomy_service):
    created = requirement_service.create_requirement(requirement())
    requirement_id = created["requirement"]["requirement_id"]
    calls = {"create": 0, "execute": 0}

    def normalization_create(payload):
        calls["create"] += 1
        return {"ok": True, "requirement": {"requirement_id": "normalization-1", "revision": 0}}

    def normalization_execute(upstream_id, expected_revision, runtime_run_id):
        calls["execute"] += 1
        if calls["execute"] == 1:
            return {"ok": False, "requirement": {"requirement_id": upstream_id, "status": "waiting_parser"}}
        return {
            "ok": True,
            "requirement": {
                "requirement_id": upstream_id,
                "parser_release": 1,
                "normalization_release": 1,
                "normalization_field": "source_ip",
                "status": "succeeded",
            },
        }

    pending = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        normalization_create=normalization_create,
        normalization_execute=normalization_execute,
        research_runner=lambda current, checkpoint: {"ok": True, "taxonomy_release": 1},
        replay_runner=lambda current, release: {"ok": True, "readback": {"event": {}}},
    )
    assert pending["error"] == "normalization_requirement_pending"
    assert pending["requirement"]["status"] == "waiting_normalization"
    recovered = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=pending["requirement"]["revision"],
        normalization_create=normalization_create,
        normalization_execute=normalization_execute,
        research_runner=lambda current, checkpoint: {"ok": True, "taxonomy_release": 1},
        replay_runner=lambda current, release: {"ok": True, "readback": {"event": {"src.ip": "192.0.2.10"}}},
    )
    assert recovered["ok"] is True, recovered
    assert calls == {"create": 1, "execute": 2}


def test_failed_research_resumes_succeeded_upstream_without_stale_revision(taxonomy_service):
    created = requirement_service.create_requirement(requirement())
    requirement_id = created["requirement"]["requirement_id"]
    calls = {"create": 0, "research": 0}
    upstream_revisions = []

    def normalization_create(payload):
        calls["create"] += 1
        return {"ok": True, "requirement": {"requirement_id": "normalization-1", "revision": 0}}

    def normalization_execute(upstream_id, expected_revision, runtime_run_id):
        upstream_revisions.append(expected_revision)
        return {
            "ok": True,
            "requirement": {
                "requirement_id": upstream_id,
                "revision": 11,
                "parser_release": 7,
                "normalization_release": 7,
                "normalization_field": "source_ip",
                "status": "succeeded",
                "readback_evidence": {"normalized": {"source_ip": "192.0.2.10"}},
            },
        }

    def research(current, checkpoint):
        calls["research"] += 1
        if calls["research"] == 1:
            return {"ok": False, "error": "taxonomy_release_not_published"}
        return {"ok": True, "taxonomy_release": 4}

    failed = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        normalization_create=normalization_create,
        normalization_execute=normalization_execute,
        research_runner=research,
        replay_runner=lambda current, release: {"ok": True, "readback": {"event": {}}},
    )
    assert failed["requirement"]["status"] == "failed"
    assert failed["requirement"]["checkpoint"]["normalization_revision"] == 11

    recovered = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=failed["requirement"]["revision"],
        normalization_create=normalization_create,
        normalization_execute=normalization_execute,
        research_runner=research,
        replay_runner=lambda current, release: {"ok": True, "readback": {"event": {"src.ip": "192.0.2.10"}}},
    )
    assert recovered["ok"] is True, recovered
    assert recovered["requirement"]["status"] == "succeeded"
    assert recovered["requirement"]["checkpoint"]["normalization_revision"] == 11
    assert recovered["requirement"]["checkpoint"]["upstream_readback"] == {
        "normalized": {"source_ip": "192.0.2.10"},
    }
    assert upstream_revisions == [0, None]
    assert calls == {"create": 1, "research": 2}


def test_storage_rejects_success_without_final_readback(taxonomy_service):
    created = requirement_service.create_requirement(requirement())
    current = SemanticRequirement.model_validate(created["requirement"]).model_copy(update={
        "status": "running",
        "normalization_release": 1,
        "normalization_field": "source_ip",
        "taxonomy_release": 1,
        "revision": 1,
        "history": [SemanticTransition(
            from_status="pending",
            to_status="running",
            at=utcnow(),
            parser_release=0,
            normalization_release=1,
            taxonomy_release=1,
            note="start",
        )],
    })
    with session_scope() as session:
        # pending -> running is not a public transition; use waiting_normalization first.
        current = current.model_copy(update={
            "status": "waiting_normalization",
            "history": [SemanticTransition(
                from_status="pending",
                to_status="waiting_normalization",
                at=utcnow(),
                parser_release=0,
                normalization_release=1,
                taxonomy_release=1,
                note="start",
            )],
        })
        started = requirement_repository.update_requirement(session, current)
        assert started["ok"] is True
    current = SemanticRequirement.model_validate(started["requirement"])
    closing = current.model_copy(update={
        "status": "succeeded",
        "revision": 2,
        "history": [*current.history, SemanticTransition(
            from_status="waiting_normalization",
            to_status="succeeded",
            at=utcnow(),
            parser_release=0,
            normalization_release=1,
            taxonomy_release=1,
            note="unproven close",
        )],
    })
    with session_scope() as session:
        rejected = requirement_repository.update_requirement(session, closing)
        assert rejected["error"] == "requirement_readback_required"
