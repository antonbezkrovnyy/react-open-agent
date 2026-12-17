from sqlalchemy import select, text

from normalization_agent.storage.db import Session, engine, ensure_schema, insert_for, session_scope, utcnow
from normalization_agent.storage.models import NormalizationFeedbackRecord
from parser_agent.domain.models.primitives import canonical_hash


CAPABILITY_CATEGORIES = {
    "missing_tool",
    "overbroad_tool",
    "unclear_tool_contract",
    "missing_context",
    "missing_evidence",
    "unsupported_transform",
    "validation_loop",
}


def report_feedback(
    category: str,
    summary: str,
    evidence: list[str] | None = None,
    blocking: bool = False,
    target_agent: str = "",
    proposed_contract: str = "",
    details: dict | None = None,
) -> dict:
    category = category.strip()
    summary = summary.strip()
    if not category or not summary:
        raise ValueError("feedback_category_and_summary_required")
    if target_agent not in {"", "parser", "normalization", "mapper"}:
        raise ValueError("invalid_normalization_feedback_target")
    key = canonical_hash({"category": category, "summary": summary, "target_agent": target_agent})
    with session_scope() as session:
        now = utcnow()
        inserted = session.execute(insert_for(session, NormalizationFeedbackRecord).values(
            dedup_key=key,
            category=category,
            summary=summary,
            evidence=evidence or [],
            blocking=blocking,
            status="open",
            occurrences=1,
            target_agent=target_agent,
            proposed_contract=proposed_contract.strip(),
            details=details or {},
            created_at=now,
            updated_at=now,
        ).on_conflict_do_nothing(
            index_elements=[NormalizationFeedbackRecord.dedup_key],
            index_where=text("status = 'open'"),
        ).returning(NormalizationFeedbackRecord.id))
        record = session.scalar(select(NormalizationFeedbackRecord).where(
            NormalizationFeedbackRecord.dedup_key == key,
            NormalizationFeedbackRecord.status == "open",
        ).with_for_update())
        if record is None:
            raise RuntimeError("feedback_not_found")
        if inserted.scalar_one_or_none() is None:
            record.evidence = list(dict.fromkeys([*record.evidence, *(evidence or [])]))
            record.blocking = record.blocking or blocking
            record.proposed_contract = proposed_contract.strip() or record.proposed_contract
            record.details = {**record.details, **(details or {})}
            record.occurrences += 1
            record.updated_at = now
        session.flush()
        return {"ok": True, "id": record.id, "blocking": record.blocking, "target_agent": record.target_agent}


def capability_problem(
    category: str,
    goal: str,
    attempt: str,
    tool_name: str = "",
    error: str = "",
    evidence: list[str] | None = None,
    proposed_contract: str = "",
    blocking: bool = True,
) -> dict:
    return report_feedback(
        category,
        attempt,
        evidence,
        blocking,
        proposed_contract=proposed_contract,
        details={"goal": goal, "tool_name": tool_name, "error": error},
    )


def runner_problem(
    category: str,
    message: str,
    recovery: str | None = None,
    evidence: list[str] | None = None,
    details: object = None,
    **references,
) -> dict:
    """Провал раннер-гейта цикла: blocking-фидбек с диагнозом, замыкается resolve_recovered."""
    summary = message if recovery is None else f"{message} {recovery}"
    return report_feedback(
        category,
        summary,
        evidence,
        blocking=True,
        proposed_contract=recovery or "",
        details={"references": references, "details": details},
    )


def resolve_recovered(feedback_ids: list[int], resolution: str) -> None:
    """Замыкание контура: пропущенный ответ закрывает все фидбеки этого прогона."""
    for feedback_id in dict.fromkeys(feedback_ids):
        resolve_feedback(feedback_id, resolution)


def list_feedback(status: str | None = "open", category: str = "", query: str = "") -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        statement = select(NormalizationFeedbackRecord).order_by(NormalizationFeedbackRecord.id.desc())
        if status is not None:
            statement = statement.where(NormalizationFeedbackRecord.status == status)
        if category:
            statement = statement.where(NormalizationFeedbackRecord.category == category)
        records = session.scalars(statement).all()
    normalized_query = query.strip().lower()
    if normalized_query:
        records = [record for record in records if normalized_query in " ".join([
            record.category,
            record.summary,
            record.proposed_contract,
            *record.evidence,
        ]).lower()]
    return [{
        "id": record.id,
        "agent": "normalization",
        "target_agent": record.target_agent,
        "category": record.category,
        "summary": record.summary,
        "evidence": record.evidence,
        "blocking": record.blocking,
        "status": record.status,
        "occurrences": record.occurrences,
        "resolution": record.resolution,
        "proposed_contract": record.proposed_contract,
        "details": record.details,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    } for record in records]


def resolve_feedback(feedback_id: int, resolution: str) -> dict:
    if not resolution.strip():
        return {"ok": False, "error": "feedback_resolution_required"}
    with session_scope() as session:
        record = session.get(NormalizationFeedbackRecord, feedback_id, with_for_update=True)
        if record is None:
            return {"ok": False, "error": "feedback_not_found"}
        if record.status == "resolved":
            return {"ok": True, "id": record.id, "status": "unchanged"}
        record.status = "resolved"
        record.resolution = resolution.strip()
        record.updated_at = utcnow()
        return {"ok": True, "id": record.id, "status": "resolved"}
