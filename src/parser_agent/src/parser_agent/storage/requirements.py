"""Durable parser extraction requirements with CAS, immutable contracts and closing gates."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from parser_agent.domain.models.requirements import ExtractionRequirement
from parser_agent.storage.db import utc_datetime
from parser_agent.storage.models import ExtractionRequirementRecord


TRANSITIONS = {
    ("pending", "running"),
    ("running", "running"),
    ("running", "succeeded"),
    ("running", "failed"),
    ("running", "blocked"),
    ("failed", "running"),
    ("blocked", "running"),
}
IMMUTABLE_FIELDS = (
    "requirement_id",
    "parent_requirement_id",
    "causation_ids",
    "runtime_run_id",
    "sender",
    "recipient",
    "parser_id",
    "field",
    "expected_contract",
    "evidence",
    "golden_tests",
    "blocking",
    "base_parser_release",
)


def save_requirement(session: Session, requirement: ExtractionRequirement) -> dict:
    if requirement.status != "pending" or requirement.revision != 0:
        raise ValueError("invalid_requirement_transition")
    now = utc_datetime()
    inserted = session.execute(pg_insert(ExtractionRequirementRecord).values(
        requirement_id=requirement.requirement_id,
        dedup_key=requirement.dedup_key,
        parent_requirement_id=requirement.parent_requirement_id,
        runtime_run_id=requirement.runtime_run_id,
        parser_id=requirement.parser_id,
        field=requirement.field,
        status=requirement.status,
        revision=requirement.revision,
        base_parser_release=requirement.base_parser_release,
        payload=requirement.model_dump(mode="json"),
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing(index_elements=[ExtractionRequirementRecord.dedup_key]).returning(
        ExtractionRequirementRecord.requirement_id,
    ))
    if inserted.scalar_one_or_none() is not None:
        session.flush()
        return {"ok": True, "deduplicated": False, "requirement": requirement.model_dump(mode="json")}
    record = session.scalar(select(ExtractionRequirementRecord).where(
        ExtractionRequirementRecord.dedup_key == requirement.dedup_key,
    ).with_for_update())
    if record is None:
        raise RuntimeError("requirement_not_found")
    existing = ExtractionRequirement.model_validate(record.payload)
    if existing.requirement_id != requirement.requirement_id:
        return {"ok": False, "error": "requirement_conflict"}
    return {"ok": True, "deduplicated": True, "requirement": existing.model_dump(mode="json")}


def get_requirement(session: Session, requirement_id: str) -> ExtractionRequirement | None:
    record = session.get(ExtractionRequirementRecord, requirement_id)
    return None if record is None else ExtractionRequirement.model_validate(record.payload)


def update_requirement(session: Session, requirement: ExtractionRequirement) -> dict:
    record = session.get(ExtractionRequirementRecord, requirement.requirement_id, with_for_update=True)
    if record is None:
        return {"ok": False, "error": "requirement_not_found"}
    if requirement.revision != record.revision + 1:
        return {"ok": False, "error": "requirement_revision_conflict"}
    previous = ExtractionRequirement.model_validate(record.payload)
    if (previous.status, requirement.status) not in TRANSITIONS:
        return {
            "ok": False,
            "error": "invalid_requirement_transition",
            "status": previous.status,
            "target": requirement.status,
        }
    previous_payload = previous.model_dump(mode="json")
    next_payload = requirement.model_dump(mode="json")
    if any(previous_payload[name] != next_payload[name] for name in IMMUTABLE_FIELDS):
        return {"ok": False, "error": "requirement_payload_mutation_forbidden"}
    if len(requirement.history) != len(previous.history) + 1 or requirement.history[:-1] != previous.history:
        return {"ok": False, "error": "requirement_history_mismatch"}
    event = requirement.history[-1]
    if (
        event.from_status != previous.status
        or event.to_status != requirement.status
        or event.parser_release != requirement.parser_release
    ):
        return {"ok": False, "error": "requirement_history_mismatch"}
    if requirement.status == "succeeded":
        if requirement.parser_release <= requirement.base_parser_release:
            return {"ok": False, "error": "requirement_release_mismatch"}
        if requirement.readback_evidence is None:
            return {"ok": False, "error": "requirement_readback_required"}
    record.payload = next_payload
    record.status = requirement.status
    record.revision = requirement.revision
    record.updated_at = utc_datetime()
    session.flush()
    return {"ok": True, "requirement": next_payload}


def list_requirements(
    session: Session,
    *,
    status: str | None = None,
    runtime_run_id: str | None = None,
    parent_requirement_id: str | None = None,
    limit: int = 100,
) -> list[dict]:
    statement = select(ExtractionRequirementRecord).order_by(ExtractionRequirementRecord.updated_at.desc()).limit(limit)
    if status is not None:
        statement = statement.where(ExtractionRequirementRecord.status == status)
    if runtime_run_id is not None:
        statement = statement.where(ExtractionRequirementRecord.runtime_run_id == runtime_run_id)
    if parent_requirement_id is not None:
        statement = statement.where(ExtractionRequirementRecord.parent_requirement_id == parent_requirement_id)
    return [ExtractionRequirement.model_validate(record.payload).model_dump(mode="json") for record in session.scalars(statement).all()]
