"""Persistent typed taxonomy outbox with atomic admission and owner-token CAS leases."""

from datetime import datetime, timedelta
import json
from uuid import uuid4

from normalization_agent.domain.models.registry import NormalizationResult
from parser_agent.domain.models.primitives import canonical_hash
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from taxonomy_agent.storage.db import as_utc_datetime, insert_for, utc_datetime
from taxonomy_agent.storage.models import TaxonomyIngestionRecord

ADMISSION_LOCK = "taxonomy_ingestion_admission"
DUE_STATUSES = ("pending", "failed")
TERMINAL_STATUSES = ("covered", "researched", "dead_letter")


def identity(mode: str, normalized: NormalizationResult | dict, parser_release: int, normalization_release: int,
             factory_record: dict | None = None) -> str:
    """Identify work by exact typed input, selected runtime and both upstream releases."""
    if mode not in {"native", "mp"}:
        raise ValueError("taxonomy_ingestion_mode_invalid")
    validated = NormalizationResult.model_validate(normalized)
    return canonical_hash({
        "mode": mode,
        "normalized": validated.model_dump(mode="json"),
        "parser_release": parser_release,
        "normalization_release": normalization_release,
        "factory_record": factory_record or {},
    })


def _iso(value: datetime | None) -> str | None:
    return as_utc_datetime(value).isoformat() if value is not None else None


def _to_dict(record: TaxonomyIngestionRecord) -> dict:
    return {
        "ingestion_id": record.ingestion_id,
        "mode": record.mode,
        "normalized": record.normalized,
        "parser_release": record.parser_release,
        "normalization_release": record.normalization_release,
        "factory_record": record.factory_record,
        "task": record.task,
        "status": record.status,
        "attempts": record.attempts,
        "lease_owner": record.lease_owner,
        "next_retry_at": _iso(record.next_retry_at),
        "lease_expires_at": _iso(record.lease_expires_at),
        "response": record.response,
        "error": record.error,
        "trace_path": record.trace_path,
        "created_at": _iso(record.created_at),
        "updated_at": _iso(record.updated_at),
        "finished_at": _iso(record.finished_at),
    }


def _serialize_admission(session: Session) -> None:
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:name))"), {"name": ADMISSION_LOCK})


def enqueue(session: Session, mode: str, normalized: NormalizationResult | dict, *, parser_release: int,
            normalization_release: int, factory_record: dict | None = None, task: str = "", trace_path: str = "",
            max_pending: int = 10000) -> dict:
    """Deduplicate exact work before enforcing the pending/running/failed cap."""
    validated = NormalizationResult.model_validate(normalized)
    if not validated.ok or validated.errors:
        raise ValueError("taxonomy_ingestion_invalid_input")
    metadata = factory_record or {}
    identifier = identity(mode, validated, parser_release, normalization_release, metadata)
    _serialize_admission(session)
    existing = session.get(TaxonomyIngestionRecord, identifier)
    if existing is not None:
        return {**_to_dict(existing), "deduplicated": True}
    pending = session.scalar(select(func.count()).select_from(TaxonomyIngestionRecord).where(
        TaxonomyIngestionRecord.status.in_(["pending", "running", "failed"]),
    ))
    if pending is not None and pending >= max_pending:
        raise RuntimeError("taxonomy_ingestion_backpressure")
    now = utc_datetime()
    values = {
        "ingestion_id": identifier,
        "mode": mode,
        "normalized": validated.model_dump(mode="json"),
        "parser_release": parser_release,
        "normalization_release": normalization_release,
        "factory_record": metadata,
        "task": task,
        "status": "pending",
        "attempts": 0,
        "trace_path": trace_path,
        "created_at": now,
        "updated_at": now,
    }
    if session.get_bind().dialect.name == "sqlite":
        inserted = session.execute(text(
            "INSERT INTO taxonomy_ingestion_outbox "
            "(ingestion_id, mode, normalized, parser_release, normalization_release, factory_record, task, status, "
            "attempts, trace_path, created_at, updated_at) "
            "SELECT :ingestion_id, :mode, :normalized, :parser_release, :normalization_release, :factory_record, "
            ":task, 'pending', 0, :trace_path, :created_at, :updated_at "
            "WHERE (SELECT COUNT(*) FROM taxonomy_ingestion_outbox "
            "WHERE status IN ('pending', 'running', 'failed')) < :max_pending "
            "ON CONFLICT (ingestion_id) DO NOTHING RETURNING ingestion_id"
        ), {
            **values,
            "normalized": json.dumps(values["normalized"], ensure_ascii=False, sort_keys=True),
            "factory_record": json.dumps(values["factory_record"], ensure_ascii=False, sort_keys=True),
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "max_pending": max_pending,
        }).scalar_one_or_none()
        if inserted is None:
            existing = session.get(TaxonomyIngestionRecord, identifier)
            if existing is not None:
                return {**_to_dict(existing), "deduplicated": True}
            raise RuntimeError("taxonomy_ingestion_backpressure")
    else:
        inserted = session.execute(insert_for(session, TaxonomyIngestionRecord).values(
            **values,
        ).on_conflict_do_nothing(
            index_elements=[TaxonomyIngestionRecord.ingestion_id],
        ).returning(TaxonomyIngestionRecord.ingestion_id)).scalar_one_or_none()
    record = session.get(TaxonomyIngestionRecord, identifier)
    if record is None:
        raise RuntimeError("taxonomy_ingestion_not_found")
    return {**_to_dict(record), "deduplicated": inserted is None}


