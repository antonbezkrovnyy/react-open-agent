"""Registry-derived Arrow schemas and typed Factory module projection rows."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import pyarrow as pa

from parser_agent.domain.models.primitives import canonical_hash
from taxonomy_agent.domain.models.factory import (
    FactoryArchiveEnvelope,
    FactoryModuleDefinition,
    FactoryModuleField,
)


COMMON_SCHEMA_VERSION = 1
COMMON_FIELD_TYPES = {
    "record_id": "uuid_string",
    "tenant_id": "string",
    "received_timestamp": "timestamp",
    "event_timestamp": "timestamp_nullable",
}


@dataclass(frozen=True)
class ProjectionSchema:
    arrow: pa.Schema
    content_hash: str
    field_types: dict[str, str]


@dataclass(frozen=True)
class ProjectionFilter:
    name: str
    value: object
    clickhouse_type: str


def _arrow_type(field_type: str) -> pa.DataType:
    return {
        "string": pa.string(),
        "integer": pa.int64(),
        "number": pa.float64(),
        "boolean": pa.bool_(),
        "ip": pa.string(),
        "timestamp": pa.timestamp("us", tz="UTC"),
        "json": pa.string(),
    }[field_type]


def module_schema(module: FactoryModuleDefinition) -> ProjectionSchema:
    """Derive one exact Arrow schema from the module, never from a sample or per-module code."""
    fields = [
        pa.field("record_id", pa.string(), nullable=False),
        pa.field("tenant_id", pa.string(), nullable=False),
        pa.field("received_timestamp", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("event_timestamp", pa.timestamp("us", tz="UTC"), nullable=True),
    ]
    field_types: dict[str, str] = {}
    metadata = {
        "factory.schema.version": str(COMMON_SCHEMA_VERSION),
        "factory.module.name": module.name,
        "factory.module.content_hash": module.content_hash,
        "factory.common.fields": json.dumps(COMMON_FIELD_TYPES, sort_keys=True, separators=(",", ":")),
    }
    for field in sorted(module.fields, key=lambda item: item.name):
        fields.append(pa.field(field.name, _arrow_type(field.type), nullable=True))
        field_types[field.name] = field.type
        metadata[f"factory.field.{field.name}.type"] = field.type
    descriptor = {
        "schema_version": COMMON_SCHEMA_VERSION,
        "module_content_hash": module.content_hash,
        "common": COMMON_FIELD_TYPES,
        "fields": [
            {
                "name": field.name,
                "type": field.type,
                "arrow": str(_arrow_type(field.type)),
                "nullable": True,
            }
            for field in sorted(module.fields, key=lambda item: item.name)
        ],
        "metadata": metadata,
    }
    content_hash = canonical_hash(descriptor)
    metadata["factory.schema.content_hash"] = content_hash
    return ProjectionSchema(
        arrow=pa.schema(fields, metadata=metadata),
        content_hash=content_hash,
        field_types=field_types,
    )


def _timestamp(value: object, *, field: str) -> datetime:
    if isinstance(value, str):
        converted = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, datetime):
        converted = value
    else:
        raise ValueError(f"factory_projection_filter_invalid:{field}")
    if converted.tzinfo is None:
        raise ValueError(f"factory_projection_filter_invalid:{field}")
    return converted.astimezone(timezone.utc)


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def projection_row(
    envelope: FactoryArchiveEnvelope,
    module: FactoryModuleDefinition,
    schema: ProjectionSchema,
) -> dict[str, object] | None:
    """Project one archived FactoryResult after the planner's deterministic replay validation."""
    applied = next(
        (
            item
            for item in envelope.expected.applied_modules
            if item.name == module.name and item.content_hash == module.content_hash
        ),
        None,
    )
    if applied is None:
        return None
    core = envelope.expected.core
    row: dict[str, object] = {
        "record_id": str(core.record_id),
        "tenant_id": str(core.tenant_id),
        "received_timestamp": core.received_timestamp.astimezone(timezone.utc),
        "event_timestamp": None if core.event_timestamp is None else core.event_timestamp.astimezone(timezone.utc),
    }
    for field in sorted(module.fields, key=lambda item: item.name):
        value = applied.values[field.name]
        if field.type == "timestamp":
            row[field.name] = _timestamp(value, field=field.name)
        elif field.type == "json":
            row[field.name] = _json(value)
        elif field.type == "ip":
            row[field.name] = str(ipaddress.ip_address(str(value)))
        elif field.type == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"factory_projection_schema_mismatch:{field.name}")
            row[field.name] = float(value)
        elif field.type == "integer":
            if type(value) is not int:
                raise ValueError(f"factory_projection_schema_mismatch:{field.name}")
            row[field.name] = value
        elif field.type == "boolean":
            if type(value) is not bool:
                raise ValueError(f"factory_projection_schema_mismatch:{field.name}")
            row[field.name] = value
        else:
            row[field.name] = str(value)
    return row


