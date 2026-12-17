"""Read persistence for immutable taxonomy releases and active metadata."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.storage.models import TaxonomyMetadataRecord, TaxonomyReleaseRecord


def load_active(session: Session, seed: TaxonomySnapshot) -> TaxonomySnapshot:
    """Resolve the active row, using the injected full bundled seed for version zero."""
    metadata = session.get(TaxonomyMetadataRecord, "active_release")
    if metadata is None:
        raise RuntimeError("taxonomy_active_release_metadata_missing")
    version = int(metadata.value)
    if version == 0:
        return seed.model_copy(update={"version": 0}).identified()
    record = session.get(TaxonomyReleaseRecord, version)
    if record is None:
        raise RuntimeError(f"taxonomy_active_release_missing:{version}")
    return TaxonomySnapshot.model_validate(record.payload)


def load_release(session: Session, version: int, seed: TaxonomySnapshot) -> TaxonomySnapshot | None:
    """Load one historical release or the version-zero bundled seed."""
    if version == 0:
        return seed.model_copy(update={"version": 0}).identified()
    record = session.get(TaxonomyReleaseRecord, version)
    return TaxonomySnapshot.model_validate(record.payload) if record is not None else None


def list_releases(session: Session) -> list[TaxonomyReleaseRecord]:
    """Return release rows newest-first for immediate in-session serialization."""
    return list(session.scalars(select(TaxonomyReleaseRecord).order_by(TaxonomyReleaseRecord.version.desc())).all())
