"""Iceberg table commits and pinned-snapshot validation for Factory projections."""

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import re
from typing import cast

import pyarrow as pa
from pyiceberg.catalog import load_catalog
from pyiceberg.exceptions import NamespaceAlreadyExistsError, NoSuchTableError
from pyiceberg.expressions import AlwaysTrue
from pyiceberg.io.pyarrow import _dataframe_to_data_files  # type: ignore[reportPrivateImportUsage]
from pyiceberg.transforms import BucketTransform, DayTransform

from taxonomy_agent.config import ApiSettings
from taxonomy_agent.services.factory_projection_schema import ProjectionSchema
from taxonomy_agent.services.factory_projection_store import PhysicalProjection, ProjectionIdentity


_SAFE_NAMESPACE = re.compile(r"[a-z_][a-z0-9_]*")
_SAFE_MODULE = re.compile(r"[a-z_][a-z0-9_]*")
_SAFE_HASH = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class FactoryIcebergConfig:
    """Service-owned REST and static S3 configuration; none of it is returned by the API."""

    rest_uri: str
    warehouse: str
    warehouse_uri: str
    credential: str
    oauth2_server_uri: str
    s3_endpoint: str
    s3_access_key_id: str
    s3_secret_access_key: str
    s3_region: str = "us-east-1"
    namespace: str = "factory"

    @classmethod
    def from_api_settings(cls, settings: ApiSettings) -> "FactoryIcebergConfig":
        """Build the single REST/S3 configuration shared by runtime, bootstrap and acceptance."""
        return cls(
            rest_uri=settings.factory_iceberg_rest_uri,
            warehouse="factory",
            warehouse_uri=settings.factory_modules_warehouse_uri,
            credential=settings.factory_iceberg_credential,
            oauth2_server_uri=settings.factory_iceberg_oauth2_server_uri,
            s3_endpoint=settings.factory_s3_endpoint,
            s3_access_key_id=settings.factory_s3_access_key_id,
            s3_secret_access_key=settings.factory_s3_secret_access_key,
            s3_region=settings.factory_s3_region,
        )

    def catalog_properties(self) -> dict[str, str]:
        """Build PyIceberg REST properties with credential vending disabled for SeaweedFS."""
        return {
            "type": "rest",
            "uri": self.rest_uri,
            "warehouse": self.warehouse,
            "credential": self.credential,
            "oauth2-server-uri": self.oauth2_server_uri,
            "scope": "PRINCIPAL_ROLE:ALL",
            "header.X-Iceberg-Access-Delegation": "",
            "py-io-impl": "pyiceberg.io.pyarrow.PyArrowFileIO",
            "s3.endpoint": self.s3_endpoint,
            "s3.access-key-id": self.s3_access_key_id,
            "s3.secret-access-key": self.s3_secret_access_key,
            "s3.region": self.s3_region,
            "rest.client.connection-timeout-ms": "5000",
            "rest.client.socket-timeout-ms": "60000",
        }


