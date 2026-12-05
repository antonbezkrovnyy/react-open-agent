from sqlalchemy import select
from sqlalchemy.orm import Session

from parser_registry.domain.models import RegistrySnapshot

from .models import MetadataRecord, ReleaseRecord


def active_version(session: Session) -> int:
    active = session.get(MetadataRecord, "active_release")
    return int(active.value) if active else 0


def load_active(session: Session) -> RegistrySnapshot:
    version = active_version(session)
    if version == 0:
        return RegistrySnapshot()
    record = session.get(ReleaseRecord, version)
    if record is None:
        raise RuntimeError(f"active_release_missing:{version}")
    return RegistrySnapshot.model_validate(record.payload)


def load_release(session: Session, version: int) -> RegistrySnapshot | None:
    record = session.get(ReleaseRecord, version)
    return RegistrySnapshot.model_validate(record.payload) if record else None


def release_history(session: Session) -> list[ReleaseRecord]:
    return list(session.scalars(select(ReleaseRecord).order_by(ReleaseRecord.version)).all())


def find_by_content_hash(session: Session, content_hash: str) -> ReleaseRecord | None:
    return session.scalar(select(ReleaseRecord).where(ReleaseRecord.content_hash == content_hash))