def rows_to_table(schema: ProjectionSchema, rows: list[dict[str, object]]) -> pa.Table:
    """Build deterministic ordered rows under the registry-derived schema."""
    ordered = sorted(rows, key=lambda row: (row["received_timestamp"], row["record_id"]))
    return pa.Table.from_pylist(ordered, schema=schema.arrow)


def validate_range(received_start: datetime, received_before: datetime) -> tuple[datetime, datetime]:
    """Validate the bounded half-open received-time window and normalize it to UTC."""
    if received_start.tzinfo is None or received_before.tzinfo is None:
        raise ValueError("factory_projection_range_invalid")
    start = received_start.astimezone(timezone.utc)
    before = received_before.astimezone(timezone.utc)
    if before <= start or before - start > timedelta(days=31):
        raise ValueError("factory_projection_range_invalid")
    return start, before


def validate_filters(module: FactoryModuleDefinition, filters: dict[str, object]) -> list[ProjectionFilter]:
    """Allow only a small exact set of declared-field equality predicates."""
    if len(filters) > 4:
        raise ValueError("factory_projection_filter_invalid:too_many")
    declared = {field.name: field for field in module.fields}
    result = []
    for name in sorted(filters):
        field = declared.get(name)
        if field is None:
            raise ValueError(f"factory_projection_filter_invalid:{name}")
        result.append(ProjectionFilter(name, _filter_value(field, filters[name]), _clickhouse_type(field)))
    return result


def _clickhouse_type(field: FactoryModuleField) -> str:
    return {
        "string": "String",
        "integer": "Int64",
        "number": "Float64",
        "boolean": "Bool",
        "ip": "String",
        "timestamp": "DateTime64(6)",
        "json": "String",
    }[field.type]


def _filter_value(field: FactoryModuleField, value: object) -> object:
    if field.type == "timestamp":
        return _timestamp(value, field=field.name)
    if field.type == "json":
        return _json(value)
    if field.type == "integer" and type(value) is not int:
        raise ValueError(f"factory_projection_filter_invalid:{field.name}")
    if field.type == "boolean" and type(value) is not bool:
        raise ValueError(f"factory_projection_filter_invalid:{field.name}")
    if field.type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"factory_projection_filter_invalid:{field.name}")
        return float(value)
    if field.type == "ip":
        try:
            return str(ipaddress.ip_address(str(value)))
        except ValueError as error:
            raise ValueError(f"factory_projection_filter_invalid:{field.name}") from error
    if field.type == "string" and not isinstance(value, str):
        raise ValueError(f"factory_projection_filter_invalid:{field.name}")
    return value


def _utc_isoformat(value: datetime) -> str:
    """Treat naive driver values as UTC instead of implicitly using the host timezone."""
    aware = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return aware.isoformat().replace("+00:00", "Z")


def decode_row(row: dict[str, object], module: FactoryModuleDefinition) -> dict[str, object]:
    """Convert ClickHouse row values into the typed public module-search representation."""
    decoded = dict(row)
    for key in ("record_id", "tenant_id"):
        decoded[key] = str(decoded[key])
    for key in ("received_timestamp", "event_timestamp"):
        value = decoded[key]
        if isinstance(value, datetime):
            decoded[key] = _utc_isoformat(value)
    for field in module.fields:
        if field.name not in decoded:
            continue
        value = decoded[field.name]
        if field.type == "timestamp" and isinstance(value, datetime):
            decoded[field.name] = _utc_isoformat(value)
        elif field.type == "json" and isinstance(value, str):
            decoded[field.name] = json.loads(value)
    return decoded
