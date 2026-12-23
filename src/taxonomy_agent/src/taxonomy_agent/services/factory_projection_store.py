"""Immutable lazy-Parquet generation writes and independent physical validation."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

from taxonomy_agent.services.factory_projection_schema import ProjectionSchema


_SAFE_ID = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class ProjectionIdentity:
    tenant_id: str
    factory_release: int
    module_content_hash: str
    source_set_hash: str


@dataclass(frozen=True)
class PhysicalProjection:
    file_id: str
    physical_sha256: str
    bytes: int
    row_count: int
    min_received: str | None
    max_received: str | None
    iceberg_table: str | None = None
    snapshot_id: int | None = None


def tenant_path_hash(tenant_id: str) -> str:
    """Hide raw tenant identity from physical paths while retaining deterministic placement."""
    return hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()


class FactoryProjectionStore:
    """Write one Parquet generation per source set below the existing Factory archive volume."""

    kind = "parquet"

    def __init__(self, archive_root: str | Path):
        root = Path(archive_root) / "projections"
        if os.name == "nt":
            absolute = str(root.resolve())
            root = Path(absolute) if absolute.startswith("\\\\?\\") else Path(f"\\\\?\\{absolute}")
        self._root = root

    def _path(self, identity: ProjectionIdentity) -> Path:
        for value in (identity.module_content_hash, identity.source_set_hash):
            if _SAFE_ID.fullmatch(value) is None:
                raise ValueError("factory_projection_identity_conflict")
        return (
            self._root
            / tenant_path_hash(identity.tenant_id)
            / str(identity.factory_release)
            / identity.module_content_hash
            / f"{identity.source_set_hash}.parquet"
        )

    @staticmethod
    def clickhouse_relative_path(identity: ProjectionIdentity) -> str:
        """Return the exact user_files-relative path, never a bucket glob or user-provided path."""
        return (
            f"factory/projections/{tenant_path_hash(identity.tenant_id)}/{identity.factory_release}/"
            f"{identity.module_content_hash}/{identity.source_set_hash}.parquet"
        )

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _metadata_value(metadata: dict, name: str) -> str | None:
        value = metadata.get(name.encode("utf-8"))
        return value.decode("utf-8") if isinstance(value, bytes) else value

    @staticmethod
    def _validate_schema(actual: pa.Schema, expected: ProjectionSchema) -> None:
        if actual.names != expected.arrow.names:
            raise ValueError("factory_projection_schema_mismatch")
        if any(actual.field(name).type != expected.arrow.field(name).type for name in actual.names):
            raise ValueError("factory_projection_schema_mismatch")
        metadata = actual.metadata or {}
        if FactoryProjectionStore._metadata_value(metadata, "factory.schema.content_hash") != expected.content_hash:
            raise ValueError("factory_projection_schema_mismatch")
        expected_module_hash = FactoryProjectionStore._metadata_value(
            expected.arrow.metadata,
            "factory.module.content_hash",
        )
        if FactoryProjectionStore._metadata_value(metadata, "factory.module.content_hash") != expected_module_hash:
            raise ValueError("factory_projection_schema_mismatch")

    def _read_validated_path(
        self,
        path: Path,
        schema: ProjectionSchema,
        *,
        expected_rows: int | None = None,
        expected_sha256: str | None = None,
    ) -> PhysicalProjection:
        try:
            if expected_sha256 is not None and self._sha256(path) != expected_sha256:
                raise ValueError("factory_projection_file_invalid")
            parquet = pq.ParquetFile(path)
            self._validate_schema(parquet.schema_arrow, schema)
            row_count = parquet.metadata.num_rows
            if expected_rows is not None and row_count != expected_rows:
                raise ValueError("factory_projection_file_invalid")
            rows = parquet.read().to_pylist()
            if len(rows) != row_count:
                raise ValueError("factory_projection_file_invalid")
            received = [row["received_timestamp"] for row in rows]
            return PhysicalProjection(
                file_id=path.stem,
                physical_sha256=self._sha256(path),
                bytes=path.stat().st_size,
                row_count=row_count,
                min_received=min(received).isoformat() if received else None,
                max_received=max(received).isoformat() if received else None,
            )
        except ValueError:
            raise
        except Exception as error:
            raise ValueError("factory_projection_file_invalid") from error

    def write(
        self,
        identity: ProjectionIdentity,
        schema: ProjectionSchema,
        table: pa.Table,
        *,
        replace_invalid: bool = False,
    ) -> PhysicalProjection:
        """Validate a same-directory temp file, atomically rename it, then independently read it back."""
        target = self._path(identity)
        if target.exists():
            try:
                existing = self._read_validated_path(target, schema, expected_rows=table.num_rows)
                existing_rows = pq.read_table(target).to_pylist()
            except (ValueError, OSError):
                if not replace_invalid:
                    raise ValueError("factory_projection_file_invalid")
            else:
                if existing_rows == table.to_pylist():
                    return existing
                raise ValueError("factory_projection_identity_conflict")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.parent / f".{identity.source_set_hash}.{uuid4().hex}.tmp"
        try:
            pq.write_table(table, temporary, compression="zstd", version="2.6")
            with temporary.open("rb+") as stream:
                os.fsync(stream.fileno())
            candidate = self._read_validated_path(temporary, schema, expected_rows=table.num_rows)
            if pq.read_table(temporary).to_pylist() != table.to_pylist():
                raise ValueError("factory_projection_file_invalid")
            os.replace(temporary, target)
            persisted = self._read_validated_path(target, schema, expected_rows=table.num_rows)
            if persisted.physical_sha256 != candidate.physical_sha256:
                raise ValueError("factory_projection_file_invalid")
            return persisted
        finally:
            temporary.unlink(missing_ok=True)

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
        """Accept only exact ready files whose physical and logical read-back matches the catalog."""
        if iceberg_table is not None or snapshot_id is not None:
            raise ValueError("factory_projection_identity_conflict")
        return self._read_validated_path(
            self._path(identity),
            schema,
            expected_rows=row_count,
            expected_sha256=physical_sha256,
        )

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
        """Read logical rows only after full ready-file validation."""
        path = self._path(identity)
        self.read_validated(
            identity,
            schema,
            physical_sha256=physical_sha256,
            row_count=row_count,
            iceberg_table=iceberg_table,
            snapshot_id=snapshot_id,
        )
        return pq.read_table(path).to_pylist()
