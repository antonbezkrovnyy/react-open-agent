from sqlalchemy import select
from sqlalchemy.orm import Session

from parser_agent.domain.models import RegistrySnapshot
from parser_agent.domain.models.primitives import canonical_hash

from .db import utc_datetime
from .models import DraftRecord, MetadataRecord
from .releases import find_by_content_hash


def save_draft(session: Session, snapshot: RegistrySnapshot, base_release: int | None = None) -> dict:
    if snapshot.version != 0:
        raise ValueError("draft version must be zero")
    if base_release is None:
        metadata = session.get(MetadataRecord, "active_release")
        if metadata is None:
            raise RuntimeError("active_release metadata is missing")
        base_release = int(metadata.value)
    identifier = canonical_hash({
        "base_release": base_release,
        "snapshot": snapshot.model_dump(mode="json"),
    })
    record = session.get(DraftRecord, identifier)
    if record is None:
        now = utc_datetime()
        record = DraftRecord(
            draft_id=identifier,
            base_release=base_release,
            payload=snapshot.model_dump(mode="json"),
            status="draft",
            report={},
            created_at=now,
            updated_at=now,
        )
        session.add(record)
        session.flush()
    return {
        "ok": True,
        "draft_id": identifier,
        "status": record.status,
        "base_release": record.base_release,
    }


def get_draft(session: Session, draft_id: str) -> dict | None:
    record = session.get(DraftRecord, draft_id)
    if record is None:
        return None
    return {
        "draft_id": record.draft_id,
        "base_release": record.base_release,
        "status": record.status,
        "report": record.report,
        "snapshot": RegistrySnapshot.model_validate(record.payload),
    }


def update_draft(session: Session, draft_id: str, status: str, report: dict) -> None:
    record = session.get(DraftRecord, draft_id)
    if record is None:
        raise ValueError(f"draft_not_found:{draft_id}")
    record.status = status
    record.report = report
    record.updated_at = utc_datetime()


def delete_published(session: Session) -> dict:
    deleted = []
    skipped = []
    records = session.scalars(
        select(DraftRecord).where(DraftRecord.status == "published").order_by(DraftRecord.created_at)
    ).all()
    for record in records:
        snapshot = RegistrySnapshot.model_validate(record.payload)
        release = find_by_content_hash(session, snapshot.content_hash())
        if release is None:
            skipped.append({"draft_id": record.draft_id, "reason": "published_release_missing"})
            continue
        deleted.append({"draft_id": record.draft_id, "release": release.version})
        session.delete(record)
    session.flush()
    return {"ok": True, "deleted": deleted, "skipped": skipped}