def get(session: Session, ingestion_id: str) -> dict | None:
    """Read one complete durable record without returning an ORM object."""
    record = session.get(TaxonomyIngestionRecord, ingestion_id)
    return None if record is None else _to_dict(record)


def list_records(session: Session, status: str | None = None, limit: int = 100,
                 mode: str | None = None) -> list[dict]:
    """List newest records with optional exact status/mode filters."""
    statement = select(TaxonomyIngestionRecord).order_by(TaxonomyIngestionRecord.created_at.desc()).limit(limit)
    if status is not None:
        statement = statement.where(TaxonomyIngestionRecord.status == status)
    if mode is not None:
        statement = statement.where(TaxonomyIngestionRecord.mode == mode)
    return [_to_dict(record) for record in session.scalars(statement).all()]


def _attempt_trace_path(record: TaxonomyIngestionRecord, attempt: int, owner: str) -> str:
    base = record.trace_path.split("/attempt-", 1)[0].removesuffix(".trace.jsonl")
    return f"{base}/attempt-{attempt:04d}-{owner}.trace.jsonl"


def claim_next(session: Session, *, ingestion_id: str | None = None, mode: str | None = None,
               lease_seconds: int = 3600, lease_owner: str | None = None) -> dict | None:
    """Claim one due row just in time using attempts and status as an ownership fence."""
    now = utc_datetime()
    due = (
        TaxonomyIngestionRecord.status.in_(DUE_STATUSES),
        TaxonomyIngestionRecord.next_retry_at.is_(None) | (TaxonomyIngestionRecord.next_retry_at <= now),
    )
    statement = select(TaxonomyIngestionRecord).where(*due).order_by(TaxonomyIngestionRecord.created_at).limit(1)
    if ingestion_id is not None:
        statement = statement.where(TaxonomyIngestionRecord.ingestion_id == ingestion_id)
    if mode is not None:
        statement = statement.where(TaxonomyIngestionRecord.mode == mode)
    candidate = session.scalar(statement)
    if candidate is None:
        return None
    owner = lease_owner or uuid4().hex
    next_attempt = candidate.attempts + 1
    predicates = [
        TaxonomyIngestionRecord.ingestion_id == candidate.ingestion_id,
        TaxonomyIngestionRecord.attempts == candidate.attempts,
        *due,
    ]
    result = session.execute(update(TaxonomyIngestionRecord).execution_options(synchronize_session=False).where(
        *predicates,
    ).values(
        status="running",
        attempts=next_attempt,
        lease_owner=owner,
        lease_expires_at=now + timedelta(seconds=lease_seconds),
        updated_at=now,
        finished_at=None,
        error=None,
        response=None,
        trace_path=_attempt_trace_path(candidate, next_attempt, owner),
    ))
    if getattr(result, "rowcount", 0) != 1:
        return None
    session.expire_all()
    return get(session, candidate.ingestion_id)


