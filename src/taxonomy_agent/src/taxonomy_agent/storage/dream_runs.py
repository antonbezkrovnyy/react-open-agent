"""Durable taxonomy Dream runs with owner-token compare-and-swap lease transitions."""

from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from taxonomy_agent.storage.db import as_utc_datetime, utc_datetime
from taxonomy_agent.storage.models import TaxonomyDreamRunRecord

TERMINAL_STATUSES = {"succeeded", "failed", "dead_letter", "interrupted"}


def _iso(value: datetime | None) -> str | None:
    return as_utc_datetime(value).isoformat() if value is not None else None


def _to_dict(record: TaxonomyDreamRunRecord) -> dict:
    return {
        "dream_run_id": record.dream_run_id,
        "task_key": record.task_key,
        "trigger": record.trigger,
        "mode": record.mode,
        "registry_mode": record.registry_mode,
        "base_release": record.base_release,
        "normalization_release": record.normalization_release,
        "status": record.status,
        "options": record.options or {},
        "manifest": record.manifest or {},
        "report": record.report or {},
        "metrics": record.metrics or {},
        "trace_path": record.trace_path,
        "error": record.error,
        "retry_of": record.retry_of,
        "lease_owner": record.lease_owner,
        "next_retry_at": _iso(record.next_retry_at),
        "lease_expires_at": _iso(record.lease_expires_at),
        "created_at": _iso(record.created_at),
        "started_at": _iso(record.started_at),
        "finished_at": _iso(record.finished_at),
    }


def create_run(session: Session, dream_run_id: str, *, task_key: str, trigger: str, mode: str, registry_mode: str,
               base_release: int, normalization_release: int, options: dict, manifest: dict, trace_path: str,
               lease_seconds: int = 3600) -> dict:
    """Create one pending attempt with a unique owner token and absolute lease."""
    now = utc_datetime()
    record = TaxonomyDreamRunRecord(
        dream_run_id=dream_run_id,
        task_key=task_key,
        trigger=trigger,
        mode=mode,
        registry_mode=registry_mode,
        base_release=base_release,
        normalization_release=normalization_release,
        status="pending",
        options=options,
        manifest=manifest,
        report={},
        metrics={},
        trace_path=trace_path,
        retry_of=options.get("retry_of"),
        lease_owner=uuid4().hex,
        lease_expires_at=now + timedelta(seconds=lease_seconds),
        created_at=now,
    )
    session.add(record)
    session.flush()
    return _to_dict(record)


def get_run(session: Session, dream_run_id: str) -> dict | None:
    """Return one complete durable run or None."""
    record = session.get(TaxonomyDreamRunRecord, dream_run_id)
    return None if record is None else _to_dict(record)


def start_run(session: Session, dream_run_id: str, lease_owner: str, *, lease_seconds: int) -> dict | None:
    """Start only the same pending owner whose lease has not expired."""
    now = utc_datetime()
    result = session.execute(update(TaxonomyDreamRunRecord).execution_options(synchronize_session=False).where(
        TaxonomyDreamRunRecord.dream_run_id == dream_run_id,
        TaxonomyDreamRunRecord.lease_owner == lease_owner,
        TaxonomyDreamRunRecord.status == "pending",
        TaxonomyDreamRunRecord.lease_expires_at > now,
    ).values(status="running", started_at=now, finished_at=None,
             lease_expires_at=now + timedelta(seconds=lease_seconds)))
    if getattr(result, "rowcount", 0) != 1:
        return None
    session.expire_all()
    return get_run(session, dream_run_id)


def renew_lease(session: Session, dream_run_id: str, lease_owner: str, *, lease_seconds: int) -> bool:
    """Renew only the current running owner."""
    now = utc_datetime()
    result = session.execute(update(TaxonomyDreamRunRecord).execution_options(synchronize_session=False).where(
        TaxonomyDreamRunRecord.dream_run_id == dream_run_id,
        TaxonomyDreamRunRecord.lease_owner == lease_owner,
        TaxonomyDreamRunRecord.status == "running",
        TaxonomyDreamRunRecord.lease_expires_at > now,
    ).values(lease_expires_at=now + timedelta(seconds=lease_seconds)))
    return getattr(result, "rowcount", 0) == 1


def finish_run(session: Session, dream_run_id: str, lease_owner: str, *, status: str, report: dict, manifest: dict,
               metrics: dict, error: str | None, options: dict,
               next_retry_at: datetime | None = None) -> dict | None:
    """Finish only the same unexpired running owner and never overwrite another terminal state."""
    if status not in TERMINAL_STATUSES:
        raise ValueError("taxonomy_dream_application_failed")
    now = utc_datetime()
    result = session.execute(update(TaxonomyDreamRunRecord).execution_options(synchronize_session=False).where(
        TaxonomyDreamRunRecord.dream_run_id == dream_run_id,
        TaxonomyDreamRunRecord.lease_owner == lease_owner,
        TaxonomyDreamRunRecord.status == "running",
        TaxonomyDreamRunRecord.lease_expires_at > now,
    ).values(
        status=status,
        report=report,
        manifest=manifest,
        metrics=metrics,
        error=error,
        options=options,
        retry_of=options.get("retry_of"),
        next_retry_at=next_retry_at,
        lease_expires_at=None,
        lease_owner=None,
        finished_at=now,
    ))
    if getattr(result, "rowcount", 0) != 1:
        return None
    session.expire_all()
    return get_run(session, dream_run_id)


def recover_expired(session: Session) -> list[dict]:
    """Finalize only expired pending/running owners as interrupted."""
    now = utc_datetime()
    records = session.scalars(select(TaxonomyDreamRunRecord).where(
        TaxonomyDreamRunRecord.status.in_(["pending", "running"]),
        TaxonomyDreamRunRecord.lease_expires_at <= now,
    )).all()
    recovered = []
    for record in records:
        before = _to_dict(record)
        options = {**(record.options or {}), "next_retry_at": now.isoformat()}
        result = session.execute(update(TaxonomyDreamRunRecord).execution_options(synchronize_session=False).where(
            TaxonomyDreamRunRecord.dream_run_id == record.dream_run_id,
            TaxonomyDreamRunRecord.status == record.status,
            TaxonomyDreamRunRecord.lease_owner == record.lease_owner,
            TaxonomyDreamRunRecord.lease_expires_at == record.lease_expires_at,
        ).values(
            status="interrupted",
            error="taxonomy_dream_lease_expired",
            options=options,
            next_retry_at=now,
            lease_expires_at=None,
            lease_owner=None,
            finished_at=now,
        ))
        if getattr(result, "rowcount", 0) == 1:
            recovered.append({**before, "recovery_options": options})
    session.flush()
    return recovered


def list_runs(session: Session, status: str | None = None, limit: int = 50) -> list[dict]:
    """List durable run metadata newest first without deleting history."""
    statement = select(TaxonomyDreamRunRecord).order_by(
        TaxonomyDreamRunRecord.created_at.desc(),
    ).limit(limit)
    if status is not None:
        statement = statement.where(TaxonomyDreamRunRecord.status == status)
    return [_to_dict(record) for record in session.scalars(statement).all()]


def latest_task_run(session: Session, task_key: str, mode: str) -> dict | None:
    """Read the newest attempt for one stable task and review/apply mode."""
    record = session.scalar(select(TaxonomyDreamRunRecord).where(
        TaxonomyDreamRunRecord.task_key == task_key,
        TaxonomyDreamRunRecord.mode == mode,
    ).order_by(TaxonomyDreamRunRecord.created_at.desc()).limit(1))
    return None if record is None else _to_dict(record)
