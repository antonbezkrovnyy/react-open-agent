"""Pinned Iceberg snapshot search through ClickHouse DataLakeCatalog and Polaris REST."""

import re
from uuid import UUID

import clickhouse_connect

from taxonomy_agent.domain.models.factory_projection import FactoryProjectionFile
from taxonomy_agent.services.factory_iceberg_store import FactoryIcebergConfig
from taxonomy_agent.services.factory_materialization import ProjectionPlan
from taxonomy_agent.services.factory_projection_schema import decode_row, validate_filters


_DATABASE = re.compile(r"[a-z_][a-z0-9_]*")
_TABLE = re.compile(r"[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*")


def _literal(value: str) -> str:
    """Escape a service-owned SQL string literal; no caller-controlled value reaches DDL."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


class ClickHouseIcebergProjectionReader:
    """Read exact catalog-selected snapshots with tenant, range and allowlisted equality predicates."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str | None,
        database: str,
        iceberg: FactoryIcebergConfig,
    ) -> None:
        if _DATABASE.fullmatch(database) is None:
            raise ValueError("factory_iceberg_config_invalid")
        self._database = database
        self._iceberg = iceberg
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
        config = self._iceberg
        ddl = f"""
            CREATE DATABASE IF NOT EXISTS {self._database}
            ENGINE = DataLakeCatalog({_literal(config.rest_uri.rstrip('/') + '/v1')})
            SETTINGS
                catalog_type = 'rest',
                catalog_credential = {_literal(config.credential)},
                warehouse = {_literal(config.warehouse)},
                auth_scope = 'PRINCIPAL_ROLE:ALL',
                oauth_server_uri = {_literal(config.oauth2_server_uri)},
                storage_endpoint = {_literal(config.s3_endpoint)},
                vended_credentials = false,
                aws_access_key_id = {_literal(config.s3_access_key_id)},
                aws_secret_access_key = {_literal(config.s3_secret_access_key)},
                region = {_literal(config.s3_region)}
        """
        self._driver().command(ddl, settings={"allow_database_iceberg": 1})
        self._ready = True

    def read(
        self,
        plan: ProjectionPlan,
        file: FactoryProjectionFile,
        filters: dict[str, object],
        limit: int,
        record_id: UUID | None = None,
    ) -> list[dict[str, object]]:
        if file.kind != "iceberg" or file.snapshot_id is None or _TABLE.fullmatch(file.iceberg_table) is None:
            raise ValueError("factory_projection_file_invalid")
        self._ensure_schema()
        predicates = [
            "tenant_id = {tenant_id:String}",
            "received_timestamp >= {range_start:DateTime64(6)}",
            "received_timestamp < {range_end:DateTime64(6)}",
        ]
        parameters: dict[str, object] = {
            "tenant_id": plan.tenant_id,
            "range_start": plan.received_start,
            "range_end": plan.received_before,
            "limit": limit,
            "snapshot_id": file.snapshot_id,
        }
        if record_id is not None:
            predicates.append("record_id = {record_id:String}")
            parameters["record_id"] = str(record_id)
        for index, item in enumerate(validate_filters(plan.module, filters)):
            parameter = f"filter_{index}"
            predicates.append(f"{item.name} = {{{parameter}:{item.clickhouse_type}}}")
            parameters[parameter] = item.value
        result = self._driver().query(
            f"SELECT * FROM {self._database}.`{file.iceberg_table}` WHERE "
            + " AND ".join(predicates)
            + " ORDER BY received_timestamp, record_id LIMIT {limit:UInt32} "
            + "SETTINGS iceberg_snapshot_id = {snapshot_id:Int64}, use_iceberg_partition_pruning = 1",
            parameters=parameters,
        )
        return [decode_row(dict(zip(result.column_names, row, strict=True)), plan.module) for row in result.result_rows]

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
