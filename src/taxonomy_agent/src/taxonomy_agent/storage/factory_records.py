"""Per-record Factory archive and Core persistence-state persistence."""

from sqlalchemy.orm import Session

from taxonomy_agent.storage.db import insert_for, utcnow
from taxonomy_agent.storage.models import TaxonomyFactoryRecordStateRecord


def upsert_archived(
    session: Session,
    *,
    tenant_id: str,
    record_id: str,
    schema_version: int,
    content_hash: str,
) -> TaxonomyFactoryRecordStateRecord:
    """Insert the archived state once, then return the row locked for identity checks."""
    now = utcnow()
    session.execute(insert_for(session, TaxonomyFactoryRecordStateRecord).values(
        tenant_id=tenant_id,
        record_id=record_id,
        schema_version=schema_version,
        content_hash=content_hash,
        state="archived",
        failure=None,
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing(index_elements=[
        TaxonomyFactoryRecordStateRecord.tenant_id,
        TaxonomyFactoryRecordStateRecord.record_id,
    ]))
    session.flush()
    record = session.get(
        TaxonomyFactoryRecordStateRecord,
        (tenant_id, record_id),
        with_for_update=True,
    )
    if record is None:
        raise RuntimeError("factory_archive_catalog_failed")
    return record


def mark_state(
    session: Session,
    *,
    tenant_id: str,
    record_id: str,
    content_hash: str,
    state: str,
    failure: str | None,
) -> None:
    """Mark retryable failure or exact Core readiness without changing archive identity."""
    record = session.get(
        TaxonomyFactoryRecordStateRecord,
        (tenant_id, record_id),
        with_for_update=True,
    )
    if record is None:
        raise RuntimeError("factory_archive_catalog_failed")
    if record.content_hash != content_hash:
        raise ValueError("factory_archive_identity_conflict")
    record.state = state
    record.failure = failure
    record.updated_at = utcnow()
    session.flush()


def get_state(session: Session, *, tenant_id: str, record_id: str) -> dict | None:
    """Return a sanitized logical state DTO without leaking an ORM object."""
    record = session.get(TaxonomyFactoryRecordStateRecord, (tenant_id, record_id))
    if record is None:
        return None
    return {
        "tenant_id": record.tenant_id,
        "record_id": record.record_id,
        "schema_version": record.schema_version,
        "content_hash": record.content_hash,
        "state": record.state,
        "failure": record.failure,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }
