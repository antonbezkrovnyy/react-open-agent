"""Separate Factory control plane and deterministic typed-event runtime."""

from datetime import datetime, timezone
import threading
from uuid import UUID

from normalization_agent.domain.models.registry import NormalizationResult
from normalization_agent.services.runtime import RuntimeNormalization
from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.factory import (
    FACTORY_CORE_SCHEMA_VERSION,
    FactoryCore,
    FactoryExecutionResult,
    FactoryInput,
    FactoryLineage,
    FactoryRegistryDraft,
    FactoryReleaseIdentities,
    FactoryResult,
    FactorySnapshot,
)
from taxonomy_agent.engine.factory import (
    apply_factory,
    publish_factory_draft,
    publish_factory_genesis,
)
from taxonomy_agent.engine.observation import build_observation
from taxonomy_agent.storage import factory as factory_storage
from taxonomy_agent.storage.db import database_url, engine, ensure_schema, session_scope, utcnow
from taxonomy_agent.storage.models import TaxonomyFactoryDraftRecord, TaxonomyMetadataRecord
from taxonomy_agent.storage.scope import require_registry_mode


FACTORY_PUBLICATION_LOCK = threading.RLock()

# Releases are immutable, so the active snapshot is cached process-wide keyed by
# (database URL, active version): the API constructs the runtime service per request,
# and the durable version check keeps the cache correct for publications from any
# process or code path.
_ACTIVE_SNAPSHOT_CACHE: dict[tuple[str, int], FactorySnapshot | None] = {}


