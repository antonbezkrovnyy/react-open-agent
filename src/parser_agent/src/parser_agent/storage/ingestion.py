from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from parser_agent.domain.models.primitives import canonical_hash

from .db import advisory_xact_lock, utc_datetime
from .models import IngestionRecord


def _to_dict(record: IngestionRecord) -> dict:
    return {
        "ingestion_id": record.ingestion_id,
        "raw": record.raw,
        "target_mode": record.target_mode,
        "status": record.status,
        "attempts": record.attempts,
        "next_retry_at": record.next_retry_at.isoformat() if record.next_retry_at else None,
        "response": record.response,
        "error": record.error,
        "trace_path": record.trace_path,
        "created_at": record.created_at.isoformat(),
        "updated_at": record.updated_at.isoformat(),
        "finished_at": record.finished_at.isoformat() if record.finished_at else None,
    }


def ingestion_id(raw: str, target_mode: str) -> str:
    return canonical_hash({"identity_version": 2, "target_mode": target_mode, "raw": raw})


def enqueue(
    session: Session,
    raw: str,
    trace_path: str,
    *,
    target_mode: str,
    max_pending: int,
) -> dict:
    if not raw.strip():
        raise ValueError("ingestion_empty_raw")
    if target_mode not in {"native", "mp"}:
        raise ValueError("ingestion_invalid_target_mode")
    identifier = ingestion_id(raw, target_mode)
    # Dedup is checked before backpressure and serialized per target. Legacy native
    # rows used canonical_hash(raw) before migration 0009 and remain valid identities.
    advisory_xact_lock(session, f"parser_ingestion_enqueue:{target_mode}")
    identifiers = [identifier]
    if target_mode == "native":
        identifiers.append(canonical_hash(raw))
    for candidate in identifiers:
        existing = session.get(IngestionRecord, candidate)
        if existing is not None and existing.target_mode == target_mode:
            return _to_dict(existing)
    pending = session.scalar(select(func.count()).select_from(IngestionRecord).where(
        IngestionRecord.status.in_(["pending", "running", "failed"]),
        IngestionRecord.target_mode == target_mode,
    ))
    assert pending is not None
    if pending >= max_pending:
        raise RuntimeError("ingestion_backpressure")
    now = utc_datetime()
    session.execute(pg_insert(IngestionRecord).values(
        ingestion_id=identifier,
        raw=raw,
        target_mode=target_mode,
        status="pending",
        attempts=0,
        trace_path=trace_path,
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing(index_elements=[IngestionRecord.ingestion_id]))
    record = session.get(IngestionRecord, identifier)
    assert record is not None
    return _to_dict(record)


def get(session: Session, ingestion_id: str, *, for_update: bool = False) -> dict | None:
    record = session.get(IngestionRecord, ingestion_id, with_for_update=for_update)
    return None if record is None else _to_dict(record)


def next_pending(session: Session, limit: int, *, target_mode: str) -> list[dict]:
    now = utc_datetime()
    records = session.scalars(select(IngestionRecord).where(
        IngestionRecord.status.in_(["pending", "failed"]),
        IngestionRecord.target_mode == target_mode,
        (IngestionRecord.next_retry_at.is_(None) | (IngestionRecord.next_retry_at <= now)),
    ).order_by(IngestionRecord.created_at).limit(limit).with_for_update()).all()
    return [_to_dict(record) for record in records]


def list_records(session: Session, status: str | None = None, limit: int = 100) -> list[dict]:
    statement = select(IngestionRecord).order_by(IngestionRecord.created_at.desc()).limit(limit)
    if status is not None:
        statement = statement.where(IngestionRecord.status == status)
    return [_to_dict(record) for record in session.scalars(statement).all()]


def mark_running(session: Session, ingestion_id: str) -> dict | None:
    record = session.get(IngestionRecord, ingestion_id, with_for_update=True)
    if record is None:
        return None
    record.status = "running"
    record.attempts += 1
    record.updated_at = utc_datetime()
    session.flush()
    return _to_dict(record)


def mark_finished(
    session: Session,
    ingestion_id: str,
    status: str,
    *,
    response: dict | None = None,
    error: str | None = None,
    next_retry_at=None,
) -> dict | None:
    record = session.get(IngestionRecord, ingestion_id, with_for_update=True)
    if record is None:
        return None
    record.status = status
    record.response = response
    record.error = error
    record.next_retry_at = next_retry_at
    now = utc_datetime()
    record.updated_at = now
    record.finished_at = now if status in {"covered", "researched", "dead_letter"} else None
    session.flush()
    return _to_dict(record)


def recover_stale(session: Session, stale_after_seconds: int) -> int:
    cutoff = utc_datetime().timestamp() - stale_after_seconds
    records = session.scalars(select(IngestionRecord).where(
        IngestionRecord.status == "running",
    ).with_for_update()).all()
    changed = 0
    for record in records:
        if record.updated_at.timestamp() > cutoff:
            continue
        record.status = "failed"
        record.next_retry_at = utc_datetime()
        record.error = "ingestion_lease_expired"
        record.updated_at = utc_datetime()
        changed += 1
    session.flush()
    return changed
