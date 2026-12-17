"""Persistent normalization outbox with atomic admission and owner-token CAS leases."""
from datetime import datetime, timedelta
import json
from uuid import uuid4

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from normalization_agent.domain.models.registry import NormalizationContext
from normalization_agent.storage.db import as_utc_datetime, insert_for, utc_datetime
from normalization_agent.storage.models import NormalizationIngestionRecord
from parser_agent.domain.models.primitives import canonical_hash

ADMISSION_LOCK = "normalization_ingestion_admission"


def identity(parser_id: str, parser_release: int, raw: str, context: dict | None = None) -> str:
    validated = NormalizationContext.model_validate(context or {})
    return canonical_hash({
        "parser_id": parser_id,
        "parser_release": parser_release,
        "raw": raw,
        "normalization_context": validated.model_dump(mode="json"),
    })


def _iso(value: datetime | None) -> str | None:
    return as_utc_datetime(value).isoformat() if value is not None else None


def _to_dict(record: NormalizationIngestionRecord) -> dict:
    return {
        "ingestion_id": record.ingestion_id,
        "parser_id": record.parser_id,
        "parser_release": record.parser_release,
        "raw": record.raw,
        "context": record.context,
        "expected": record.expected,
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
        # Transaction-scoped: released by the caller's commit/rollback.
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:name))"), {"name": ADMISSION_LOCK})
    # SQLite uses the atomic INSERT..SELECT admission statement below; its
    # writer serialization provides the cap check without BEGIN IMMEDIATE.


def enqueue(
    session: Session,
    parser_id: str,
    parser_release: int,
    raw: str,
    *,
    context: dict | None = None,
    expected: dict | None = None,
    task: str = "",
    trace_path: str = "",
    max_pending: int = 10000,
) -> dict:
    if not raw.strip():
        raise ValueError("normalization_ingestion_empty_raw")
    validated = NormalizationContext.model_validate(context or {})
    identifier = identity(parser_id, parser_release, raw, validated.model_dump(mode="json"))
    _serialize_admission(session)
    # Existing work is always deduplicated, including at the admission cap.
    existing = session.get(NormalizationIngestionRecord, identifier)
    if existing is not None:
        return {**_to_dict(existing), "deduplicated": True}
    pending = session.scalar(select(func.count()).select_from(NormalizationIngestionRecord).where(
        NormalizationIngestionRecord.status.in_(["pending", "running", "failed"]),
    ))
    if pending is not None and pending >= max_pending:
        raise RuntimeError("normalization_ingestion_backpressure")
    now = utc_datetime()
    values = {
        "ingestion_id": identifier,
        "parser_id": parser_id,
        "parser_release": parser_release,
        "raw": raw,
        "context": validated.model_dump(mode="json"),
        "expected": expected or {},
        "task": task,
        "status": "pending",
        "attempts": 0,
        "trace_path": trace_path,
        "created_at": now,
        "updated_at": now,
    }
    if session.get_bind().dialect.name == "sqlite":
        inserted = session.execute(text(
            "INSERT INTO normalization_ingestion_outbox "
            "(ingestion_id, parser_id, parser_release, raw, context, expected, task, status, attempts, "
            "trace_path, created_at, updated_at) "
            "SELECT :ingestion_id, :parser_id, :parser_release, :raw, :context, :expected, :task, "
            "'pending', 0, :trace_path, :created_at, :updated_at "
            "WHERE (SELECT COUNT(*) FROM normalization_ingestion_outbox "
            "WHERE status IN ('pending', 'running', 'failed')) < :max_pending "
            "ON CONFLICT (ingestion_id) DO NOTHING RETURNING ingestion_id"
        ), {
            **values,
            "context": json.dumps(values["context"], ensure_ascii=False, sort_keys=True),
            "expected": json.dumps(values["expected"], ensure_ascii=False, sort_keys=True),
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "max_pending": max_pending,
        }).scalar_one_or_none()
        if inserted is None:
            existing = session.get(NormalizationIngestionRecord, identifier)
            if existing is not None:
                return {**_to_dict(existing), "deduplicated": True}
            raise RuntimeError("normalization_ingestion_backpressure")
    else:
        inserted = session.execute(insert_for(session, NormalizationIngestionRecord).values(
            **values,
        ).on_conflict_do_nothing(
            index_elements=[NormalizationIngestionRecord.ingestion_id],
        ).returning(NormalizationIngestionRecord.ingestion_id)).scalar_one_or_none()
    record = session.get(NormalizationIngestionRecord, identifier)
    if record is None:
        raise RuntimeError("normalization_ingestion_not_found")
    return {**_to_dict(record), "deduplicated": inserted is None}


def get(session: Session, ingestion_id: str, *, for_update: bool = False) -> dict | None:
    record = session.get(NormalizationIngestionRecord, ingestion_id, with_for_update=for_update)
    return None if record is None else _to_dict(record)


def list_records(session: Session, status: str | None = None, limit: int = 100) -> list[dict]:
    statement = select(NormalizationIngestionRecord).order_by(
        NormalizationIngestionRecord.created_at.desc(),
    ).limit(limit)
    if status is not None:
        statement = statement.where(NormalizationIngestionRecord.status == status)
    return [_to_dict(record) for record in session.scalars(statement).all()]


def _attempt_trace_path(record: NormalizationIngestionRecord, attempt: int, owner: str) -> str:
    # Every retry starts from the stable record root, never from the previous
    # attempt's filename (which would otherwise become a bogus directory).
    base = record.trace_path.split("/attempt-", 1)[0].removesuffix(".trace.jsonl")
    return f"{base}/attempt-{attempt:04d}-{owner}.trace.jsonl"