class RuntimeNativeTaxonomy:
    """Persist and execute only model-authored Factory registries, never MP mappings or events."""

    def __init__(self, normalization_service: RuntimeNormalization | None = None) -> None:
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "factory")
        self.normalization_service = normalization_service or RuntimeNormalization()

    def load_active(self) -> FactorySnapshot | None:
        """Load the active snapshot through the process-wide version-checked cache.

        Releases are immutable: the expensive load and full payload validation run
        only when the durable active version changes; the steady-state per-call cost
        is one metadata row read. The cache key includes the database URL, so
        isolated test databases never observe each other's snapshots.
        """
        url = database_url()
        with Session(engine()) as session:
            metadata = session.get(TaxonomyMetadataRecord, "factory_active_release")
            version = 0 if metadata is None else int(metadata.value)
        key = (url, version)
        if key in _ACTIVE_SNAPSHOT_CACHE:
            return _ACTIVE_SNAPSHOT_CACHE[key]
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "factory")
            snapshot = factory_storage.load_active(session)
        _ACTIVE_SNAPSHOT_CACHE[key] = snapshot
        return snapshot

    def load_release(self, version: int) -> FactorySnapshot | None:
        """Load an exact historical Factory release without a code-seeded baseline."""
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "factory")
            return factory_storage.load_release(session, version)

    def status(self) -> dict:
        """Report the durable Factory head, including an honest uninitialized state."""
        active = self.load_active()
        return {
            "ok": True,
            "mode": "factory",
            "release": None if active is None else active.version,
            "content_hash": None if active is None else active.content_hash,
            "event_types": 0 if active is None else len(active.event_types.values),
            "modules": 0 if active is None else len(active.modules),
            "mappings": 0 if active is None else len(active.mappings),
        }

    def releases(self) -> dict:
        """List only actual persisted Factory releases."""
        active = self.load_active()
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "factory")
            items = factory_storage.list_releases(session)
        for item in items:
            item["active"] = active is not None and item["version"] == active.version
        return {"ok": True, "items": items, "total": len(items)}

    def get_draft(self, draft_id: str) -> dict | None:
        """Read one exact Factory draft and its durable publication state."""
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "factory")
            return factory_storage.get_draft(session, draft_id)

    def drafts(self) -> dict:
        """List Factory draft state without mutating it."""
        ensure_schema()
        with Session(engine()) as session:
            require_registry_mode(session, "factory")
            items = factory_storage.list_drafts(session)
        return {"ok": True, "items": items, "total": len(items)}

    def publish_genesis(self, snapshot: FactorySnapshot) -> dict:
        """Atomically validate and publish the first fully model-authored Factory snapshot."""
        candidate = snapshot.identified()
        with FACTORY_PUBLICATION_LOCK:
            with session_scope() as session:
                require_registry_mode(session, "factory")
                metadata = session.get(TaxonomyMetadataRecord, "factory_active_release", with_for_update=True)
                if metadata is None:
                    raise RuntimeError("factory_active_release_missing")
                if factory_storage.load_active(session) is not None:
                    return {"ok": False, "error": "factory_genesis_already_published"}
                publication = publish_factory_genesis(candidate)
                if not publication.ok or publication.release is None:
                    return {"ok": False, "error": "factory_validation_failed", "issues": publication.errors}
                factory_storage.insert_release(session, publication.release)
                metadata.value = str(publication.release.version)
                session.flush()
                return {
                    "ok": True,
                    "version": publication.release.version,
                    "content_hash": publication.release.content_hash,
                    "status": "published",
                    "issues": [],
                }

    def save_draft(self, draft: FactoryRegistryDraft) -> dict:
        """Save an exact version-zero candidate only against the current active version and hash."""
        if draft.candidate.version != 0 or draft.candidate.event_types.version != 0:
            return {"ok": False, "error": "factory_draft_version_invalid"}
        candidate = draft.model_copy(update={"candidate": draft.candidate.identified()})
        with session_scope() as session:
            require_registry_mode(session, "factory")
            active = factory_storage.load_active(session)
            if active is None:
                return {"ok": False, "error": "factory_active_release_missing"}
            if (
                candidate.base_factory_release != active.version
                or candidate.base_factory_content_hash != active.content_hash
            ):
                return {
                    "ok": False,
                    "error": (
                        "factory_stale_draft:"
                        f"{candidate.base_factory_release}:{candidate.base_factory_content_hash}"
                    ),
                    "active_release": active.version,
                    "active_content_hash": active.content_hash,
                }
            return factory_storage.save_draft(session, candidate)

    @staticmethod
    def _report(release: FactorySnapshot) -> dict:
        return {
            "ok": True,
            "version": release.version,
            "content_hash": release.content_hash,
            "status": "published",
            "issues": [],
            "mappings": len(release.mappings),
            "evidence": sum(len(item.evidence) for item in release.mappings),
        }

    def publish_draft(self, draft_id: str) -> dict:
        """Recheck the exact active base under row locks and publish through the existing pure gates."""
        with FACTORY_PUBLICATION_LOCK:
            with session_scope() as session:
                require_registry_mode(session, "factory")
                draft = session.get(TaxonomyFactoryDraftRecord, draft_id, with_for_update=True)
                if draft is None:
                    return {"ok": False, "error": "factory_draft_not_found", "draft_id": draft_id}
                if draft.status == "published":
                    return {"draft_id": draft_id, **draft.report}
                metadata = session.get(TaxonomyMetadataRecord, "factory_active_release", with_for_update=True)
                if metadata is None:
                    raise RuntimeError("factory_active_release_missing")
                active = factory_storage.load_active(session)
                if active is None:
                    return {"ok": False, "error": "factory_active_release_missing", "draft_id": draft_id}
                candidate = FactoryRegistryDraft.model_validate(draft.payload)
                publication = publish_factory_draft(candidate, active)
                if not publication.ok or publication.release is None:
                    status = (
                        "stale"
                        if any(error.startswith("factory_stale_draft") for error in publication.errors)
                        else "rejected"
                    )
                    report = {
                        "ok": False,
                        "error": "factory_validation_failed",
                        "issues": publication.errors,
                    }
                    draft.status = status
                    draft.report = report
                    draft.updated_at = utcnow()
                    return {"draft_id": draft_id, **report}
                factory_storage.insert_release(session, publication.release)
                metadata.value = str(publication.release.version)
                report = self._report(publication.release)
                draft.status = "published"
                draft.report = report
                draft.updated_at = utcnow()
                session.flush()
                return {"draft_id": draft_id, **report}

    @staticmethod
    def _failure(
        *,
        record_id: UUID,
        tenant_id: UUID | str,
        received_timestamp: datetime,
        raw_reference: str,
        parser_release: int,
        normalization_release: int,
        snapshot: FactorySnapshot | None,
        errors: list[str],
    ) -> FactoryExecutionResult:
        """Return typed diagnostics without requiring an observation or inventing an active snapshot."""
        received = received_timestamp.astimezone(timezone.utc)
        core = FactoryCore(
            record_id=record_id,
            tenant_id=tenant_id,
            schema_version=FACTORY_CORE_SCHEMA_VERSION,
            received_timestamp=received,
            raw_reference=raw_reference,
            event_modules=[],
        )
        lineage = [
            FactoryLineage(field=f"core.{name}", value=value, source_kind="record_metadata", source_value=value)
            for name, value in (
                ("record_id", record_id),
                ("tenant_id", tenant_id),
                ("received_timestamp", received),
                ("raw_reference", raw_reference),
            )
        ]
        lineage.insert(2, FactoryLineage(
            field="core.schema_version",
            value=FACTORY_CORE_SCHEMA_VERSION,
            source_kind="constant",
            source_value=FACTORY_CORE_SCHEMA_VERSION,
            constant=FACTORY_CORE_SCHEMA_VERSION,
        ))
        return FactoryExecutionResult(
            ok=False,
            result=FactoryResult(
                core=core,
                applied_modules=[],
                lineage=lineage,
                releases=FactoryReleaseIdentities(
                    parser_release=parser_release,
                    normalization_release=normalization_release,
                    factory_release=0 if snapshot is None else snapshot.version,
                    factory_content_hash="" if snapshot is None else snapshot.content_hash,
                    event_type_dictionary_version=0 if snapshot is None else snapshot.event_types.version,
                    event_type_dictionary_content_hash=(
                        "" if snapshot is None else snapshot.event_types.content_hash
                    ),
                ),
            ),
            errors=list(dict.fromkeys(errors)),
        )

    def map(self, record: FactoryInput) -> FactoryExecutionResult:
        """Load the durable active registry and execute its declarative Factory mapping."""
        active = self.load_active()
        if active is None:
            return self._failure(
                record_id=record.record_id,
                tenant_id=record.tenant_id,
                received_timestamp=record.received_timestamp,
                raw_reference=record.raw_reference,
                parser_release=record.observation.parser.parser_release,
                normalization_release=record.observation.parser.normalization_release,
                snapshot=None,
                errors=["factory_active_release_missing"],
            )
        return apply_factory(active, record)

    def map_normalized(
        self,
        normalization: NormalizationResult | dict,
        *,
        record_id: UUID,
        tenant_id: UUID | str,
        received_timestamp: datetime,
        raw_reference: str,
        parser_release: int,
        normalization_release: int,
    ) -> FactoryExecutionResult:
        """Rebuild and execute a FactoryInput without retaining it or adding persistence side effects."""
        _, execution = self.map_normalized_detailed(
            normalization,
            record_id=record_id,
            tenant_id=tenant_id,
            received_timestamp=received_timestamp,
            raw_reference=raw_reference,
            parser_release=parser_release,
            normalization_release=normalization_release,
        )
        return execution

    def build_input(
        self,
        normalization: NormalizationResult | dict,
        *,
        record_id: UUID,
        tenant_id: UUID | str,
        received_timestamp: datetime,
        raw_reference: str,
        parser_release: int,
        normalization_release: int,
    ) -> FactoryInput:
        """Build one typed observation for deterministic execution or gated Factory research."""
        normalized = NormalizationResult.model_validate(normalization)
        if not normalized.ok or normalized.errors:
            raise ValueError((normalized.errors or ["normalization_failed"])[0])
        actual_parser_release = self.normalization_service.parser_snapshot.version
        if parser_release != actual_parser_release:
            raise ValueError(f"parser_release_mismatch:expected={actual_parser_release}:actual={parser_release}")
        actual_normalization_release = self.normalization_service.snapshot.version
        if normalization_release != actual_normalization_release:
            raise ValueError(
                "normalization_release_mismatch:"
                f"expected={actual_normalization_release}:actual={normalization_release}"
            )
        parser = next(
            (
                item
                for item in self.normalization_service.parser_snapshot.parsers
                if item.parser_id == normalized.parser_id
            ),
            None,
        )
        if parser is None:
            raise ValueError(f"factory_mapping_not_found:{normalized.parser_id}:{normalization_release}")
        built = build_observation(
            normalized,
            parser_description=parser.description,
            family=parser.family,
            parser_release=parser_release,
            normalization_release=normalization_release,
            field_metadata=self.normalization_service.snapshot.normalization_fields,
        )
        if not built.ok or built.observation is None:
            raise ValueError(built.errors[0] if built.errors else "taxonomy_observation_failed")
        return FactoryInput(
            record_id=record_id,
            tenant_id=tenant_id,
            received_timestamp=received_timestamp,
            raw_reference=raw_reference,
            observation=built.observation,
        )

    def map_normalized_detailed(
        self,
        normalization: NormalizationResult | dict,
        *,
        record_id: UUID,
        tenant_id: UUID | str,
        received_timestamp: datetime,
        raw_reference: str,
        parser_release: int,
        normalization_release: int,
    ) -> tuple[FactoryInput | None, FactoryExecutionResult]:
        """Return the exact typed input and execution for a separate explicit runtime-persistence call."""
        normalized = NormalizationResult.model_validate(normalization)
        failure_metadata = {
            "record_id": record_id,
            "tenant_id": tenant_id,
            "received_timestamp": received_timestamp,
            "raw_reference": raw_reference,
            "parser_release": parser_release,
            "normalization_release": normalization_release,
        }
        if not normalized.ok or normalized.errors:
            return None, self._failure(
                **failure_metadata,
                snapshot=None,
                errors=normalized.errors or ["normalization_failed"],
            )
        actual_parser_release = self.normalization_service.parser_snapshot.version
        if parser_release != actual_parser_release:
            return None, self._failure(
                **failure_metadata,
                snapshot=None,
                errors=[f"parser_release_mismatch:expected={actual_parser_release}:actual={parser_release}"],
            )
        actual_normalization_release = self.normalization_service.snapshot.version
        if normalization_release != actual_normalization_release:
            return None, self._failure(
                **failure_metadata,
                snapshot=None,
                errors=[
                    "normalization_release_mismatch:"
                    f"expected={actual_normalization_release}:actual={normalization_release}"
                ],
            )
        active = self.load_active()
        if active is None:
            return None, self._failure(
                **failure_metadata,
                snapshot=None,
                errors=["factory_active_release_missing"],
            )
        parser = next(
            (
                item
                for item in self.normalization_service.parser_snapshot.parsers
                if item.parser_id == normalized.parser_id
            ),
            None,
        )
        if parser is None:
            return None, self._failure(
                **failure_metadata,
                snapshot=active,
                errors=[f"factory_mapping_not_found:{normalized.parser_id}:{normalization_release}"],
            )
        built = build_observation(
            normalized,
            parser_description=parser.description,
            family=parser.family,
            parser_release=parser_release,
            normalization_release=normalization_release,
            field_metadata=self.normalization_service.snapshot.normalization_fields,
        )
        if not built.ok or built.observation is None:
            return None, self._failure(
                **failure_metadata,
                snapshot=active,
                errors=built.errors,
            )
        record = FactoryInput(
            record_id=record_id,
            tenant_id=tenant_id,
            received_timestamp=received_timestamp,
            raw_reference=raw_reference,
            observation=built.observation,
        )
        return record, apply_factory(active, record)
