"""Lazy Parquet materialization catalog persistence and identity checks."""

from datetime import datetime
from typing import Literal, cast

from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.factory_projection import FactoryProjectionFile
from taxonomy_agent.storage.db import insert_for, utcnow
from taxonomy_agent.storage.models import TaxonomyFactoryMaterializationRecord


def upsert_generation(
    session: Session,
    values: dict,
    *,
    for_update: bool = True,
) -> TaxonomyFactoryMaterializationRecord:
    """Insert a deterministic generation once and return its row for writer reconciliation."""
    now = utcnow()
    payload = {**values, "created_at": now, "updated_at": now}
    session.execute(insert_for(session, TaxonomyFactoryMaterializationRecord).values(
        **payload,
    ).on_conflict_do_nothing(index_elements=[TaxonomyFactoryMaterializationRecord.generation_id]))
    session.flush()
    record = session.get(
        TaxonomyFactoryMaterializationRecord,
        values["generation_id"],
        with_for_update=for_update,
    )
    if record is None:
        raise RuntimeError("factory_projection_catalog_failed")
    identity_keys = (
        "file_id",
        "tenant_id",
        "module_name",
        "kind",
        "factory_release",
        "factory_content_hash",
        "module_content_hash",
        "schema_content_hash",
        "range_start",
        "range_end",
        "source_set_hash",
    )
    if any(getattr(record, key) != values[key] for key in identity_keys):
        raise ValueError("factory_projection_identity_conflict")
    return record


def get_generation(
    session: Session,
    generation_id: str,
    *,
    for_update: bool = False,
) -> TaxonomyFactoryMaterializationRecord | None:
    """Read one exact generation, optionally locking its writer state."""
    return session.get(TaxonomyFactoryMaterializationRecord, generation_id, with_for_update=for_update)


def mark_failed(
    session: Session,
    generation: TaxonomyFactoryMaterializationRecord,
    failure: str,
) -> None:
    """Exclude a generation from coverage with a sanitized failure."""
    generation.state = "failed"
    generation.failure = failure
    generation.updated_at = utcnow()
    session.flush()


def mark_ready(
    session: Session,
    generation: TaxonomyFactoryMaterializationRecord,
    *,
    physical_sha256: str,
    bytes: int,
    row_count: int,
    min_received: str | None,
    max_received: str | None,
    iceberg_table: str | None = None,
    snapshot_id: int | None = None,
) -> None:
    """Publish physical readiness only after independent projection validation."""
    generation.physical_sha256 = physical_sha256
    generation.iceberg_table = iceberg_table
    generation.snapshot_id = snapshot_id
    generation.bytes = bytes
    generation.row_count = row_count
    generation.min_received = min_received
    generation.max_received = max_received
    generation.state = "ready"
    generation.failure = None
    generation.updated_at = utcnow()
    session.flush()


def public_file(record: TaxonomyFactoryMaterializationRecord) -> FactoryProjectionFile:
    """Return a logical ready-file DTO without its physical path."""
    if (
        record.state != "ready"
        or record.physical_sha256 is None
        or record.bytes is None
        or record.row_count is None
        or record.range_start is None
        or record.range_end is None
    ):
        raise ValueError("materialization_stale")
    if record.kind == "iceberg" and (not record.iceberg_table or record.snapshot_id is None):
        raise ValueError("materialization_stale")
    return FactoryProjectionFile(
        generation_id=record.generation_id,
        kind=cast(Literal["parquet", "iceberg"], record.kind),
        file_id=record.file_id,
        tenant_id=record.tenant_id,
        module_name=record.module_name,
        factory_release=record.factory_release,
        factory_content_hash=record.factory_content_hash,
        module_content_hash=record.module_content_hash,
        schema_content_hash=record.schema_content_hash,
        source_set_hash=record.source_set_hash,
        physical_sha256=record.physical_sha256,
        iceberg_table=record.iceberg_table or "",
        snapshot_id=record.snapshot_id,
        bytes=record.bytes,
        row_count=record.row_count,
        received_start=datetime.fromisoformat(record.range_start),
        received_before=datetime.fromisoformat(record.range_end),
    )
