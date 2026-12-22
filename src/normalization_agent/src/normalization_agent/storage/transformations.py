"""Durable semantic transformation requirements with CAS and protected closing."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from normalization_agent.domain.models.transformations import TransformationRequirement
from normalization_agent.storage.db import insert_for, utcnow
from normalization_agent.storage.models import TransformationRequirementRecord


TRANSITIONS = {
    ("pending", "running"),
    ("running", "running"),
    ("running", "waiting_parser"),
    ("running", "succeeded"),
    ("running", "failed"),
    ("running", "blocked"),
    ("waiting_parser", "waiting_parser"),
    ("waiting_parser", "running"),
    ("waiting_parser", "succeeded"),
    ("waiting_parser", "failed"),
    ("waiting_parser", "blocked"),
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
    "semantic_capability",
    "expected_contract",
    "evidence",
    "capabilities",
    "blocking",
    "base_parser_release",
    "base_normalization_release",
)


def save_requirement(session: Session, requirement: TransformationRequirement) -> dict:
    if requirement.status != "pending" or requirement.revision != 0:
        raise ValueError("invalid_requirement_transition")
    now = utcnow()
    inserted = session.execute(insert_for(session, TransformationRequirementRecord).values(
        requirement_id=requirement.requirement_id,
        dedup_key=requirement.dedup_key,
        parent_requirement_id=requirement.parent_requirement_id,
        runtime_run_id=requirement.runtime_run_id,
        parser_requirement_id=requirement.parser_requirement_id,
        parser_id=requirement.parser_id,
        semantic_capability=requirement.semantic_capability,
        status=requirement.status,
        revision=requirement.revision,
        base_parser_release=requirement.base_parser_release,
        base_normalization_release=requirement.base_normalization_release,
        payload=requirement.model_dump(mode="json"),
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing().returning(TransformationRequirementRecord.requirement_id))
    if inserted.scalar_one_or_none() is not None:
        session.flush()
        return {"ok": True, "deduplicated": False, "requirement": requirement.model_dump(mode="json")}
    record = session.scalar(select(TransformationRequirementRecord).where(
        TransformationRequirementRecord.dedup_key == requirement.dedup_key,
    ).with_for_update())
    if record is None:
        raise RuntimeError("requirement_not_found")
    existing = TransformationRequirement.model_validate(record.payload)
    if existing.requirement_id != requirement.requirement_id:
        return {"ok": False, "error": "requirement_conflict"}
    return {"ok": True, "deduplicated": True, "requirement": existing.model_dump(mode="json")}


def get_requirement(session: Session, requirement_id: str) -> TransformationRequirement | None:
    record = session.get(TransformationRequirementRecord, requirement_id)
    return None if record is None else TransformationRequirement.model_validate(record.payload)


def update_requirement(session: Session, requirement: TransformationRequirement) -> dict:
    record = session.get(TransformationRequirementRecord, requirement.requirement_id, with_for_update=True)
    if record is None:
        return {"ok": False, "error": "requirement_not_found"}
    if requirement.revision != record.revision + 1:
        return {"ok": False, "error": "requirement_revision_conflict"}
    previous = TransformationRequirement.model_validate(record.payload)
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
    if previous.parser_requirement_id is not None and previous.parser_requirement_id != requirement.parser_requirement_id:
        return {"ok": False, "error": "requirement_payload_mutation_forbidden"}
    if len(requirement.history) != len(previous.history) + 1 or requirement.history[:-1] != previous.history:
        return {"ok": False, "error": "requirement_history_mismatch"}
    event = requirement.history[-1]
    if (
        event.from_status != previous.status
        or event.to_status != requirement.status
        or event.parser_release != requirement.parser_release
        or event.normalization_release != requirement.normalization_release
    ):
        return {"ok": False, "error": "requirement_history_mismatch"}
    if requirement.status == "succeeded":
        if requirement.normalization_release < requirement.base_normalization_release:
            return {"ok": False, "error": "requirement_release_mismatch"}
        if requirement.parser_requirement_id is not None and requirement.parser_release <= requirement.base_parser_release:
            return {"ok": False, "error": "requirement_release_mismatch"}
        if requirement.normalization_field is None or requirement.readback_evidence is None:
            return {"ok": False, "error": "requirement_readback_required"}
    record.payload = next_payload
    record.status = requirement.status
    record.revision = requirement.revision
    record.parser_requirement_id = requirement.parser_requirement_id
    record.updated_at = utcnow()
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
    statement = select(TransformationRequirementRecord).order_by(TransformationRequirementRecord.updated_at.desc()).limit(limit)
    if status is not None:
        statement = statement.where(TransformationRequirementRecord.status == status)
    if runtime_run_id is not None:
        statement = statement.where(TransformationRequirementRecord.runtime_run_id == runtime_run_id)
    if parent_requirement_id is not None:
        statement = statement.where(TransformationRequirementRecord.parent_requirement_id == parent_requirement_id)
    return [TransformationRequirement.model_validate(record.payload).model_dump(mode="json") for record in session.scalars(statement).all()]
