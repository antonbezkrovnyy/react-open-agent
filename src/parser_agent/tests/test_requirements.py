import pytest

from parser_agent.domain.models.requirements import (
    ExtractionContract,
    ExtractionGolden,
    ExtractionRequirement,
    ExtractionTransition,
)
from parser_agent.services import requirements as requirement_service
from parser_agent.services.runtime import RuntimeParser
from parser_agent.services.exchange import resolve_request
from parser_agent.storage import requirements as requirement_repository
from parser_agent.storage.db import session_scope, utc_datetime


pytestmark = pytest.mark.db


def requirement(field="required_capture") -> ExtractionRequirement:
    return ExtractionRequirement(
        parent_requirement_id="parent-1",
        causation_ids=["root-1", "parent-1"],
        runtime_run_id="a" * 32,
        parser_id="custom.event",
        field=field,
        expected_contract=ExtractionContract(type="string"),
        evidence=["raw message"],
        golden_tests=[ExtractionGolden(raw="raw message", expected={field: "raw message"})],
        base_parser_release=0,
    ).identified()


def test_requirement_resume_checkpoints_and_protected_closing():
    created = requirement_service.create_requirement(requirement())
    assert created["ok"] is True and created["deduplicated"] is False
    requirement_id = created["requirement"]["requirement_id"]
    calls = {"research": 0, "replay": 0}

    def research(current, checkpoint):
        calls["research"] += 1
        checkpoint({"case_id": "case-1", "draft_id": "draft-1"})
        return {"ok": True, "parser_release": 1, "case_id": "case-1", "research_id": 7, "draft_id": "draft-1"}

    def replay(current, parser_release):
        calls["replay"] += 1
        assert current.field == "required_capture"
        return {
            "ok": True,
            "parser_release": parser_release,
            "readback": {"captures": {"required_capture": "raw message"}, "errors": []},
        }

    closed = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        research_runner=research,
        replay_runner=replay,
    )
    assert closed["ok"] is True, closed
    stored = closed["requirement"]
    assert stored["status"] == "succeeded"
    assert stored["parser_release"] == 1
    assert stored["checkpoint"]["case_id"] == "case-1"
    assert stored["checkpoint"]["draft_id"] == "draft-1"
    assert stored["checkpoint"]["stage"] == "replay_passed"
    assert stored["readback_evidence"]["captures"]["required_capture"] == "raw message"

    repeated = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=stored["revision"],
        research_runner=research,
        replay_runner=replay,
    )
    assert repeated["ok"] is True and repeated["deduplicated"] is True
    assert calls == {"research": 1, "replay": 1}
    stale = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        research_runner=research,
        replay_runner=replay,
    )
    assert stale["error"] == "requirement_revision_conflict"


def test_replay_rejects_active_release_mismatch(monkeypatch):
    runtime = RuntimeParser()
    monkeypatch.setattr(runtime, "parse", lambda raw, parser_id: {
        "ok": True,
        "captures": {"required_capture": "raw message"},
        "parser_release": 2,
    })

    rejected = runtime.replay_extraction_requirement(requirement(), 1)

    assert rejected["ok"] is False
    assert rejected["error"] == "requirement_release_mismatch"
    assert rejected["expected"] == 1
    assert rejected["actual"] == 2


@pytest.mark.parametrize(("contract_type", "captured", "expected"), [
    ("string", 1, 1),
    ("integer", True, 1),
])
def test_replay_rejects_wrong_capture_type_and_bool_int_equivalence(monkeypatch, contract_type, captured, expected):
    current = requirement().model_copy(update={
        "expected_contract": ExtractionContract(type=contract_type),
        "golden_tests": [ExtractionGolden(raw="raw message", expected={"required_capture": expected})],
    })
    runtime = RuntimeParser()
    monkeypatch.setattr(runtime, "parse", lambda raw, parser_id: {
        "ok": True,
        "captures": {"required_capture": captured},
        "parser_release": 1,
    })

    rejected = runtime.replay_extraction_requirement(current, 1)

    assert rejected["ok"] is False
    assert rejected["error"] == "requirement_replay_failed"
    assert rejected["field"] == "required_capture"


def test_replay_accepts_declared_integer_capture_with_exact_golden_type(monkeypatch):
    current = requirement().model_copy(update={
        "expected_contract": ExtractionContract(type="integer"),
        "golden_tests": [ExtractionGolden(raw="raw message", expected={"required_capture": "1"})],
    })
    runtime = RuntimeParser()
    monkeypatch.setattr(runtime, "parse", lambda raw, parser_id: {
        "ok": True,
        "captures": {"required_capture": "1"},
        "parser_release": 1,
    })

    replayed = runtime.replay_extraction_requirement(current, 1)

    assert replayed["ok"] is True, replayed
    assert replayed["parser_release"] == 1