def renew_lease(session: Session, ingestion_id: str, lease_owner: str, attempts: int,
                *, lease_seconds: int) -> bool:
    """Renew only the same unexpired running owner and attempt."""
    now = utc_datetime()
    result = session.execute(update(TaxonomyIngestionRecord).execution_options(synchronize_session=False).where(
        TaxonomyIngestionRecord.ingestion_id == ingestion_id,
        TaxonomyIngestionRecord.lease_owner == lease_owner,
        TaxonomyIngestionRecord.attempts == attempts,
        TaxonomyIngestionRecord.status == "running",
        TaxonomyIngestionRecord.lease_expires_at > now,
    ).values(lease_expires_at=now + timedelta(seconds=lease_seconds), updated_at=now))
    return getattr(result, "rowcount", 0) == 1


def mark_finished(session: Session, ingestion_id: str, status: str, *, lease_owner: str, attempts: int,
                  response: dict | None = None, error: str | None = None,
                  next_retry_at: datetime | None = None) -> dict | None:
    """Finish only the current owner; stale workers cannot overwrite recovered work."""
    now = utc_datetime()
    result = session.execute(update(TaxonomyIngestionRecord).execution_options(synchronize_session=False).where(
        TaxonomyIngestionRecord.ingestion_id == ingestion_id,
        TaxonomyIngestionRecord.lease_owner == lease_owner,
        TaxonomyIngestionRecord.attempts == attempts,
        TaxonomyIngestionRecord.status == "running",
        TaxonomyIngestionRecord.lease_expires_at > now,
    ).values(
        status=status,
        response=response,
        error=error,
        next_retry_at=next_retry_at,
        lease_owner=None,
        lease_expires_at=None,
        updated_at=now,
        finished_at=now if status in TERMINAL_STATUSES else None,
    ))
    if getattr(result, "rowcount", 0) != 1:
        return None
    session.expire_all()
    return get(session, ingestion_id)


def recover_stale(session: Session, *, max_attempts: int = 2) -> list[dict]:
    """Recover absolute expired leases into retryable failure or honest dead letter."""
    now = utc_datetime()
    records = session.scalars(select(TaxonomyIngestionRecord).where(
        TaxonomyIngestionRecord.status == "running",
    )).all()
    recovered = []
    for record in records:
        expiry = as_utc_datetime(record.lease_expires_at) if record.lease_expires_at is not None else None
        if expiry is None or expiry > now:
            continue
        terminal = record.attempts >= max_attempts
        delay = min(3600, 60 * (2 ** max(0, record.attempts - 1)))
        before = _to_dict(record)
        result = session.execute(update(TaxonomyIngestionRecord).execution_options(synchronize_session=False).where(
            TaxonomyIngestionRecord.ingestion_id == record.ingestion_id,
            TaxonomyIngestionRecord.status == "running",
            TaxonomyIngestionRecord.attempts == record.attempts,
            TaxonomyIngestionRecord.lease_owner == record.lease_owner,
            TaxonomyIngestionRecord.lease_expires_at == record.lease_expires_at,
        ).values(
            status="dead_letter" if terminal else "failed",
            error="taxonomy_ingestion_lease_expired",
            next_retry_at=None if terminal else now + timedelta(seconds=delay),
            lease_owner=None,
            lease_expires_at=None,
            updated_at=now,
            finished_at=now if terminal else None,
        ))
        if getattr(result, "rowcount", 0) == 1:
            recovered.append(before)
    session.flush()
    return recovered
