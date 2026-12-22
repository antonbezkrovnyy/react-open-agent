"""Durable Taxonomy semantic requirements with CAS and protected closing."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.requirements import SemanticRequirement
from taxonomy_agent.storage.db import insert_for, utcnow
from taxonomy_agent.storage.models import TaxonomySemanticRequirementRecord


TRANSITIONS = {
    ("pending", "waiting_normalization"),
    ("waiting_normalization", "waiting_normalization"),
    ("waiting_normalization", "running"),
    ("waiting_normalization", "succeeded"),
    ("waiting_normalization", "failed"),
    ("waiting_normalization", "blocked"),
    ("running", "running"),
    ("running", "succeeded"),
    ("running", "failed"),
    ("running", "blocked"),
    ("failed", "waiting_normalization"),
    ("blocked", "waiting_normalization"),
}
IMMUTABLE_FIELDS = (
    "requirement_id",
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
    "base_taxonomy_release",
)


def save_requirement(session: Session, requirement: SemanticRequirement) -> dict:
    if requirement.status != "pending" or requirement.revision != 0:
        raise ValueError("invalid_requirement_transition")
    now = utcnow()
    inserted = session.execute(insert_for(session, TaxonomySemanticRequirementRecord).values(
        requirement_id=requirement.requirement_id,
        dedup_key=requirement.dedup_key,
        upstream_requirement_id=requirement.upstream_requirement_id,
        runtime_run_id=requirement.runtime_run_id,
        parser_id=requirement.parser_id,
        semantic_capability=requirement.semantic_capability,
        status=requirement.status,
        revision=requirement.revision,
        base_parser_release=requirement.base_parser_release,
        base_normalization_release=requirement.base_normalization_release,
        base_taxonomy_release=requirement.base_taxonomy_release,
        payload=requirement.model_dump(mode="json"),
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing().returning(TaxonomySemanticRequirementRecord.requirement_id))
    if inserted.scalar_one_or_none() is not None:
        session.flush()
        return {"ok": True, "deduplicated": False, "requirement": requirement.model_dump(mode="json")}
    record = session.scalar(select(TaxonomySemanticRequirementRecord).where(
        TaxonomySemanticRequirementRecord.dedup_key == requirement.dedup_key,
    ).with_for_update())
    if record is None:
        raise RuntimeError("requirement_not_found")
    existing = SemanticRequirement.model_validate(record.payload)
    if existing.requirement_id != requirement.requirement_id:
        return {"ok": False, "error": "requirement_conflict"}
    return {"ok": True, "deduplicated": True, "requirement": existing.model_dump(mode="json")}


def get_requirement(session: Session, requirement_id: str) -> SemanticRequirement | None:
    record = session.get(TaxonomySemanticRequirementRecord, requirement_id)
    return None if record is None else SemanticRequirement.model_validate(record.payload)


def update_requirement(session: Session, requirement: SemanticRequirement) -> dict:
    record = session.get(TaxonomySemanticRequirementRecord, requirement.requirement_id, with_for_update=True)
    if record is None:
        return {"ok": False, "error": "requirement_not_found"}
    if requirement.revision != record.revision + 1:
        return {"ok": False, "error": "requirement_revision_conflict"}
    previous = SemanticRequirement.model_validate(record.payload)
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
    if previous.upstream_requirement_id is not None and previous.upstream_requirement_id != requirement.upstream_requirement_id:
        return {"ok": False, "error": "requirement_payload_mutation_forbidden"}
    if len(requirement.history) != len(previous.history) + 1 or requirement.history[:-1] != previous.history:
        return {"ok": False, "error": "requirement_history_mismatch"}
    event = requirement.history[-1]
    if (
        event.from_status != previous.status
        or event.to_status != requirement.status
        or event.parser_release != requirement.parser_release
        or event.normalization_release != requirement.normalization_release
        or event.taxonomy_release != requirement.taxonomy_release
    ):
        return {"ok": False, "error": "requirement_history_mismatch"}
    if requirement.status == "succeeded":
        if requirement.normalization_field is None or requirement.readback_evidence is None:
            return {"ok": False, "error": "requirement_readback_required"}
        if requirement.normalization_release < requirement.base_normalization_release:
            return {"ok": False, "error": "requirement_release_mismatch"}
        if requirement.taxonomy_release < requirement.base_taxonomy_release:
            return {"ok": False, "error": "requirement_release_mismatch"}
    record.payload = next_payload
    record.status = requirement.status
    record.revision = requirement.revision
    record.updated_at = utcnow()
    session.flush()
    return {"ok": True, "requirement": next_payload}


def list_requirements(
    session: Session,
    *,
    status: str | None = None,
    runtime_run_id: str | None = None,
    limit: int = 100,
) -> list[dict]:
    statement = select(TaxonomySemanticRequirementRecord).order_by(TaxonomySemanticRequirementRecord.updated_at.desc()).limit(limit)
    if status is not None:
        statement = statement.where(TaxonomySemanticRequirementRecord.status == status)
    if runtime_run_id is not None:
        statement = statement.where(TaxonomySemanticRequirementRecord.runtime_run_id == runtime_run_id)
    return [SemanticRequirement.model_validate(record.payload).model_dump(mode="json") for record in session.scalars(statement).all()]
