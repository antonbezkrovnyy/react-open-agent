"""Taxonomy capability feedback with dialect-compatible open-item upserts."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from parser_agent.domain.models.primitives import canonical_hash
from taxonomy_agent.storage.db import insert_for, utcnow
from taxonomy_agent.storage.models import TaxonomyFeedbackRecord


def _feedback(record: TaxonomyFeedbackRecord) -> dict:
    return {
        "id": record.id,
        "run_id": record.run_id,
        "case_id": record.case_id,
        "category": record.category,
        "summary": record.summary,
        "evidence": record.evidence,
        "blocking": record.blocking,
        "status": record.status,
        "occurrences": record.occurrences,
        "proposed_contract": record.proposed_contract,
        "details": record.details,
        "resolution": record.resolution,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def report_feedback(
    session: Session,
    *,
    category: str,
    summary: str,
    run_id: str | None,
    case_id: str | None,
    evidence: list[str],
    blocking: bool,
    proposed_contract: str = "",
    details: dict | None = None,
) -> dict:
    key = canonical_hash({"run_id": run_id, "category": category, "summary": summary})
    now = utcnow()
    values = {
        "dedup_key": key,
        "run_id": run_id,
        "case_id": case_id,
        "category": category,
        "summary": summary,
        "evidence": evidence,
        "blocking": blocking,
        "status": "open",
        "occurrences": 1,
        "proposed_contract": proposed_contract.strip(),
        "details": details or {},
        "resolution": "",
        "created_at": now,
        "updated_at": now,
    }
    inserted = session.execute(insert_for(session, TaxonomyFeedbackRecord).values(**values).on_conflict_do_nothing(
        index_elements=[TaxonomyFeedbackRecord.dedup_key],
    ).returning(TaxonomyFeedbackRecord.id))
    record = session.scalar(select(TaxonomyFeedbackRecord).where(
        TaxonomyFeedbackRecord.dedup_key == key,
    ).with_for_update())
    if record is None:
        raise RuntimeError("taxonomy_feedback_not_found")
    if inserted.scalar_one_or_none() is None:
        record.evidence = list(dict.fromkeys([*record.evidence, *evidence]))
        record.blocking = record.blocking or blocking
        record.status = "open"
        record.proposed_contract = proposed_contract.strip() or record.proposed_contract
        record.details = {**record.details, **(details or {})}
        record.occurrences += 1
        record.updated_at = now
    session.flush()
    return {"ok": True, "id": record.id, "blocking": record.blocking, "occurrences": record.occurrences}


def list_feedback(session: Session, *, status: str | None = "open", run_id: str | None = None) -> list[dict]:
    statement = select(TaxonomyFeedbackRecord).order_by(TaxonomyFeedbackRecord.id.desc())
    if status is not None:
        statement = statement.where(TaxonomyFeedbackRecord.status == status)
    if run_id is not None:
        statement = statement.where(TaxonomyFeedbackRecord.run_id == run_id)
    return [_feedback(record) for record in session.scalars(statement).all()]


def resolve_feedback(session: Session, feedback_id: int, resolution: str) -> dict:
    record = session.get(TaxonomyFeedbackRecord, feedback_id, with_for_update=True)
    if record is None:
        return {"ok": False, "error": "taxonomy_feedback_not_found"}
    if record.status == "resolved":
        return {"ok": True, "id": record.id, "status": "unchanged"}
    record.status = "resolved"
    record.resolution = resolution.strip()
    record.updated_at = utcnow()
    return {"ok": True, "id": record.id, "status": "resolved"}
