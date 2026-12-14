"""Репозиторий extraction-требований: дедуп, state-machine переходов, неизменяемость payload."""
from sqlalchemy import select

from normalization_agent.domain.models.requirements import ExtractionRequirement, RequirementTransition
from normalization_agent.storage.db import Session, engine, ensure_schema, session_scope, utcnow
from normalization_agent.storage.models import ExtractionRequirementRecord


REQUIREMENT_TRANSITIONS = {
    ("evidence_validated", "accepted"),
    ("accepted", "implemented"),
    ("implemented", "regression_passed"),
    ("regression_passed", "active"),
    ("active", "accepted"),
}
REQUIREMENT_IMMUTABLE_FIELDS = (
    "family_id",
    "parser_id",
    "field",
    "expected_contract",
    "evidence",
    "golden_tests",
    "impact",
    "base_parser_release",
)


def save_requirement(requirement: ExtractionRequirement, parser_release: int) -> dict:
    if requirement.status != "proposed":
        raise ValueError("new requirement must be proposed")
    with session_scope() as session:
        existing = session.scalar(select(ExtractionRequirementRecord).where(
            ExtractionRequirementRecord.dedup_key == requirement.dedup_key,
        ))
        if existing is not None:
            existing_requirement = ExtractionRequirement.model_validate(existing.payload)
            if existing_requirement.requirement_id != requirement.requirement_id:
                return {
                    "ok": False,
                    "error": "requirement_conflict",
                    "errors": ["same_field_contract_has_different_syntax_evidence_or_release"],
                    "existing_requirement_id": existing_requirement.requirement_id,
                    "existing_revision": existing_requirement.revision,
                    "existing_status": existing_requirement.status,
                }
        if existing is not None and existing.status != "rejected":
            return {
                "ok": True,
                "deduplicated": True,
                "requirement": existing_requirement.model_dump(mode="json"),
            }
        if existing is not None:
            previous = ExtractionRequirement.model_validate(existing.payload)
            event = RequirementTransition(
                from_status="rejected",
                to_status="evidence_validated",
                at=utcnow(),
                parser_release=parser_release,
                note="Reopened after new deterministic pre-gates",
            )
            reopened = requirement.model_copy(update={
                "status": "evidence_validated",
                "parser_release": parser_release,
                "base_parser_release": parser_release,
                "revision": previous.revision + 1,
                "history": [*previous.history, event],
            })
            existing.payload = reopened.model_dump(mode="json")
            existing.status = reopened.status
            existing.revision = reopened.revision
            existing.base_parser_release = reopened.base_parser_release
            existing.updated_at = utcnow()
            return {"ok": True, "requirement": reopened.model_dump(mode="json"), "deduplicated": True, "reopened": True}
        now = utcnow()
        proposed = requirement.model_copy(update={"parser_release": parser_release})
        session.add(ExtractionRequirementRecord(
            requirement_id=proposed.requirement_id,
            dedup_key=proposed.dedup_key,
            parser_id=proposed.parser_id,
            field=proposed.field,
            payload=proposed.model_dump(mode="json"),
            status="proposed",
            revision=0,
            base_parser_release=proposed.base_parser_release,
            created_at=now,
            updated_at=now,
        ))
        session.flush()
        event = RequirementTransition(
            from_status="proposed",
            to_status="evidence_validated",
            at=now,
            parser_release=parser_release,
            note="Deterministic pre-gates passed",
        )
        validated = proposed.model_copy(update={
            "status": "evidence_validated",
            "revision": 1,
            "history": [event],
        })
        record = session.get(ExtractionRequirementRecord, proposed.requirement_id)
        if record is None:
            # запись добавлена и flush'нута в этой же транзакции; отсутствие — сломанный инвариант
            raise RuntimeError("requirement_not_found")
        record.payload = validated.model_dump(mode="json")
        record.status = validated.status
        record.revision = validated.revision
        return {
            "ok": True,
            "deduplicated": False,
            "requirement": validated.model_dump(mode="json"),
        }


def get_requirement(requirement_id: str) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        record = session.get(ExtractionRequirementRecord, requirement_id)
        if record is None:
            return None
        return {
            "requirement": ExtractionRequirement.model_validate(record.payload),
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }


def update_requirement(requirement: ExtractionRequirement) -> dict:
    with session_scope() as session:
        record = session.get(ExtractionRequirementRecord, requirement.requirement_id, with_for_update=True)
        if record is None:
            return {"ok": False, "error": "requirement_not_found"}
        if requirement.revision != record.revision + 1:
            return {"ok": False, "error": "requirement_revision_conflict"}
        previous = ExtractionRequirement.model_validate(record.payload)
        transition = (previous.status, requirement.status)
        allowed = transition in REQUIREMENT_TRANSITIONS or (
            requirement.status == "rejected" and previous.status not in {"active", "rejected"}
        )
        if not allowed:
            return {"ok": False, "error": "invalid_requirement_transition", "status": previous.status, "target": requirement.status}
        previous_payload = previous.model_dump(mode="json")
        next_payload = requirement.model_dump(mode="json")
        if any(previous_payload[name] != next_payload[name] for name in REQUIREMENT_IMMUTABLE_FIELDS):
            return {"ok": False, "error": "requirement_payload_mutation_forbidden"}
        if len(requirement.history) != len(previous.history) + 1 or requirement.history[:-1] != previous.history:
            return {"ok": False, "error": "requirement_history_mismatch"}
        event = requirement.history[-1]
        if event.from_status != previous.status or event.to_status != requirement.status or event.parser_release != requirement.parser_release:
            return {"ok": False, "error": "requirement_history_mismatch"}
        if requirement.status == "rejected" and not event.note.strip():
            return {"ok": False, "error": "rejection_note_required"}
        record.payload = next_payload
        record.status = requirement.status
        record.revision = requirement.revision
        record.updated_at = utcnow()
        return {"ok": True, "requirement": requirement.model_dump(mode="json")}


def list_requirements(status: str = "", parser_id: str = "") -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        statement = select(ExtractionRequirementRecord).order_by(ExtractionRequirementRecord.updated_at.desc())
        if status:
            statement = statement.where(ExtractionRequirementRecord.status == status)
        if parser_id:
            statement = statement.where(ExtractionRequirementRecord.parser_id == parser_id)
        return [ExtractionRequirement.model_validate(record.payload).model_dump(mode="json") for record in session.scalars(statement).all()]
