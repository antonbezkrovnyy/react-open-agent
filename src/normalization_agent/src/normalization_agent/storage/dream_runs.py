"""Durable Dream runs with owner-token compare-and-swap lease transitions."""
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from normalization_agent.storage.db import as_utc_datetime, utc_datetime
from normalization_agent.storage.models import NormalizationDreamRunRecord

TERMINAL_STATUSES = {"succeeded", "failed", "dead_letter", "interrupted"}


def _iso(value: datetime | None) -> str | None:
    return as_utc_datetime(value).isoformat() if value is not None else None


def _to_dict(record: NormalizationDreamRunRecord) -> dict:
    return {
        "id": record.id,
        "dream_run_id": record.dream_run_id,
        "task_key": record.task_key,
        "applied": record.applied,
        "trigger": record.trigger,
        "mode": record.mode,
        "base_release": record.base_release,
        "parser_release": record.parser_release,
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


def create_run(
    session: Session,
    dream_run_id: str,
    *,
    task_key: str,
    trigger: str,
    mode: str,
    base_release: int,
    parser_release: int,
    options: dict,
    manifest: dict,
    trace_path: str,
    lease_expires_at: datetime | None = None,
    lease_owner: str | None = None,
) -> dict:
    record = NormalizationDreamRunRecord(
        dream_run_id=dream_run_id,
        task_key=task_key,
        applied=mode == "apply",
        trigger=trigger,
        mode=mode,
        base_release=base_release,
        parser_release=parser_release,
        status="pending",
        options=options,
        manifest=manifest,
        report={},
        metrics={},
        trace_path=trace_path,
        retry_of=options.get("retry_of"),
        lease_owner=lease_owner or uuid4().hex,
        lease_expires_at=lease_expires_at or utc_datetime() + timedelta(seconds=3600),
        created_at=utc_datetime(),
    )
    session.add(record)
    session.flush()
    return _to_dict(record)


def get_run(session: Session, dream_run_id: str, *, for_update: bool = False) -> dict | None:
    statement = select(NormalizationDreamRunRecord).where(
        NormalizationDreamRunRecord.dream_run_id == dream_run_id,
    )
    if for_update:
        statement = statement.with_for_update()
    record = session.scalar(statement)
    return None if record is None else _to_dict(record)


def start_run(session: Session, dream_run_id: str, lease_owner: str, *, lease_seconds: int) -> dict | None:
    now = utc_datetime()
    result = session.execute(update(NormalizationDreamRunRecord).execution_options(synchronize_session=False).where(
        NormalizationDreamRunRecord.dream_run_id == dream_run_id,
        NormalizationDreamRunRecord.lease_owner == lease_owner,
        NormalizationDreamRunRecord.status == "pending",
        NormalizationDreamRunRecord.lease_expires_at > now,
    ).values(
        status="running",
        started_at=now,
        finished_at=None,
        lease_expires_at=now + timedelta(seconds=lease_seconds),
    ))
    if getattr(result, "rowcount", 0) != 1:
        return None
    session.expire_all()
    return get_run(session, dream_run_id)


def renew_lease(session: Session, dream_run_id: str, lease_owner: str, *, lease_seconds: int) -> bool:
    now = utc_datetime()
    result = session.execute(update(NormalizationDreamRunRecord).execution_options(synchronize_session=False).where(
        NormalizationDreamRunRecord.dream_run_id == dream_run_id,
        NormalizationDreamRunRecord.lease_owner == lease_owner,
        NormalizationDreamRunRecord.status == "running",
        NormalizationDreamRunRecord.lease_expires_at > now,
    ).values(lease_expires_at=now + timedelta(seconds=lease_seconds)))
    return getattr(result, "rowcount", 0) == 1


def finish_run(
    session: Session,
    dream_run_id: str,
    lease_owner: str,
    *,
    status: str,
    report: dict,
    manifest: dict,
    metrics: dict,
    error: str | None,
    options: dict,
    next_retry_at: datetime | None = None,
) -> dict | None:
    """Finish only the same unexpired running owner; never overwrite another terminal state."""
    if status not in TERMINAL_STATUSES:
        raise ValueError("normalization_dream_application_failed")
    now = utc_datetime()
    result = session.execute(update(NormalizationDreamRunRecord).execution_options(synchronize_session=False).where(
        NormalizationDreamRunRecord.dream_run_id == dream_run_id,
        NormalizationDreamRunRecord.lease_owner == lease_owner,
        NormalizationDreamRunRecord.status == "running",
        NormalizationDreamRunRecord.lease_expires_at > now,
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


def update_run(
    session: Session,
    dream_run_id: str,
    *,
    status: str,
    report: dict,
    manifest: dict | None = None,
    metrics: dict | None = None,
    error: str | None = None,
    options: dict | None = None,
    next_retry_at: datetime | None = None,
    lease_expires_at: datetime | None = None,
    lease_owner: str | None = None,
    lease_seconds: int = 3600,
) -> dict | None:
    """Compatibility facade over the same CAS transitions used by the scheduler."""
    current = get_run(session, dream_run_id)
    if current is None:
        return None
    owner = lease_owner or current["lease_owner"]
    if owner is None:
        return None
    if status == "running":
        if current["status"] == "pending":
            started = start_run(session, dream_run_id, owner, lease_seconds=lease_seconds)
        elif current["status"] == "running" and current["lease_owner"] == owner:
            started = current if renew_lease(session, dream_run_id, owner, lease_seconds=lease_seconds) else None
        else:
            started = None
        if started is None:
            return None
        if lease_expires_at is not None:
            session.execute(update(NormalizationDreamRunRecord).execution_options(synchronize_session=False).where(
                NormalizationDreamRunRecord.dream_run_id == dream_run_id,
                NormalizationDreamRunRecord.lease_owner == owner,
                NormalizationDreamRunRecord.status == "running",
            ).values(lease_expires_at=as_utc_datetime(lease_expires_at)))
            session.expire_all()
        return get_run(session, dream_run_id)
    if current["status"] == "pending":
        current = start_run(session, dream_run_id, owner, lease_seconds=lease_seconds)
        if current is None:
            return None
    return finish_run(
        session,
        dream_run_id,
        owner,
        status=status,
        report=report,
        manifest=manifest if manifest is not None else current["manifest"],
        metrics=metrics if metrics is not None else current["metrics"],
        error=error,
        options=options if options is not None else current["options"],
        next_retry_at=next_retry_at,
    )


def recover_expired(
    session: Session,
    *,
    now: datetime | None = None,
    legacy_grace_seconds: int = 0,
) -> list[dict]:
    """Recover only the original pending/running owner whose absolute lease expired."""
    now = as_utc_datetime(now or utc_datetime())
    candidates = session.scalars(select(NormalizationDreamRunRecord).where(
        NormalizationDreamRunRecord.status.in_(["pending", "running"]),
    )).all()
    recovered = []
    for record in candidates:
        lease = as_utc_datetime(record.lease_expires_at) if record.lease_expires_at is not None else None
        if lease is None:
            # Compatibility only for legacy rows that predate lease timestamps.
            lease = as_utc_datetime(record.created_at) + timedelta(seconds=legacy_grace_seconds)
        if lease > now:
            continue
        before = _to_dict(record)
        owner_predicate = (
            NormalizationDreamRunRecord.lease_owner == record.lease_owner
            if record.lease_owner is not None else NormalizationDreamRunRecord.lease_owner.is_(None)
        )
        options = {**(record.options or {}), "next_retry_at": now.isoformat()}
        expiry_predicate = (
            NormalizationDreamRunRecord.lease_expires_at <= now
            if record.lease_expires_at is not None else NormalizationDreamRunRecord.lease_expires_at.is_(None)
        )
        result = session.execute(update(NormalizationDreamRunRecord).execution_options(synchronize_session=False).where(
            NormalizationDreamRunRecord.dream_run_id == record.dream_run_id,
            NormalizationDreamRunRecord.status == record.status,
            owner_predicate,
            expiry_predicate,
        ).values(
            status="interrupted",
            error="normalization_dream_lease_expired",
            next_retry_at=now,
            options=options,
            lease_expires_at=None,
            lease_owner=None,
            finished_at=now,
        ))
        if getattr(result, "rowcount", 0) == 1:
            recovered.append({**before, "recovery_options": options})
    session.flush()
    return recovered


def list_runs(session: Session, status: str | None = None, limit: int = 50) -> list[dict]:
    statement = select(NormalizationDreamRunRecord).order_by(
        NormalizationDreamRunRecord.created_at.desc(),
        NormalizationDreamRunRecord.id.desc(),
    ).limit(limit)
    if status is not None:
        statement = statement.where(NormalizationDreamRunRecord.status == status)
    return [_to_dict(record) for record in session.scalars(statement).all()]


def latest_task_run(session: Session, task_key: str, mode: str) -> dict | None:
    record = session.scalar(select(NormalizationDreamRunRecord).where(
        NormalizationDreamRunRecord.task_key == task_key,
        NormalizationDreamRunRecord.mode == mode,
    ).order_by(NormalizationDreamRunRecord.created_at.desc(), NormalizationDreamRunRecord.id.desc()).limit(1))
    return None if record is None else _to_dict(record)
