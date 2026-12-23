"""Source-set planning and single-writer lazy Parquet materialization."""

from dataclasses import dataclass
from datetime import datetime, timezone
import threading
from typing import Protocol

import pyarrow as pa
from sqlalchemy.orm import Session

from parser_agent.domain.models.primitives import canonical_hash
from taxonomy_agent.domain.models.factory import FactoryModuleDefinition
from taxonomy_agent.domain.models.factory_projection import FactoryProjectionFile
from taxonomy_agent.engine.factory import apply_factory, factory_result_matches
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_archive import FactoryArchiveError, FactoryArchiveStore
from taxonomy_agent.services.factory_projection_schema import ProjectionSchema, module_schema, projection_row, rows_to_table
from taxonomy_agent.services.factory_projection_store import PhysicalProjection, ProjectionIdentity
from taxonomy_agent.storage import factory_materializations
from taxonomy_agent.storage.db import engine, session_scope


MATERIALIZATION_LOCK = threading.RLock()


@dataclass(frozen=True)
class ProjectionPlan:
    tenant_id: str
    module: FactoryModuleDefinition
    factory_release: int
    factory_content_hash: str
    schema: ProjectionSchema
    received_start: datetime
    received_before: datetime
    source_set_hash: str
    table: pa.Table
    source_row_count: int

    @property
    def generation_id(self) -> str:
        return self.source_set_hash

    @property
    def identity(self) -> ProjectionIdentity:
        return ProjectionIdentity(
            tenant_id=self.tenant_id,
            factory_release=self.factory_release,
            module_content_hash=self.module.content_hash,
            source_set_hash=self.source_set_hash,
        )


class ProjectionStore(Protocol):
    """Physical generation backend consumed by the shared materialization state machine."""

    kind: str

    def write(
        self,
        identity: ProjectionIdentity,
        schema: ProjectionSchema,
        table: pa.Table,
        *,
        replace_invalid: bool = False,
    ) -> PhysicalProjection: ...

    def read_validated(
        self,
        identity: ProjectionIdentity,
        schema: ProjectionSchema,
        *,
        physical_sha256: str,
        row_count: int,
        iceberg_table: str | None = None,
        snapshot_id: int | None = None,
    ) -> PhysicalProjection: ...