def test_legacy_exchange_resolve_cannot_close_typed_requirement():
    created = requirement_service.create_requirement(requirement("legacy_resolve_capture"))
    requirement_id = created["requirement"]["requirement_id"]
    legacy = resolve_request(requirement_id, "must not close a typed extraction requirement")
    assert legacy["error"] == "exchange_request_not_found"
    current = requirement_service.get_requirement(requirement_id)
    assert current["status"] == "pending"
    assert current["revision"] == 0


def test_failed_execution_resumes_without_duplicate_creation():
    created = requirement_service.create_requirement(requirement("resumable_capture"))
    requirement_id = created["requirement"]["requirement_id"]
    failed = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=0,
        research_runner=lambda current, checkpoint: {"ok": False, "error": "requirement_research_failed"},
        replay_runner=lambda current, release: {"ok": True},
    )
    assert failed["requirement"]["status"] == "failed"
    revision = failed["requirement"]["revision"]
    recovered = requirement_service.execute_requirement(
        requirement_id,
        expected_revision=revision,
        research_runner=lambda current, checkpoint: {"ok": True, "parser_release": 2},
        replay_runner=lambda current, release: {
            "ok": True,
            "parser_release": release,
            "readback": {"captures": {"resumable_capture": "raw message"}},
        },
    )
    assert recovered["ok"] is True, recovered
    assert recovered["requirement"]["status"] == "succeeded"
    assert requirement_service.create_requirement(requirement("resumable_capture"))["deduplicated"] is True


def test_storage_rejects_success_without_release_or_readback():
    created = requirement_service.create_requirement(requirement("unproven_capture"))
    current = ExtractionRequirement.model_validate(created["requirement"]).model_copy(update={
        "status": "running",
        "revision": 1,
        "history": [ExtractionTransition(
            from_status="pending",
            to_status="running",
            at=utc_datetime().isoformat(),
            parser_release=0,
            note="start",
        )],
    })
    with session_scope() as session:
        started = requirement_repository.update_requirement(session, current)
        assert started["ok"] is True
    current = ExtractionRequirement.model_validate(started["requirement"])
    closing = current.model_copy(update={
        "status": "succeeded",
        "parser_release": 1,
        "revision": 2,
        "history": [*current.history, ExtractionTransition(
            from_status="running",
            to_status="succeeded",
            at=utc_datetime().isoformat(),
            parser_release=1,
            note="unproven close",
        )],
    })
    with session_scope() as session:
        rejected = requirement_repository.update_requirement(session, closing)
        assert rejected["error"] == "requirement_readback_required"
    with_readback = closing.model_copy(update={"readback_evidence": {"captures": {}}})
    with_readback = with_readback.model_copy(update={"parser_release": 0})
    with_readback = with_readback.model_copy(update={
        "history": [*current.history, ExtractionTransition(
            from_status="running",
            to_status="succeeded",
            at=utc_datetime().isoformat(),
            parser_release=0,
            note="stale close",
        )],
    })
    with session_scope() as session:
        stale = requirement_repository.update_requirement(session, with_readback)
        assert stale["error"] == "requirement_release_mismatch"


def test_storage_rejects_invalid_initial_transition_and_immutable_updates():
    with session_scope() as session:
        with pytest.raises(ValueError, match="^invalid_requirement_transition$"):
            requirement_repository.save_requirement(session, requirement().model_copy(update={
                "status": "running",
                "revision": 1,
            }))

    created = requirement_service.create_requirement(requirement("guarded_capture"))
    current = ExtractionRequirement.model_validate(created["requirement"])
    running_event = ExtractionTransition(
        from_status="pending",
        to_status="running",
        at=utc_datetime().isoformat(),
        parser_release=0,
        note="start",
    )
    with session_scope() as session:
        invalid_transition = requirement_repository.update_requirement(session, current.model_copy(update={
            "status": "succeeded",
            "revision": 1,
            "history": [ExtractionTransition(
                from_status="pending",
                to_status="succeeded",
                at=utc_datetime().isoformat(),
                parser_release=0,
                note="skip running",
            )],
        }))
        assert invalid_transition["error"] == "invalid_requirement_transition"

        mutated = requirement_repository.update_requirement(session, current.model_copy(update={
            "field": "mutated_capture",
            "status": "running",
            "revision": 1,
            "history": [running_event],
        }))
        assert mutated["error"] == "requirement_payload_mutation_forbidden"

        missing_history = requirement_repository.update_requirement(session, current.model_copy(update={
            "status": "running",
            "revision": 1,
            "history": [],
        }))
        assert missing_history["error"] == "requirement_history_mismatch"