def claim_next(
    session: Session,
    *,
    ingestion_id: str | None = None,
    lease_seconds: int = 3600,
    lease_owner: str | None = None,
) -> dict | None:
    """Atomically claim one due row; a conditional UPDATE is the ownership fence."""
    now = utc_datetime()
    due = (
        NormalizationIngestionRecord.status.in_(["pending", "failed"]),
        (NormalizationIngestionRecord.next_retry_at.is_(None) | (NormalizationIngestionRecord.next_retry_at <= now)),
    )
    statement = select(NormalizationIngestionRecord).where(*due).order_by(
        NormalizationIngestionRecord.created_at,
    ).limit(1)
    if ingestion_id is not None:
        statement = statement.where(NormalizationIngestionRecord.ingestion_id == ingestion_id)
    candidate = session.scalar(statement)
    if candidate is None:
        return None
    attempts = candidate.attempts
    owner = lease_owner or uuid4().hex
    next_attempt = attempts + 1
    predicates = [
        NormalizationIngestionRecord.ingestion_id == candidate.ingestion_id,
        NormalizationIngestionRecord.attempts == attempts,
        *due,
    ]
    if ingestion_id is not None:
        predicates.append(NormalizationIngestionRecord.ingestion_id == ingestion_id)
    result = session.execute(update(NormalizationIngestionRecord).execution_options(synchronize_session=False).where(*predicates).values(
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


def claim_due(
    session: Session,
    limit: int,
    *,
    lease_seconds: int = 3600,
    ingestion_id: str | None = None,
) -> list[dict]:
    """Compatibility batch API; production calls claim_next just in time instead."""
    claimed = []
    for _ in range(limit):
        record = claim_next(session, ingestion_id=ingestion_id, lease_seconds=lease_seconds)
        if record is None:
            break
        claimed.append(record)
        if ingestion_id is not None:
            break
    return claimed


def renew_lease(
    session: Session,
    ingestion_id: str,
    lease_owner: str,
    attempts: int,
    *,
    lease_seconds: int,
) -> bool:
    now = utc_datetime()
    result = session.execute(update(NormalizationIngestionRecord).execution_options(synchronize_session=False).where(
        NormalizationIngestionRecord.ingestion_id == ingestion_id,
        NormalizationIngestionRecord.lease_owner == lease_owner,
        NormalizationIngestionRecord.attempts == attempts,
        NormalizationIngestionRecord.status == "running",
        NormalizationIngestionRecord.lease_expires_at > now,
    ).values(
        lease_expires_at=now + timedelta(seconds=lease_seconds),
        updated_at=now,
    ))
    return getattr(result, "rowcount", 0) == 1


def mark_finished(
    session: Session,
    ingestion_id: str,
    status: str,
    *,
    lease_owner: str,
    attempts: int,
    response: dict | None = None,
    error: str | None = None,
    next_retry_at=None,
) -> dict | None:
    now = utc_datetime()
    result = session.execute(update(NormalizationIngestionRecord).execution_options(synchronize_session=False).where(
        NormalizationIngestionRecord.ingestion_id == ingestion_id,
        NormalizationIngestionRecord.lease_owner == lease_owner,
        NormalizationIngestionRecord.attempts == attempts,
        NormalizationIngestionRecord.status == "running",
        NormalizationIngestionRecord.lease_expires_at > now,
    ).values(
        status=status,
        response=response,
        error=error,
        next_retry_at=next_retry_at,
        lease_owner=None,
        lease_expires_at=None,
        updated_at=now,
        finished_at=now if status in {"covered", "researched", "dead_letter"} else None,
    ))
    if getattr(result, "rowcount", 0) != 1:
        return None
    session.expire_all()
    return get(session, ingestion_id)


def recover_stale(session: Session, stale_after_seconds: int = 3600, *, max_attempts: int = 2) -> list[dict]:
    """Recover absolute expired leases; updated_at is only a legacy no-lease fallback."""
    now = utc_datetime()
    records = session.scalars(select(NormalizationIngestionRecord).where(
        NormalizationIngestionRecord.status == "running",
    )).all()
    recovered = []
    for record in records:
        expiry = as_utc_datetime(record.lease_expires_at) if record.lease_expires_at is not None else None
        if expiry is None:
            expiry = as_utc_datetime(record.updated_at) + timedelta(seconds=stale_after_seconds)
        if expiry > now:
            continue
        before = _to_dict(record)
        terminal = record.attempts >= max_attempts
        delay = min(3600, 60 * (2 ** max(0, record.attempts - 1)))
        owner_predicate = (
            NormalizationIngestionRecord.lease_owner == record.lease_owner
            if record.lease_owner is not None else NormalizationIngestionRecord.lease_owner.is_(None)
        )
        expiry_predicate = (
            NormalizationIngestionRecord.lease_expires_at <= now
            if record.lease_expires_at is not None else NormalizationIngestionRecord.lease_expires_at.is_(None)
        )
        result = session.execute(update(NormalizationIngestionRecord).execution_options(synchronize_session=False).where(
            NormalizationIngestionRecord.ingestion_id == record.ingestion_id,
            NormalizationIngestionRecord.status == "running",
            NormalizationIngestionRecord.attempts == record.attempts,
            owner_predicate,
            expiry_predicate,
        ).values(
            status="dead_letter" if terminal else "failed",
            error="normalization_ingestion_lease_expired",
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
