"""Репозиторий релизов нормализации: active release (метаданные) и история версий."""
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.storage.db import Session, engine, ensure_schema
from normalization_agent.storage.legacy import convert_snapshot_payload
from normalization_agent.storage.models import NormalizationMetadataRecord, NormalizationReleaseRecord


def load_active() -> NormalizationSnapshot:
    ensure_schema()
    with Session(engine()) as session:
        active = session.get(NormalizationMetadataRecord, "active_release")
        if active is None:
            has_releases = session.query(NormalizationReleaseRecord).first() is not None
            if has_releases:
                raise RuntimeError("normalization_active_release_metadata_missing")
            return NormalizationSnapshot()
        version = int(active.value)
        if version == 0:
            return NormalizationSnapshot()
        record = session.get(NormalizationReleaseRecord, version)
        if record is None:
            raise RuntimeError(f"normalization_active_release_missing:{version}")
        return NormalizationSnapshot.model_validate(convert_snapshot_payload(record.payload))


def load_release(version: int) -> NormalizationSnapshot | None:
    with Session(engine()) as session:
        record = session.get(NormalizationReleaseRecord, version)
        return NormalizationSnapshot.model_validate(convert_snapshot_payload(record.payload)) if record else None


def counts() -> dict:
    snapshot = load_active()
    return {
        "normalization_release": snapshot.version,
        "normalization_fields": len(snapshot.normalization_fields),
        "normalization_profiles": len(snapshot.normalization_profiles),
    }
