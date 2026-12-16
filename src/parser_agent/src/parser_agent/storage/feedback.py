from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from parser_agent.domain.models.primitives import canonical_hash

from .db import utc_datetime
from .models import FeedbackRecord


def report_feedback(
    session: Session,
    category: str,
    summary: str,
    evidence: list[str] | None = None,
    blocking: bool = False,
    agent: str = "parser",
    target_agent: str = "",
    proposed_contract: str = "",
    details: dict | None = None,
) -> dict:
    category = category.strip()
    summary = summary.strip()
    if agent not in {"parser", "normalization"}:
        raise ValueError("feedback_agent_must_be_parser_or_normalization")
    if target_agent not in {"", "parser", "normalization"}:
        raise ValueError("feedback_target_agent_must_be_parser_or_normalization")
    if not category or not summary:
        raise ValueError("feedback_category_and_summary_required")
    signature = {"agent": agent, "target_agent": target_agent, "category": category, "summary": summary}
    key = canonical_hash(signature)
    now = utc_datetime()
    inserted = session.execute(pg_insert(FeedbackRecord).values(
        dedup_key=key,
        category=category,
        summary=summary,
        evidence=evidence or [],
        blocking=blocking,
        status="open",
        occurrences=1,
        agent=agent,
        target_agent=target_agent,
        proposed_contract=proposed_contract.strip(),
        details=details or {},
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing(
        index_elements=[FeedbackRecord.dedup_key],
        index_where=text("status = 'open'"),
    ).returning(FeedbackRecord.id))
    record = session.scalar(select(FeedbackRecord).where(
        FeedbackRecord.dedup_key == key,
        FeedbackRecord.status == "open",
    ).with_for_update())
    if record is None:
        raise RuntimeError("feedback_upsert_lost")
    if inserted.scalar_one_or_none() is None:
        record.evidence = list(dict.fromkeys([*record.evidence, *(evidence or [])]))
        record.blocking = record.blocking or blocking
        record.proposed_contract = proposed_contract.strip() or record.proposed_contract
        record.details = {**record.details, **(details or {})}
        record.occurrences += 1
        record.updated_at = now
    session.flush()
    return {
        "ok": True,
        "id": record.id,
        "blocking": record.blocking,
        "agent": record.agent,
        "target_agent": record.target_agent,
    }


def list_feedback(
    session: Session,
    status: str | None = "open",
    agent: str | None = None,
    target_agent: str = "",
    category: str = "",
    query: str = "",
    inbox: bool = False,
) -> list[dict]:
    statement = select(FeedbackRecord).order_by(FeedbackRecord.id.desc())
    if status is not None:
        statement = statement.where(FeedbackRecord.status == status)
    if agent is not None and inbox:
        statement = statement.where(or_(FeedbackRecord.agent == agent, FeedbackRecord.target_agent == agent))
    elif agent is not None:
        statement = statement.where(FeedbackRecord.agent == agent)
    if target_agent:
        statement = statement.where(FeedbackRecord.target_agent == target_agent)
    if category:
        statement = statement.where(FeedbackRecord.category == category)
    records = session.scalars(statement).all()
    normalized_query = query.strip().lower()
    if normalized_query:
        records = [item for item in records if normalized_query in " ".join([
            item.category,
            item.summary,
            item.proposed_contract,
            *item.evidence,
        ]).lower()]
    return [{
        "id": item.id,
        "agent": item.agent,
        "target_agent": item.target_agent,
        "category": item.category,
        "summary": item.summary,
        "evidence": item.evidence,
        "blocking": item.blocking,
        "status": item.status,
        "occurrences": item.occurrences,
        "resolution": item.resolution,
        "proposed_contract": item.proposed_contract,
        "details": item.details,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    } for item in records]


def resolve_feedback(session: Session, feedback_id: int, resolution: str) -> dict:
    record = session.get(FeedbackRecord, feedback_id)
    if record is None:
        return {"ok": False, "error": "feedback_not_found"}
    record.status = "resolved"
    record.resolution = resolution
    record.updated_at = utc_datetime()
    return {"ok": True, "id": feedback_id}
