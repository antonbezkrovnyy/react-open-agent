"""Content-identified taxonomy draft persistence."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from parser_agent.domain.models.primitives import canonical_hash
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.storage.db import insert_for, utcnow
from taxonomy_agent.storage.models import TaxonomyDraftRecord, TaxonomyMetadataRecord


def _as_dict(record: TaxonomyDraftRecord, *, include_snapshot: bool = True) -> dict:
    result = {
        "draft_id": record.draft_id,
        "base_release": record.base_release,
        "normalization_release": record.normalization_release,
        "status": record.status,
        "report": record.report,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }
    if include_snapshot:
        result["snapshot"] = TaxonomySnapshot.model_validate(record.payload)
    return result


def save_draft(
    session: Session,
    snapshot: TaxonomySnapshot,
    *,
    normalization_release: int,
    base_release: int | None = None,
) -> dict:
    """Insert an immutable identity or return the already saved identical draft."""
    if base_release is None:
        metadata = session.get(TaxonomyMetadataRecord, "active_release")
        if metadata is None:
            raise RuntimeError("taxonomy_active_release_metadata_missing")
        base_release = int(metadata.value)
    identifier = canonical_hash({
        "base_release": base_release,
        "normalization_release": normalization_release,
        "snapshot": snapshot.model_dump(mode="json"),
    })
    now = utcnow()
    session.execute(insert_for(session, TaxonomyDraftRecord).values(
        draft_id=identifier,
        base_release=base_release,
        normalization_release=normalization_release,
        payload=snapshot.model_dump(mode="json"),
        status="draft",
        report={},
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing(index_elements=[TaxonomyDraftRecord.draft_id]))
    session.flush()
    record = session.get(TaxonomyDraftRecord, identifier)
    if record is None:
        raise RuntimeError("taxonomy_draft_not_found")
    return {"ok": True, **_as_dict(record, include_snapshot=False)}


def get_draft(session: Session, draft_id: str) -> dict | None:
    """Load a complete draft without leaking its ORM object."""
    record = session.get(TaxonomyDraftRecord, draft_id)
    return _as_dict(record) if record is not None else None


def list_drafts(session: Session) -> list[dict]:
    """List summaries newest-first while retaining full payloads in storage."""
    records = session.scalars(select(TaxonomyDraftRecord).order_by(TaxonomyDraftRecord.updated_at.desc())).all()
    return [_as_dict(record, include_snapshot=False) for record in records]


def reject_draft(session: Session, draft_id: str, status: str, report: dict) -> dict:
    """Persist a deterministic stale/rejected outcome without creating a release."""
    record = session.get(TaxonomyDraftRecord, draft_id, with_for_update=True)
    if record is None:
        return {"ok": False, "error": "taxonomy_draft_not_found", "draft_id": draft_id}
    record.status = status
    record.report = report
    record.updated_at = utcnow()
    session.flush()
    return {"ok": False, "draft_id": draft_id, **report}
