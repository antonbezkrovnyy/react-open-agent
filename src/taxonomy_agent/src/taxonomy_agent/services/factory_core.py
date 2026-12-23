"""Lazy ClickHouse access for the flat ten-column Factory Core table."""

from datetime import datetime, timezone
import re
from uuid import UUID

import clickhouse_connect

from taxonomy_agent.domain.models.factory import FactoryCore


CORE_COLUMNS = (
    "record_id",
    "tenant_id",
    "schema_version",
    "received_timestamp",
    "raw_reference",
    "event_timestamp",
    "event_type",
    "event_modules",
    "event_severity",
    "message",
)
_DATABASE = re.compile(r"[a-z_][a-z0-9_]*")


class ClickHouseFactoryCore:
    """Insert and reconcile exact Core rows with parameterized tenant-scoped reads."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str | None,
        database: str,
    ) -> None:
        if _DATABASE.fullmatch(database) is None:
            raise ValueError("factory_clickhouse_config_invalid")
        self._table = f"{database}.core"
        self._database = database
        self._settings = {
            "host": host,
            "port": port,
            "username": username,
            "password": password or "",
            "database": "default",
        }
        self._client = None
        self._ready = False

    def _driver(self):
        if self._client is None:
            self._client = clickhouse_connect.get_client(**self._settings)
        return self._client

    def _ensure_schema(self) -> None:
        if self._ready:
            return
        driver = self._driver()
        driver.command(f"CREATE DATABASE IF NOT EXISTS {self._database}")
        driver.command(f"""
            CREATE TABLE IF NOT EXISTS {self._table} (
                record_id UUID,
                tenant_id String,
                schema_version UInt8,
                received_timestamp DateTime64(6, 'UTC'),
                raw_reference String,
                event_timestamp Nullable(DateTime64(6, 'UTC')),
                event_type Array(String),
                event_modules Array(String),
                event_severity Nullable(Enum8('debug'=1, 'info'=2, 'warning'=3, 'error'=4, 'critical'=5)),
                message Nullable(String)
            ) ENGINE = MergeTree ORDER BY (tenant_id, record_id)
        """)
        driver.command(f"ALTER TABLE {self._table} ADD COLUMN IF NOT EXISTS event_modules Array(String) AFTER event_type")
        self._ready = True

    def insert(self, core: FactoryCore) -> None:
        """Insert exactly one flat semantic Core row; reconciliation happens before this call."""
        self._ensure_schema()
        self._driver().insert(
            self._table,
            [[
                core.record_id,
                str(core.tenant_id),
                core.schema_version,
                core.received_timestamp,
                core.raw_reference,
                core.event_timestamp,
                list(core.event_type),
                list(core.event_modules or []),
                core.event_severity,
                core.message,
            ]],
            column_names=list(CORE_COLUMNS),
        )

    def read(self, tenant_id: UUID | str, record_id: UUID) -> list[FactoryCore]:
        """Read only within the parameterized tenant and logical record boundary."""
        self._ensure_schema()
        result = self._driver().query(
            f"SELECT {', '.join(CORE_COLUMNS)} FROM {self._table} "
            "WHERE tenant_id = {tenant_id:String} AND record_id = {record_id:UUID}",
            parameters={"tenant_id": str(tenant_id), "record_id": record_id},
        )
        cores = []
        for row in result.result_rows:
            values = dict(zip(CORE_COLUMNS, row, strict=True))
            for name in ("received_timestamp", "event_timestamp"):
                value = values[name]
                if isinstance(value, datetime):
                    values[name] = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(
                        timezone.utc,
                    )
            cores.append(FactoryCore.model_validate(values))
        return cores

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
    ) -> list[FactoryCore]:
        """Search Core through parameterized tenant-scoped filters only."""
        self._ensure_schema()
        predicates = ["tenant_id = {tenant_id:String}"]
        parameters: dict[str, object] = {
            "tenant_id": str(tenant_id),
            "limit": limit,
            "offset": offset,
        }
        if record_id is not None:
            predicates.append("record_id = {record_id:UUID}")
            parameters["record_id"] = record_id
        if received_start is not None:
            predicates.append("received_timestamp >= {received_start:DateTime64(6, 'UTC')}")
            parameters["received_start"] = received_start
        if received_before is not None:
            predicates.append("received_timestamp < {received_before:DateTime64(6, 'UTC')}")
            parameters["received_before"] = received_before
        if event_type is not None:
            predicates.append("has(event_type, {event_type:String})")
            parameters["event_type"] = event_type
        if event_severity is not None:
            predicates.append("event_severity = {event_severity:String}")
            parameters["event_severity"] = event_severity
        if message_contains is not None:
            predicates.append("message IS NOT NULL AND positionCaseInsensitive(message, {message_contains:String}) > 0")
            parameters["message_contains"] = message_contains
        result = self._driver().query(
            f"SELECT {', '.join(CORE_COLUMNS)} FROM {self._table} WHERE "
            + " AND ".join(predicates)
            + " ORDER BY received_timestamp, record_id LIMIT {limit:UInt32} OFFSET {offset:UInt32}",
            parameters=parameters,
        )
        cores = []
        for row in result.result_rows:
            values = dict(zip(CORE_COLUMNS, row, strict=True))
            for name in ("received_timestamp", "event_timestamp"):
                value = values[name]
                if isinstance(value, datetime):
                    values[name] = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(
                        timezone.utc,
                    )
            cores.append(FactoryCore.model_validate(values))
        return cores

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
