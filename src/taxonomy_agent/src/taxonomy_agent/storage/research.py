"""Durable per-run taxonomy research repository."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from taxonomy_agent.storage.db import insert_for, utcnow
from taxonomy_agent.storage.models import TaxonomyResearchRecord


def _research(record: TaxonomyResearchRecord, *, include_response: bool = True) -> dict:
    result = {
        "research_id": record.id,
        "run_id": record.run_id,
        "case_id": record.case_id,
        "parser_id": record.parser_id,
        "base_release": record.base_release,
        "parser_release": record.parser_release,
        "normalization_release": record.normalization_release,
        "task": record.task,
        "status": record.status,
        "observation": record.observation,
        "model_metrics": record.model_metrics,
        "draft_id": record.draft_id,
        "error": record.error,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }
    if include_response:
        result["response"] = record.response
    return result


def start_research(
    session: Session,
    *,
    run_id: str,
    case_id: str | None,
    parser_id: str,
    base_release: int,
    parser_release: int,
    normalization_release: int,
    task: str,
    observation: dict,
) -> dict:
    now = utcnow()
    values = {
        "run_id": run_id,
        "case_id": case_id,
        "parser_id": parser_id,
        "base_release": base_release,
        "parser_release": parser_release,
        "normalization_release": normalization_release,
        "task": task,
        "status": "running",
        "observation": observation,
        "response": {},
        "model_metrics": {},
        "draft_id": None,
        "error": None,
        "created_at": now,
        "updated_at": now,
    }
    session.execute(insert_for(session, TaxonomyResearchRecord).values(**values).on_conflict_do_nothing(
        index_elements=[TaxonomyResearchRecord.run_id],
    ))
    record = session.scalar(select(TaxonomyResearchRecord).where(TaxonomyResearchRecord.run_id == run_id))
    if record is None:
        raise RuntimeError("taxonomy_research_not_found")
    return {"ok": True, **_research(record, include_response=False)}


def finish_research(session: Session, research_id: int, result: dict) -> dict:
    """Allow exactly one running-to-terminal transition under a row lock."""
    record = session.get(TaxonomyResearchRecord, research_id, with_for_update=True)
    if record is None:
        return {"ok": False, "error": "taxonomy_research_not_found"}
    if record.status != "running":
        return {"ok": False, "error": "taxonomy_research_already_finished", "status": record.status}
    record.status = "completed" if result.get("ok") else "failed"
    record.response = result
    record.model_metrics = result.get("model_metrics", {})
    record.draft_id = (result.get("draft") or {}).get("draft_id")
    record.error = result.get("error")
    record.updated_at = utcnow()
    session.flush()
    return {"ok": True, **_research(record, include_response=False)}


def get_research(session: Session, research_id: int) -> dict | None:
    record = session.get(TaxonomyResearchRecord, research_id)
    return _research(record) if record is not None else None


def list_research(session: Session, *, parser_id: str = "", status: str = "", limit: int = 100) -> list[dict]:
    statement = select(TaxonomyResearchRecord).order_by(TaxonomyResearchRecord.id.desc())
    if parser_id:
        statement = statement.where(TaxonomyResearchRecord.parser_id == parser_id)
    if status:
        statement = statement.where(TaxonomyResearchRecord.status == status)
    return [_research(record, include_response=False) for record in session.scalars(statement.limit(limit)).all()]
