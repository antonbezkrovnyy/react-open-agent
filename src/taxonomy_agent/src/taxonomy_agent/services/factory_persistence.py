"""Explicit Factory archive/catalog/ClickHouse persistence and exact retry reconciliation."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from normalization_agent.domain.models.registry import NormalizationResult

from taxonomy_agent.config import ApiSettings
from taxonomy_agent.domain.models.factory import (
    FACTORY_ARCHIVE_SCHEMA_VERSION,
    FactoryArchiveEnvelope,
    FactoryCore,
    FactoryPersistenceResult,
    FactoryResult,
)
from taxonomy_agent.engine.factory import factory_result_matches
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_archive import FactoryArchiveError, FactoryArchiveStore
from taxonomy_agent.services.factory_core import ClickHouseFactoryCore
from taxonomy_agent.storage import factory_records
from taxonomy_agent.storage.db import session_scope


class FactoryPersistenceService:
    """Persist successful Factory events without pretending archive and Core are atomic."""

    def __init__(self, factory: RuntimeNativeTaxonomy, archive: FactoryArchiveStore, core: ClickHouseFactoryCore):
        self._factory = factory
        self._archive = archive
        self._core = core

    @classmethod
    def from_settings(cls, factory: RuntimeNativeTaxonomy, settings: ApiSettings) -> "FactoryPersistenceService":
        return cls(
            factory,
            FactoryArchiveStore(settings.factory_archive_dir),
            ClickHouseFactoryCore(
                host=settings.clickhouse_host,
                port=settings.clickhouse_http_port,
                username=settings.clickhouse_user,
                password=settings.clickhouse_password,
                database=settings.clickhouse_database,
            ),
        )

    @staticmethod
    def _failure(
        envelope: FactoryArchiveEnvelope,
        state: Literal["failed", "archived", "core_failed", "core_ready"],
        errors: list[str],
        *,
        deduplicated: bool = False,
    ) -> FactoryPersistenceResult:
        return FactoryPersistenceResult(
            ok=False,
            state=state,
            tenant_id=envelope.expected.core.tenant_id,
            record_id=envelope.expected.core.record_id,
            content_hash=envelope.content_hash,
            deduplicated=deduplicated,
            errors=errors,
        )

    def _mark(self, envelope: FactoryArchiveEnvelope, state: str, failure: str | None) -> None:
        core = envelope.expected.core
        with session_scope() as session:
            factory_records.mark_state(
                session,
                tenant_id=str(core.tenant_id),
                record_id=str(core.record_id),
                content_hash=envelope.content_hash,
                state=state,
                failure=failure,
            )

    def _core_failure(
        self,
        envelope: FactoryArchiveEnvelope,
        code: str,
        *,
        deduplicated: bool = False,
    ) -> FactoryPersistenceResult:
        try:
            self._mark(envelope, "core_failed", code)
        except Exception:
            return self._failure(
                envelope,
                "core_failed",
                ["factory_archive_catalog_failed"],
                deduplicated=deduplicated,
            )
        return self._failure(envelope, "core_failed", [code], deduplicated=deduplicated)

    def _ready(self, envelope: FactoryArchiveEnvelope, *, deduplicated: bool) -> FactoryPersistenceResult:
        try:
            self._mark(envelope, "core_ready", None)
        except Exception:
            return self._failure(
                envelope,
                "core_failed",
                ["factory_archive_catalog_failed"],
                deduplicated=deduplicated,
            )
        core = envelope.expected.core
        return FactoryPersistenceResult(
            ok=True,
            state="core_ready",
            tenant_id=core.tenant_id,
            record_id=core.record_id,
            content_hash=envelope.content_hash,
            deduplicated=deduplicated,
            errors=[],
        )

    def persist_envelope(self, envelope: FactoryArchiveEnvelope) -> FactoryPersistenceResult:
        """Archive/read back, catalog, then insert/reconcile exact Core without duplicate retries."""
        envelope = envelope.identified()
        core = envelope.expected.core
        if not envelope.normalization.ok or envelope.normalization.errors:
            return self._failure(
                envelope,
                "failed",
                ["factory_mapping_not_persistable", *envelope.normalization.errors],
            )
        try:
            self._archive.put(envelope)
        except FactoryArchiveError as error:
            return self._failure(envelope, "failed", [str(error)])
        except (OSError, ValueError):
            return self._failure(envelope, "failed", ["factory_archive_write_failed"])

        try:
            with session_scope() as session:
                catalog = factory_records.upsert_archived(
                    session,
                    tenant_id=str(core.tenant_id),
                    record_id=str(core.record_id),
                    schema_version=envelope.schema_version,
                    content_hash=envelope.content_hash,
                )
                if (
                    catalog.content_hash != envelope.content_hash
                    or catalog.schema_version != envelope.schema_version
                ):
                    raise ValueError("factory_archive_identity_conflict")
        except ValueError:
            return self._failure(envelope, "failed", ["factory_archive_identity_conflict"])
        except Exception:
            return self._failure(envelope, "archived", ["factory_archive_catalog_failed"])

        try:
            existing = self._core.read(core.tenant_id, core.record_id)
        except Exception as error:
            return self._core_failure(envelope, f"factory_core_persist_failed:{type(error).__name__}")
        if existing:
            if len(existing) == 1 and existing[0].model_dump(mode="json") == core.model_dump(mode="json"):
                return self._ready(envelope, deduplicated=True)
            return self._core_failure(envelope, "factory_core_identity_conflict")

        try:
            self._core.insert(core)
            persisted = self._core.read(core.tenant_id, core.record_id)
        except Exception as error:
            return self._core_failure(envelope, f"factory_core_persist_failed:{type(error).__name__}")
        if len(persisted) == 1 and persisted[0].model_dump(mode="json") == core.model_dump(mode="json"):
            return self._ready(envelope, deduplicated=False)
        return self._core_failure(envelope, "factory_core_identity_conflict")

    def persist_normalized(
        self,
        normalization: NormalizationResult | dict,
        *,
        record_id: UUID,
        tenant_id: UUID | str,
        received_timestamp: datetime,
        raw_reference: str,
        parser_release: int,
        normalization_release: int,
        expected: FactoryResult,
    ) -> FactoryPersistenceResult:
        """Independently replay exact input before constructing the immutable successful-event archive."""
        normalized = NormalizationResult.model_validate(normalization)
        record, execution = self._factory.map_normalized_detailed(
            normalized,
            record_id=record_id,
            tenant_id=tenant_id,
            received_timestamp=received_timestamp,
            raw_reference=raw_reference,
            parser_release=parser_release,
            normalization_release=normalization_release,
        )
        if not execution.ok or record is None:
            return FactoryPersistenceResult(
                ok=False,
                state="failed",
                tenant_id=tenant_id,
                record_id=record_id,
                content_hash="",
                errors=["factory_mapping_not_persistable", *execution.errors],
            )
        if not factory_result_matches(execution.result, expected):
            record_envelope = FactoryArchiveEnvelope(
                schema_version=FACTORY_ARCHIVE_SCHEMA_VERSION,
                input=record,
                normalization=normalized,
                expected=expected,
            ).identified()
            return self._failure(record_envelope, "failed", ["factory_expected_result_mismatch"])
        envelope = FactoryArchiveEnvelope(
            schema_version=FACTORY_ARCHIVE_SCHEMA_VERSION,
            input=record,
            normalization=normalized,
            expected=execution.result,
        ).identified()
        return self.persist_envelope(envelope)

    def read_archive(self, content_hash: str) -> FactoryArchiveEnvelope:
        """Independently read exact archived content without consulting catalog or ClickHouse."""
        envelope, _ = self._archive.read(content_hash)
        return envelope

    def read_core(self, tenant_id: UUID | str, record_id: UUID) -> list[FactoryCore]:
        """Read Core only through the mandatory parameterized tenant boundary."""
        return self._core.read(tenant_id, record_id)
