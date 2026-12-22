"""Physical-database preflight for the single active taxonomy registry mode."""

from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from taxonomy_agent.storage.models import (
    TaxonomyFactoryReleaseRecord,
    TaxonomyMetadataRecord,
    TaxonomyReleaseRecord,
)


RegistryMode = Literal["mp", "factory"]


def require_registry_mode(session: Session, mode: RegistryMode) -> None:
    """Reject non-empty opposite-scope content before any registry case/draft/release mutation."""
    if mode == "factory":
        active = session.get(TaxonomyMetadataRecord, "active_release")
        persisted = session.scalar(select(TaxonomyReleaseRecord.version).limit(1))
        if persisted is not None or (active is not None and int(active.value) > 0):
            raise ValueError("config_mode_mismatch:expected=factory:actual=mp")
        return
    active = session.get(TaxonomyMetadataRecord, "factory_active_release")
    persisted = session.scalar(select(TaxonomyFactoryReleaseRecord.version).limit(1))
    if persisted is not None or (active is not None and int(active.value) > 0):
        raise ValueError("config_mode_mismatch:expected=mp:actual=factory")