class FactoryIcebergProjectionStore:
    """Publish exact source sets as immutable Iceberg snapshots and validate their logical content."""

    kind = "iceberg"

    def __init__(self, config: FactoryIcebergConfig, *, catalog=None) -> None:
        if _SAFE_NAMESPACE.fullmatch(config.namespace) is None:
            raise ValueError("factory_projection_identity_conflict")
        self._config = config
        self._catalog = catalog

    def _get_catalog(self):
        """Connect inside the materialization error boundary, not during API service construction."""
        if self._catalog is None:
            self._catalog = load_catalog(self._config.warehouse, **self._config.catalog_properties())
        return self._catalog

    @staticmethod
    def _module_name(schema: ProjectionSchema) -> str:
        metadata = schema.arrow.metadata or {}
        value = metadata.get(b"factory.module.name")
        module_name = value.decode("utf-8") if isinstance(value, bytes) else value
        if not isinstance(module_name, str) or _SAFE_MODULE.fullmatch(module_name) is None:
            raise ValueError("factory_projection_identity_conflict")
        return module_name

    def _table_name(self, schema: ProjectionSchema) -> str:
        if _SAFE_HASH.fullmatch(schema.content_hash) is None:
            raise ValueError("factory_projection_identity_conflict")
        return f"{self._module_name(schema)}__{schema.content_hash[:16]}"

    def _identifier(self, schema: ProjectionSchema) -> tuple[str, str]:
        return self._config.namespace, self._table_name(schema)

    def _table_location(self, schema: ProjectionSchema) -> str:
        return f"{self._config.warehouse_uri.rstrip('/')}/{self._config.namespace}/{self._table_name(schema)}"

    @staticmethod
    def _validate_table(table, identity: ProjectionIdentity, schema: ProjectionSchema) -> None:
        properties = table.properties
        if (
            properties.get("factory.schema.content_hash") != schema.content_hash
            or properties.get("factory.module.content_hash") != identity.module_content_hash
        ):
            raise ValueError("factory_projection_schema_mismatch")
        fields = table.spec().fields
        if len(fields) != 2:
            raise ValueError("factory_projection_schema_mismatch")
        source_names = [table.schema().find_field(field.source_id).name for field in fields]
        if (
            source_names != ["tenant_id", "received_timestamp"]
            or not isinstance(fields[0].transform, BucketTransform)
            or str(fields[0].transform) != "bucket[16]"
            or not isinstance(fields[1].transform, DayTransform)
        ):
            raise ValueError("factory_projection_schema_mismatch")

    def _load_or_create(self, identity: ProjectionIdentity, schema: ProjectionSchema):
        catalog = self._get_catalog()
        identifier = self._identifier(schema)
        try:
            table = catalog.load_table(identifier)
        except NoSuchTableError:
            try:
                catalog.create_namespace(self._config.namespace)
            except NamespaceAlreadyExistsError:
                pass
            table = catalog.create_table(
                identifier,
                schema=schema.arrow,
                location=self._table_location(schema),
                properties={
                    "factory.schema.content_hash": schema.content_hash,
                    "factory.module.content_hash": identity.module_content_hash,
                    "factory.module.name": self._module_name(schema),
                    "write.parquet.compression-codec": "zstd",
                },
            )
            with table.transaction() as transaction:
                with transaction.update_spec() as update:
                    update.add_field("tenant_id", BucketTransform(16), "tenant_id_bucket")
                    update.add_field("received_timestamp", DayTransform(), "received_timestamp_day")
            table = catalog.load_table(identifier)
        self._validate_table(table, identity, schema)
        return table

    def _load(self, identity: ProjectionIdentity, schema: ProjectionSchema):
        table = self._get_catalog().load_table(self._identifier(schema))
        self._validate_table(table, identity, schema)
        return table

    @staticmethod
    def _ordered(rows: list[dict[str, object]]) -> list[dict[str, object]]:
        return sorted(rows, key=lambda row: (row["received_timestamp"], row["record_id"]))

    @classmethod
    def _rows(cls, table, snapshot_id: int) -> list[dict[str, object]]:
        return cls._ordered(table.scan(snapshot_id=snapshot_id).to_arrow().to_pylist())

    @staticmethod
    def _fingerprint(rows: list[dict[str, object]]) -> str:
        canonical = json.dumps(
            rows,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
            default=str,
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def _physical(
        self,
        table,
        identity: ProjectionIdentity,
        schema: ProjectionSchema,
        snapshot_id: int,
        rows: list[dict[str, object]],
    ) -> PhysicalProjection:
        files = table.inspect.files(snapshot_id=snapshot_id).to_pylist()
        received = [cast(datetime, row["received_timestamp"]) for row in rows]
        return PhysicalProjection(
            file_id=identity.source_set_hash,
            physical_sha256=self._fingerprint(rows),
            bytes=sum(int(row["file_size_in_bytes"]) for row in files),
            row_count=len(rows),
            min_received=min(received).isoformat() if received else None,
            max_received=max(received).isoformat() if received else None,
            iceberg_table=f"{self._config.namespace}.{self._table_name(schema)}",
            snapshot_id=snapshot_id,
        )

    @classmethod
    def _matching_snapshots(cls, table, source_set_hash: str) -> list:
        matches = [
            snapshot
            for snapshot in table.metadata.snapshots
            if (snapshot.summary or {}).get("factory.source_set_hash") == source_set_hash
        ]
        return sorted(matches, key=lambda snapshot: (snapshot.timestamp_ms, snapshot.snapshot_id))

    def write(
        self,
        identity: ProjectionIdentity,
        schema: ProjectionSchema,
        table: pa.Table,
        *,
        replace_invalid: bool = False,
    ) -> PhysicalProjection:
        """Reuse an exact source-set commit or create one full-coverage snapshot with new commit metadata."""
        iceberg = self._load_or_create(identity, schema)
        expected = self._ordered(table.to_pylist())
        existing = None
        for snapshot in self._matching_snapshots(iceberg, identity.source_set_hash):
            rows = self._rows(iceberg, snapshot.snapshot_id)
            if rows != expected:
                raise ValueError("factory_projection_identity_conflict")
            if existing is None:
                existing = self._physical(iceberg, identity, schema, snapshot.snapshot_id, rows)
        if existing is not None:
            return existing

        # One snapshot producer keeps delete + append atomic; shorthand overwrite commits them separately.
        properties = {
            "factory.source_set_hash": identity.source_set_hash,
            "factory.schema.content_hash": schema.content_hash,
            "factory.module.content_hash": identity.module_content_hash,
            "factory.release": str(identity.factory_release),
        }
        current = iceberg.current_snapshot()
        previous_files = set() if current is None else {
            entry.data_file
            for manifest in current.manifests(iceberg.io)
            for entry in manifest.fetch_manifest_entry(iceberg.io, discard_deleted=True)
        }
        with iceberg.transaction() as transaction:
            with transaction.update_snapshot(snapshot_properties=properties).overwrite() as overwrite:
                overwrite.delete_by_predicate(AlwaysTrue())
                for previous_file in previous_files:
                    overwrite.delete_data_file(previous_file)
                for data_file in _dataframe_to_data_files(
                    table_metadata=transaction.table_metadata,
                    write_uuid=overwrite.commit_uuid,
                    df=table,
                    io=iceberg.io,
                ):
                    overwrite.append_data_file(data_file)
        iceberg = self._get_catalog().load_table(self._identifier(schema))
        snapshot = iceberg.current_snapshot()
        if snapshot is None:
            raise ValueError("factory_projection_file_invalid")
        rows = self._rows(iceberg, snapshot.snapshot_id)
        if rows != expected:
            raise ValueError("factory_projection_file_invalid")
        return self._physical(iceberg, identity, schema, snapshot.snapshot_id, rows)

    def read_validated(
        self,
        identity: ProjectionIdentity,
        schema: ProjectionSchema,
        *,
        physical_sha256: str,
        row_count: int,
        iceberg_table: str | None = None,
        snapshot_id: int | None = None,
    ) -> PhysicalProjection:
        """Validate one pinned snapshot independently of the current table head."""
        if snapshot_id is None or not iceberg_table:
            raise ValueError("factory_projection_file_invalid")
        table = self._load(identity, schema)
        expected_identifier = f"{self._config.namespace}.{self._table_name(schema)}"
        if iceberg_table != expected_identifier:
            raise ValueError("factory_projection_identity_conflict")
        rows = self._rows(table, snapshot_id)
        physical = self._physical(table, identity, schema, snapshot_id, rows)
        if physical.row_count != row_count or physical.physical_sha256 != physical_sha256:
            raise ValueError("factory_projection_file_invalid")
        return physical

    def read_rows(
        self,
        identity: ProjectionIdentity,
        schema: ProjectionSchema,
        *,
        physical_sha256: str,
        row_count: int,
        iceberg_table: str | None = None,
        snapshot_id: int | None = None,
    ) -> list[dict[str, object]]:
        """Return logical rows only after pinned snapshot and fingerprint validation."""
        self.read_validated(
            identity,
            schema,
            physical_sha256=physical_sha256,
            row_count=row_count,
            iceberg_table=iceberg_table,
            snapshot_id=snapshot_id,
        )
        if snapshot_id is None:
            raise ValueError("factory_projection_file_invalid")
        return self._rows(self._load(identity, schema), snapshot_id)
