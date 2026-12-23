"""Typed lazy-Parquet module search over exact ready coverage and ClickHouse file()."""

from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

import clickhouse_connect

from taxonomy_agent.domain.models.factory_projection import FactoryModuleSearchResult, FactoryProjectionFile
from taxonomy_agent.services.factory_materialization import FactoryMaterializationService, ProjectionPlan
from taxonomy_agent.services.factory_projection_schema import decode_row, validate_filters, validate_range
from taxonomy_agent.services.factory_projection_store import FactoryProjectionStore


class ProjectionReader(Protocol):
    """Storage-specific exact-generation reader used by the shared module-search state machine."""

    def read(
        self,
        plan: ProjectionPlan,
        file: FactoryProjectionFile,
        filters: dict[str, object],
        limit: int,
        record_id: UUID | None = None,
    ) -> list[dict[str, object]]: ...

    def close(self) -> None: ...


class ClickHouseProjectionReader:
    """Query exact catalog-selected Parquet files with tenant and bounded-range predicates."""

    def __init__(self, *, host: str, port: int, username: str, password: str | None):
        self._settings = {
            "host": host,
            "port": port,
            "username": username,
            "password": password or "",
            "database": "default",
        }
        self._client = None

    def _driver(self):
        if self._client is None:
            self._client = clickhouse_connect.get_client(**self._settings)
        return self._client

    def read(
        self,
        plan: ProjectionPlan,
        file: FactoryProjectionFile,
        filters: dict[str, object],
        limit: int,
        record_id: UUID | None = None,
    ) -> list[dict[str, object]]:
        predicates = [
            "tenant_id = {tenant_id:String}",
            "received_timestamp >= {range_start:DateTime64(6)}",
            "received_timestamp < {range_end:DateTime64(6)}",
        ]
        parameters: dict[str, object] = {
            "tenant_id": plan.tenant_id,
            "range_start": plan.received_start,
            "range_end": plan.received_before,
            "projection_path": FactoryProjectionStore.clickhouse_relative_path(plan.identity),
            "limit": limit,
        }
        if record_id is not None:
            predicates.append("record_id = {record_id:String}")
            parameters["record_id"] = str(record_id)
        for index, item in enumerate(validate_filters(plan.module, filters)):
            parameter = f"filter_{index}"
            predicates.append(f"{item.name} = {{{parameter}:{item.clickhouse_type}}}")
            parameters[parameter] = item.value
        result = self._driver().query(
            "SELECT * FROM file({projection_path:String}, 'Parquet') WHERE "
            + " AND ".join(predicates)
            + " ORDER BY received_timestamp, record_id LIMIT {limit:UInt32}",
            parameters=parameters,
        )
        return [decode_row(dict(zip(result.column_names, row, strict=True)), plan.module) for row in result.result_rows]

    def close(self) -> None:
        if self._client is not None:
            self._client.close()


class FactoryModuleSearchService:
    """Resolve exact current coverage, optionally materialize it, then return typed rows."""

    def __init__(self, materialization: FactoryMaterializationService, reader: ProjectionReader):
        self._materialization = materialization
        self._reader = reader

    @staticmethod
    def _result(
        status: Literal["ready", "empty", "materialization_required", "stale", "materialization_failed"],
        plan: ProjectionPlan,
        *,
        file: FactoryProjectionFile | None = None,
        records: list[dict[str, object]] | None = None,
        materialized: bool = False,
        errors: list[str] | None = None,
    ) -> FactoryModuleSearchResult:
        return FactoryModuleSearchResult(
            ok=status in {"ready", "empty"},
            status=status,
            tenant_id=plan.tenant_id,
            module_name=plan.module.name,
            factory_release=plan.factory_release,
            factory_content_hash=plan.factory_content_hash,
            module_content_hash=plan.module.content_hash,
            schema_content_hash=plan.schema.content_hash,
            source_set_hash=plan.source_set_hash,
            generation_id="" if file is None else file.generation_id,
            physical_sha256="" if file is None else file.physical_sha256,
            source_row_count=plan.source_row_count,
            records=records or [],
            materialized=materialized,
            errors=errors or [],
        )

    def search(
        self,
        *,
        tenant_id: UUID | str,
        module_name: str,
        factory_release: int,
        received_start: datetime,
        received_before: datetime,
        materialize: Literal["never", "auto"],
        filters: dict[str, object],
        limit: int,
        record_id: UUID | None = None,
    ) -> FactoryModuleSearchResult:
        start, before = validate_range(received_start, received_before)
        if limit < 1 or limit > 1000:
            raise ValueError("factory_projection_filter_invalid:limit")
        plan = self._materialization.plan(
            tenant_id=str(tenant_id),
            module_name=module_name,
            factory_release=factory_release,
            received_start=start,
            received_before=before,
        )
        validate_filters(plan.module, filters)
        if plan.source_row_count == 0:
            return self._result("empty", plan)
        materialized = False
        if materialize == "never":
            try:
                file = self._materialization.current_ready(plan)
            except (ValueError, OSError):
                return self._result("stale", plan, errors=["materialization_stale"])
            if file is None:
                status = "stale" if self._materialization.current_state(plan) is not None else "materialization_required"
                return self._result(status, plan, errors=[status])
        else:
            try:
                file = self._materialization.current_ready(plan)
                materialized = False
            except (ValueError, OSError):
                file = None
                materialized = True
            if file is None:
                try:
                    file = self._materialization.materialize(plan)
                    materialized = True
                except (ValueError, OSError) as error:
                    return self._result(
                        "materialization_failed",
                        plan,
                        materialized=True,
                        errors=[str(error)],
                    )
        try:
            current = self._materialization.current_ready(plan)
            if current is None or current.physical_sha256 != file.physical_sha256:
                return self._result("stale", plan, errors=["materialization_stale"])
            records = self._reader.read(plan, current, filters, limit, record_id=record_id)
            return self._result("ready", plan, file=current, records=records, materialized=materialized)
        except (ValueError, OSError):
            return self._result("stale", plan, errors=["materialization_stale"])

    def close(self) -> None:
        self._reader.close()
