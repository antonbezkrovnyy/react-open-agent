from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import utc_datetime
from .models import DreamRunRecord


def _to_dict(record: DreamRunRecord) -> dict:
    return {
        "dream_run_id": record.dream_run_id,
        "trigger": record.trigger,
        "mode": record.mode,
        "status": record.status,
        "base_release": record.base_release,
        "parser_ids": record.parser_ids,
        "evidence": record.evidence,
        "options": record.options,
        "report": record.report,
        "trace_path": record.trace_path,
        "metrics": record.metrics,
        "error": record.error,
        "created_at": record.created_at.isoformat(),
        "started_at": record.started_at.isoformat() if record.started_at else None,
        "finished_at": record.finished_at.isoformat() if record.finished_at else None,
    }


def create_run(
    session: Session,
    dream_run_id: str,
    *,
    trigger: str,
    mode: str,
    base_release: int,
    parser_ids: list[str],
    evidence: list[str],
    options: dict,
    trace_path: str,
) -> dict:
    record = DreamRunRecord(
        dream_run_id=dream_run_id,
        trigger=trigger,
        mode=mode,
        status="pending",
        base_release=base_release,
        parser_ids=parser_ids,
        evidence=evidence,
        options=options,
        report={},
        trace_path=trace_path,
        metrics={},
        created_at=utc_datetime(),
    )
    session.add(record)
    session.flush()
    return _to_dict(record)


def get_run(session: Session, dream_run_id: str, *, for_update: bool = False) -> dict | None:
    record = session.get(DreamRunRecord, dream_run_id, with_for_update=for_update)
    return None if record is None else _to_dict(record)


def update_run(
    session: Session,
    dream_run_id: str,
    *,
    status: str,
    report: dict,
    metrics: dict | None = None,
    error: str | None = None,
    options: dict | None = None,
) -> dict | None:
    record = session.get(DreamRunRecord, dream_run_id, with_for_update=True)
    if record is None:
        return None
    record.status = status
    record.report = report
    record.metrics = metrics or {}
    if options is not None:
        record.options = options
    record.error = error
    now = utc_datetime()
    if status == "running" and record.started_at is None:
        record.started_at = now
    if status in {"succeeded", "failed", "interrupted"}:
        record.finished_at = now
    session.flush()
    return _to_dict(record)


def list_runs(session: Session, status: str | None = None, limit: int = 50) -> list[dict]:
    statement = select(DreamRunRecord).order_by(DreamRunRecord.created_at.desc()).limit(limit)
    if status is not None:
        statement = statement.where(DreamRunRecord.status == status)
    return [_to_dict(record) for record in session.scalars(statement).all()]
