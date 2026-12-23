"""Complete Factory event assembly from Core, archived lineage and exact module projections."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

from taxonomy_agent.domain.models.factory import FactoryAppliedModule, FactoryArchiveEnvelope, FactoryCore, FactoryResult
from taxonomy_agent.domain.models.factory_event import FactoryEventSearchResult
from taxonomy_agent.engine.factory import apply_factory, factory_core_matches, factory_result_matches
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_archive import FactoryArchiveError, FactoryArchiveStore

from taxonomy_agent.services.factory_projection_schema import COMMON_FIELD_TYPES, validate_range
from taxonomy_agent.services.factory_projection_search import FactoryModuleSearchService


class FactoryCoreReader(Protocol):
    """Core search boundary shared by ClickHouse and isolated event-assembly tests."""

    def search(
        self,
        *,
        tenant_id: UUID | str,
        record_id: UUID | None = None,
        received_start: datetime | None = None,
        received_before: datetime | None = None,
        event_type: str | None = None,
        event_severity: str | None = None,
        message_contains: str | None = None,
        limit: int,
        offset: int,
    ) -> list[FactoryCore]: ...


@dataclass(frozen=True)
class _Assembly:
    status: Literal["ready", "materialization_required", "materialization_incomplete", "stale", "materialization_failed"]
    event: FactoryResult | None = None
    materialized: bool = False
    missing_modules: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


class FactoryEventService:
    """Return complete events only when Core, archive and every required projection agree."""

    def __init__(
        self,
        factory: RuntimeNativeTaxonomy,
        archive: FactoryArchiveStore,
        core: FactoryCoreReader,
        modules: FactoryModuleSearchService,
    ) -> None:
        self._factory = factory
        self._archive = archive
        self._core = core
        self._modules = modules

    def _archived(self, core: FactoryCore) -> tuple[FactoryArchiveEnvelope, FactoryResult]:
        matches = []
        for content_hash in self._archive.content_hashes():
            try:
                envelope, _ = self._archive.read(content_hash)
            except FactoryArchiveError as error:
                raise ValueError(str(error)) from error
            if envelope.expected.core.record_id == core.record_id and str(envelope.expected.core.tenant_id) == str(
                core.tenant_id,
            ):
                matches.append(envelope)
        if not matches:
            raise ValueError("factory_archive_not_found")
        if len(matches) != 1:
            raise ValueError("factory_archive_identity_conflict")
        envelope = matches[0]
        identities = envelope.expected.releases
        snapshot = self._factory.load_release(identities.factory_release)
        if snapshot is None:
            raise ValueError(f"factory_release_not_found:{identities.factory_release}")
        replay = apply_factory(snapshot, envelope.input)
        if not replay.ok or not factory_result_matches(replay.result, envelope.expected):
            raise ValueError("factory_expected_result_mismatch")
        if not factory_core_matches(core, envelope.expected.core):
            raise ValueError("factory_expected_result_mismatch")
        return envelope, replay.result

    def _assemble(self, core: FactoryCore, materialize: Literal["never", "auto"]) -> _Assembly:
        envelope, expected = self._archived(core)
        projected_modules: list[FactoryAppliedModule] = []
        missing: list[str] = []
        materialized = False
        failure_status = None
        failure_errors: list[str] = []
        received_day = core.received_timestamp.replace(hour=0, minute=0, second=0, microsecond=0)
        for applied in expected.applied_modules:
            result = self._modules.search(
                tenant_id=core.tenant_id,
                module_name=applied.name,
                factory_release=expected.releases.factory_release,
                received_start=received_day,
                received_before=received_day + timedelta(days=1),
                materialize=materialize,
                filters={},
                limit=1000,
                record_id=core.record_id,
            )
            materialized = materialized or result.materialized
            if result.status != "ready":
                missing.append(applied.name)
                failure_status = result.status
                failure_errors = result.errors
                continue
            if result.module_content_hash != applied.content_hash:
                raise ValueError("factory_expected_result_mismatch")
            rows = [row for row in result.records if row.get("record_id") == str(core.record_id)]
            if len(rows) != 1:
                raise ValueError("factory_expected_result_mismatch")
            values = {name: value for name, value in rows[0].items() if name not in COMMON_FIELD_TYPES}
            if values != applied.values:
                raise ValueError("factory_expected_result_mismatch")
            projected_modules.append(applied.model_copy(update={"values": values}))

        if missing:
            if failure_status == "materialization_failed":
                return _Assembly(
                    "materialization_failed",
                    materialized=materialized,
                    missing_modules=tuple(missing),
                    errors=tuple(failure_errors or ["materialization_failed"]),
                )
            if failure_status == "stale":
                return _Assembly(
                    "stale",
                    materialized=materialized,
                    missing_modules=tuple(missing),
                    errors=("materialization_stale",),
                )
            status = "materialization_required" if not projected_modules else "materialization_incomplete"
            return _Assembly(
                status,
                materialized=materialized,
                missing_modules=tuple(missing),
                errors=(status,),
            )
        return _Assembly(
            "ready",
            event=FactoryResult(
                core=expected.core,
                applied_modules=projected_modules,
                lineage=envelope.expected.lineage,
                releases=envelope.expected.releases,
            ),
            materialized=materialized,
        )

    @staticmethod
    def _result(
        *,
        status: Literal[
            "ready",
            "empty",
            "materialization_required",
            "materialization_incomplete",
            "stale",
            "materialization_failed",
        ],
        tenant_id: UUID | str,
        limit: int,
        offset: int,
        events: list[FactoryResult] | None = None,
        materialized: bool = False,
        missing_modules: list[str] | None = None,
        errors: list[str] | None = None,
        has_more: bool = False,
    ) -> FactoryEventSearchResult:
        ok = status in {"ready", "empty"}
        return FactoryEventSearchResult(
            ok=ok,
            status=status,
            tenant_id=tenant_id,
            events=events or [],
            materialized=materialized,
            missing_modules=missing_modules or [],
            errors=errors or [],
            limit=limit,
            offset=offset,
            has_more=has_more,
            next_offset=offset + len(events or []) if ok and has_more else None,
        )

    def search(
        self,
        *,
        tenant_id: UUID | str,
        record_id: UUID | None = None,
        received_start: datetime | None = None,
        received_before: datetime | None = None,
        event_type: str | None = None,
        event_severity: str | None = None,
        message_contains: str | None = None,
        materialize: Literal["never", "auto"],
        limit: int,
        offset: int,
    ) -> FactoryEventSearchResult:
        """Assemble one bounded page only after every event has complete module coverage."""
        if limit < 1 or limit > 100 or offset < 0 or offset > 10000:
            raise ValueError("factory_projection_filter_invalid:pagination")
        if record_id is None and (received_start is None or received_before is None):
            raise ValueError("factory_projection_range_invalid")
        if (received_start is None) != (received_before is None):
            raise ValueError("factory_projection_range_invalid")
        if received_start is not None and received_before is not None:
            received_start, received_before = validate_range(received_start, received_before)
        cores = self._core.search(
            tenant_id=tenant_id,
            record_id=record_id,
            received_start=received_start,
            received_before=received_before,
            event_type=event_type,
            event_severity=event_severity,
            message_contains=message_contains,
            limit=limit + 1,
            offset=offset,
        )
        has_more = len(cores) > limit
        if not cores:
            return self._result(status="empty", tenant_id=tenant_id, limit=limit, offset=offset)
        events: list[FactoryResult] = []
        materialized = False
        for core in cores[:limit]:
            assembled = self._assemble(core, materialize)
            materialized = materialized or assembled.materialized
            if assembled.status != "ready" or assembled.event is None:
                return self._result(
                    status=assembled.status,
                    tenant_id=tenant_id,
                    limit=limit,
                    offset=offset,
                    materialized=materialized,
                    missing_modules=list(assembled.missing_modules),
                    errors=list(assembled.errors),
                )
            events.append(assembled.event)
        return self._result(
            status="ready",
            tenant_id=tenant_id,
            limit=limit,
            offset=offset,
            events=events,
            materialized=materialized,
            has_more=has_more,
        )
