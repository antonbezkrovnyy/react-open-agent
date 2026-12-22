"""Exact Factory snapshot, draft and active-release persistence."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from parser_agent.domain.models.primitives import canonical_hash
from taxonomy_agent.domain.models.factory import FactoryRegistryDraft, FactorySnapshot
from taxonomy_agent.storage.db import insert_for, utcnow
from taxonomy_agent.storage.models import (
    TaxonomyFactoryDraftRecord,
    TaxonomyFactoryReleaseRecord,
    TaxonomyMetadataRecord,
)


def _validated_release(record: TaxonomyFactoryReleaseRecord) -> FactorySnapshot:
    snapshot = FactorySnapshot.model_validate(record.payload)
    if snapshot.version != record.version or snapshot.content_hash != record.content_hash:
        raise RuntimeError("factory_content_hash_mismatch")
    return snapshot


def load_active(session: Session) -> FactorySnapshot | None:
    """Return the persisted active snapshot, or None when genesis has not published one."""
    metadata = session.get(TaxonomyMetadataRecord, "factory_active_release")
    if metadata is None or int(metadata.value) == 0:
        return None
    version = int(metadata.value)
    record = session.get(TaxonomyFactoryReleaseRecord, version)
    if record is None:
        raise RuntimeError(f"factory_active_release_missing:{version}")
    return _validated_release(record)


def load_release(session: Session, version: int) -> FactorySnapshot | None:
    """Load one exact historical release; version zero is not a fabricated seed."""
    record = session.get(TaxonomyFactoryReleaseRecord, version)
    return _validated_release(record) if record is not None else None


def list_releases(session: Session) -> list[dict]:
    """Return exact release summaries newest-first without leaking ORM objects."""
    records = session.scalars(
        select(TaxonomyFactoryReleaseRecord).order_by(TaxonomyFactoryReleaseRecord.version.desc()),
    ).all()
    return [
        {
            "version": record.version,
            "content_hash": record.content_hash,
            "created_at": record.created_at,
        }
        for record in records
    ]


def insert_release(session: Session, snapshot: FactorySnapshot) -> None:
    """Persist an already validated release and its exact JSON snapshot."""
    session.add(TaxonomyFactoryReleaseRecord(
        version=snapshot.version,
        content_hash=snapshot.content_hash,
        payload=snapshot.model_dump(mode="json"),
        created_at=utcnow(),
    ))


def _draft_summary(record: TaxonomyFactoryDraftRecord) -> dict:
    return {
        "draft_id": record.draft_id,
        "base_release": record.base_release,
        "base_content_hash": record.base_content_hash,
        "status": record.status,
        "report": record.report,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def save_draft(session: Session, draft: FactoryRegistryDraft) -> dict:
    """Insert one content-identified exact draft or return its existing durable state."""
    identifier = canonical_hash(draft.model_dump(mode="json"))
    now = utcnow()
    session.execute(insert_for(session, TaxonomyFactoryDraftRecord).values(
        draft_id=identifier,
        base_release=draft.base_factory_release,
        base_content_hash=draft.base_factory_content_hash,
        payload=draft.model_dump(mode="json"),
        status="draft",
        report={},
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing(index_elements=[TaxonomyFactoryDraftRecord.draft_id]))
    session.flush()
    record = session.get(TaxonomyFactoryDraftRecord, identifier)
    if record is None:
        raise RuntimeError("factory_draft_not_found")
    return {"ok": True, **_draft_summary(record)}


def get_draft(session: Session, draft_id: str) -> dict | None:
    """Load one complete exact draft and its publication report."""
    record = session.get(TaxonomyFactoryDraftRecord, draft_id)
    if record is None:
        return None
    return {
        **_draft_summary(record),
        "draft": FactoryRegistryDraft.model_validate(record.payload),
    }


def list_drafts(session: Session) -> list[dict]:
    """List durable Factory draft state newest-first."""
    records = session.scalars(
        select(TaxonomyFactoryDraftRecord).order_by(TaxonomyFactoryDraftRecord.updated_at.desc()),
    ).all()
    return [_draft_summary(record) for record in records]