class FactoryMaterializationService:
    """Build exact current module coverage without touching ingestion archive or Core."""

    def __init__(self, factory: RuntimeNativeTaxonomy, archive: FactoryArchiveStore, projections: ProjectionStore):
        self._factory = factory
        self._archive = archive
        self._projections = projections

    def plan(
        self,
        *,
        tenant_id: str,
        module_name: str,
        factory_release: int,
        received_start: datetime,
        received_before: datetime,
    ) -> ProjectionPlan:
        """Derive ordered eligible source IDs/hashes from exact archived successful Factory results."""
        snapshot = self._factory.load_release(factory_release)
        if snapshot is None:
            raise ValueError(f"factory_release_not_found:{factory_release}")
        module = next((item for item in snapshot.modules if item.name == module_name), None)
        if module is None:
            raise ValueError(f"factory_module_not_found:{module_name}")
        schema = module_schema(module)
        start = received_start.astimezone(timezone.utc)
        before = received_before.astimezone(timezone.utc)
        sources = []
        rows = []
        for content_hash in self._archive.content_hashes():
            try:
                envelope, _ = self._archive.read(content_hash)
            except FactoryArchiveError as error:
                raise ValueError(str(error)) from error
            releases = envelope.expected.releases
            if releases.factory_release != factory_release or releases.factory_content_hash != snapshot.content_hash:
                continue
            replay = apply_factory(snapshot, envelope.input)
            if not replay.ok or not factory_result_matches(replay.result, envelope.expected):
                raise ValueError("factory_expected_result_mismatch")
            core = envelope.expected.core
            if (
                str(core.tenant_id) != tenant_id
                or not (start <= core.received_timestamp.astimezone(timezone.utc) < before)
            ):
                continue
            row = projection_row(envelope, module, schema)
            if row is None:
                continue
            rows.append(row)
            sources.append({
                "record_id": str(core.record_id),
                "content_hash": envelope.content_hash,
            })
        sources.sort(key=lambda item: (item["record_id"], item["content_hash"]))
        source_set_hash = canonical_hash({
            "kind": "parquet",
            "tenant_id": tenant_id,
            "module_content_hash": module.content_hash,
            "factory_release": factory_release,
            "factory_content_hash": snapshot.content_hash,
            "schema_content_hash": schema.content_hash,
            "range_start": start.isoformat(),
            "range_end": before.isoformat(),
            "sources": sources,
        })
        return ProjectionPlan(
            tenant_id=tenant_id,
            module=module,
            factory_release=factory_release,
            factory_content_hash=snapshot.content_hash,
            schema=schema,
            received_start=start,
            received_before=before,
            source_set_hash=source_set_hash,
            table=rows_to_table(schema, rows),
            source_row_count=len(rows),
        )

    def _values(self, plan: ProjectionPlan, *, state: str, failure: str | None = None) -> dict:
        return {
            "generation_id": plan.generation_id,
            "file_id": plan.source_set_hash,
            "tenant_id": plan.tenant_id,
            "module_name": plan.module.name,
            "kind": self._projections.kind,
            "factory_release": plan.factory_release,
            "factory_content_hash": plan.factory_content_hash,
            "module_content_hash": plan.module.content_hash,
            "schema_content_hash": plan.schema.content_hash,
            "range_start": plan.received_start.isoformat(),
            "range_end": plan.received_before.isoformat(),
            "source_set_hash": plan.source_set_hash,
            "physical_sha256": None,
            "iceberg_table": None,
            "snapshot_id": None,
            "bytes": None,
            "row_count": None,
            "min_received": None,
            "max_received": None,
            "state": state,
            "failure": failure,
        }

    def _ready_if_valid(self, session: Session, plan: ProjectionPlan) -> FactoryProjectionFile | None:
        record = factory_materializations.get_generation(session, plan.generation_id)
        if record is None or record.state != "ready":
            return None
        self._projections.read_validated(
            plan.identity,
            plan.schema,
            physical_sha256=record.physical_sha256 or "",
            row_count=record.row_count or 0,
            iceberg_table=record.iceberg_table,
            snapshot_id=record.snapshot_id,
        )
        return factory_materializations.public_file(record)

    def current_ready(self, plan: ProjectionPlan) -> FactoryProjectionFile | None:
        """Read exact ready current coverage without any catalog or file writes."""
        with Session(engine()) as session:
            return self._ready_if_valid(session, plan)

    def current_state(self, plan: ProjectionPlan) -> str | None:
        """Read only the generation state to distinguish missing coverage from failed/stale coverage."""
        with Session(engine()) as session:
            record = factory_materializations.get_generation(session, plan.generation_id)
            return None if record is None else record.state

    def materialize(self, plan: ProjectionPlan) -> FactoryProjectionFile:
        """Build or reuse one exact generation under a row lock and validate before ready publication."""
        with MATERIALIZATION_LOCK:
            try:
                with session_scope() as session:
                    record = factory_materializations.upsert_generation(
                        session,
                        self._values(plan, state="writing"),
                    )
                    if record.state == "ready":
                        try:
                            ready = self._ready_if_valid(session, plan)
                            if ready is not None:
                                return ready
                        except (ValueError, OSError):
                            pass
                    record.state = "writing"
                    record.failure = None
                    physical = self._projections.write(
                        plan.identity,
                        plan.schema,
                        plan.table,
                        replace_invalid=True,
                    )
                    factory_materializations.mark_ready(
                        session,
                        record,
                        physical_sha256=physical.physical_sha256,
                        bytes=physical.bytes,
                        row_count=physical.row_count,
                        min_received=physical.min_received,
                        max_received=physical.max_received,
                        iceberg_table=physical.iceberg_table,
                        snapshot_id=physical.snapshot_id,
                    )
                    return factory_materializations.public_file(record)
            except Exception as error:
                failure = f"materialization_failed:{type(error).__name__}"
                with session_scope() as session:
                    record = factory_materializations.upsert_generation(
                        session,
                        self._values(plan, state="failed", failure=failure),
                    )
                    factory_materializations.mark_failed(session, record, failure)
                raise ValueError(failure) from error
