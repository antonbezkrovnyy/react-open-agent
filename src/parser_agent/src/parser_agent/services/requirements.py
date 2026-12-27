"""Synchronous parser requirement controller with durable checkpoints and replay closing."""

from collections.abc import Callable
from typing import cast

from agent_core.requirements import RequirementEnvelope, expected_revision_error, merge_checkpoint
from parser_agent.domain.models.requirements import ExtractionRequirement, ExtractionRequirementStatus, ExtractionTransition
from parser_agent.storage import requirements as requirement_repository
from parser_agent.storage.db import Session, engine, session_scope, utc_datetime


ResearchRunner = Callable[[ExtractionRequirement, Callable[[dict], None]], dict]
ReplayRunner = Callable[[ExtractionRequirement, int], dict]


def create_requirement(requirement: ExtractionRequirement) -> dict:
    requirement = requirement.identified()
    with session_scope() as session:
        return requirement_repository.save_requirement(session, requirement)


def get_requirement(requirement_id: str) -> dict | None:
    with Session(engine()) as session:
        requirement = requirement_repository.get_requirement(session, requirement_id)
        return None if requirement is None else requirement.model_dump(mode="json")


def list_requirements(
    *,
    status: str | None = None,
    runtime_run_id: str | None = None,
    parent_requirement_id: str | None = None,
    limit: int = 100,
) -> list[dict]:
    with Session(engine()) as session:
        return requirement_repository.list_requirements(
            session,
            status=status,
            runtime_run_id=runtime_run_id,
            parent_requirement_id=parent_requirement_id,
            limit=max(1, min(limit, 100)),
        )


def _transition(
    requirement_id: str,
    target: ExtractionRequirementStatus,
    *,
    note: str,
    parser_release: int | None = None,
    checkpoint: dict | None = None,
    readback: dict | None = None,
) -> dict:
    with session_scope() as session:
        current = requirement_repository.get_requirement(session, requirement_id)
        if current is None:
            return {"ok": False, "error": "requirement_not_found"}
        release = current.parser_release if parser_release is None else parser_release
        event = ExtractionTransition(
            from_status=current.status,
            to_status=target,
            at=utc_datetime().isoformat(),
            parser_release=release,
            note=note,
        )
        updated = current.model_copy(update={
            "status": target,
            "parser_release": release,
            "revision": current.revision + 1,
            "history": [*current.history, event],
            "checkpoint": merge_checkpoint(current.checkpoint, checkpoint),
            "readback_evidence": current.readback_evidence if readback is None else readback,
        })
        return requirement_repository.update_requirement(session, updated)


def checkpoint_requirement(requirement_id: str, checkpoint: dict, *, note: str) -> dict:
    return _transition(requirement_id, "running", checkpoint=checkpoint, note=note)


def execute_requirement(
    requirement_id: str,
    *,
    expected_revision: int | None = None,
    research_runner: ResearchRunner,
    replay_runner: ReplayRunner,
) -> dict:
    """Resume a durable requirement and close only after independent exact replay."""
    with Session(engine()) as session:
        current = requirement_repository.get_requirement(session, requirement_id)
    if current is None:
        return {"ok": False, "error": "requirement_not_found"}
    revision_error = expected_revision_error(cast(RequirementEnvelope, current), expected_revision)
    if revision_error is not None:
        return revision_error
    if current.status == "succeeded":
        return {"ok": True, "requirement": current.model_dump(mode="json"), "deduplicated": True}
    if current.status != "running":
        started = _transition(
            requirement_id,
            "running",
            checkpoint={"stage": "research_requested"},
            note="Parser research requested",
        )
        if not started.get("ok"):
            return started
        current = ExtractionRequirement.model_validate(started["requirement"])

    def checkpoint(values: dict) -> None:
        saved = checkpoint_requirement(requirement_id, values, note="Parser research checkpoint")
        if not saved.get("ok"):
            raise RuntimeError(saved.get("error", "requirement_revision_conflict"))

    try:
        researched = research_runner(current, checkpoint)
    except Exception as error:
        return _transition(
            requirement_id,
            "failed",
            note=f"research_failed:{type(error).__name__}",
            checkpoint={"stage": "research_failed"},
        )
    if not researched.get("ok"):
        return _transition(
            requirement_id,
            "failed",
            note=str(researched.get("error", "requirement_research_failed")),
            checkpoint={"stage": "research_failed", "result": researched},
        )
    parser_release = researched.get("parser_release")
    if not isinstance(parser_release, int) or parser_release <= current.base_parser_release:
        return _transition(
            requirement_id,
            "failed",
            note="requirement_release_mismatch",
            checkpoint={"stage": "release_validation_failed", "result": researched},
        )
    partial = {
        "stage": "research_succeeded",
        "case_id": researched.get("case_id"),
        "research_id": researched.get("research_id"),
        "draft_id": researched.get("draft_id"),
        "parser_release": parser_release,
    }
    checkpoint(partial)
    try:
        replayed = replay_runner(current, parser_release)
    except Exception as error:
        return _transition(
            requirement_id,
            "failed",
            note=f"replay_failed:{type(error).__name__}",
            parser_release=parser_release,
            checkpoint={"stage": "replay_failed"},
        )
    readback = replayed.get("readback") if isinstance(replayed, dict) else None
    if not replayed.get("ok") or replayed.get("parser_release") != parser_release or not isinstance(readback, dict):
        return _transition(
            requirement_id,
            "failed",
            note=str(replayed.get("error", "requirement_replay_failed")),
            parser_release=parser_release,
            checkpoint={"stage": "replay_failed", "result": replayed},
        )
    closed = _transition(
        requirement_id,
        "succeeded",
        note="Exact parser replay and read-back passed",
        parser_release=parser_release,
        checkpoint={"stage": "replay_passed"},
        readback=readback,
    )
    if closed.get("ok"):
        closed["readback"] = readback
    return closed


def complete_requirement(requirement_id: str, parser_release: int, readback: dict) -> dict:
    """Close a Dream-researched requirement after exact golden replay and read-back.

    Used by the autonomous Dream loop, which performs research itself; here we only
    advance the durable state (pending/running → running → succeeded) and enforce
    the release/read-back closing gates.
    """
    started = _transition(requirement_id, "running", note="Dream extraction research completed")
    if not started.get("ok"):
        return started
    return _transition(
        requirement_id,
        "succeeded",
        note="Exact parser replay and read-back passed",
        parser_release=parser_release,
        readback=readback,
    )
