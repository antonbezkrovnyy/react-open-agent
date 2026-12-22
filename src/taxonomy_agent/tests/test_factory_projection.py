"""Registry-derived Arrow schema and physical Parquet generation tests."""

from datetime import datetime, timezone
import json

import pytest

from taxonomy_agent.services.factory_projection_schema import (
    decode_row,
    module_schema,
    projection_row,
    rows_to_table,
    validate_filters,
    validate_range,
)
from taxonomy_agent.services.factory_projection_store import (
    FactoryProjectionStore,
    ProjectionIdentity,
    tenant_path_hash,
)

from factory_projection_fixtures import all_types_envelope, origin_envelope, prefixed_path


def test_all_types_arrow_parquet_roundtrip_and_corruption_rejection(tmp_path):
    envelope, snapshot, module = all_types_envelope()
    schema = module_schema(module)
    row = projection_row(envelope, module, schema)
    assert row is not None
    table = rows_to_table(schema, [row])
    identity = ProjectionIdentity(
        tenant_id=str(envelope.expected.core.tenant_id),
        factory_release=snapshot.version,
        module_content_hash=module.content_hash,
        source_set_hash=envelope.content_hash,
    )
    store = FactoryProjectionStore(tmp_path)

    physical = store.write(identity, schema, table)

    assert physical.row_count == 1 and physical.bytes > 0
    assert len(physical.physical_sha256) == 64
    path = prefixed_path(
        tmp_path
        / "projections"
        / tenant_path_hash("tenant-a")
        / str(snapshot.version)
        / module.content_hash
        / f"{envelope.content_hash}.parquet"
    )
    assert path.exists()
    assert not list(path.parent.glob("*.tmp"))
    assert "tenant-a" not in str(path)
    assert "opaque" not in str(path)
    persisted = store.read_validated(
        identity,
        schema,
        physical_sha256=physical.physical_sha256,
        row_count=1,
    )
    assert persisted == physical
    rows = store.read_rows(identity, schema, physical_sha256=physical.physical_sha256, row_count=1)
    decoded = decode_row(rows[0], module)
    assert decoded["text"] == "example"
    assert decoded["signed"] == -42
    assert decoded["ratio"] == 1.25
    assert decoded["flag"] is True
    assert decoded["address"] == "2001:db8::1"
    assert decoded["payload"] == {"nested": [1, False, None]}
    assert decoded["occurred"] == "2025-12-31T22:02:03Z"
    assert decoded["received_timestamp"] == "2026-01-02T00:00:00Z"
    assert decoded["event_timestamp"] == "2025-12-31T22:02:03Z"

    repeated = store.write(identity, schema, table)
    assert repeated.row_count == physical.row_count
    assert repeated.physical_sha256 == physical.physical_sha256
    with path.open("ab") as stream:
        stream.write(b"corrupt")
    with pytest.raises(ValueError, match="factory_projection_file_invalid"):
        store.read_validated(identity, schema, physical_sha256=physical.physical_sha256, row_count=1)


def test_valid_parquet_with_different_logical_rows_is_never_overwritten(tmp_path):
    envelope, snapshot = origin_envelope()
    module = next(item for item in snapshot.modules if item.name == "origin_v1")
    schema = module_schema(module)
    original = projection_row(envelope, module, schema)
    assert original is not None
    changed = {**original, "origin_fqdn": "different.example.com"}
    identity = ProjectionIdentity(
        tenant_id="tenant-a",
        factory_release=snapshot.version,
        module_content_hash=module.content_hash,
        source_set_hash=envelope.content_hash,
    )
    store = FactoryProjectionStore(tmp_path)
    physical = store.write(identity, schema, rows_to_table(schema, [original]))

    with pytest.raises(ValueError, match="factory_projection_identity_conflict"):
        store.write(identity, schema, rows_to_table(schema, [changed]), replace_invalid=True)

    persisted = store.read_rows(
        identity,
        schema,
        physical_sha256=physical.physical_sha256,
        row_count=1,
    )
    assert persisted == [original]


def test_naive_clickhouse_datetimes_are_decoded_as_explicit_utc():
    _, _, module = all_types_envelope()

    class NaiveDateTimeProbe(datetime):
        def astimezone(self, tz=None):
            if self.tzinfo is None:
                raise AssertionError("naive ClickHouse datetime was converted through the host timezone")
            return super().astimezone(tz)

    decoded = decode_row({
        "record_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        "tenant_id": "tenant-a",
        "received_timestamp": NaiveDateTimeProbe(2026, 1, 2, 3, 4, 5),
        "event_timestamp": None,
        "occurred": NaiveDateTimeProbe(2025, 12, 31, 22, 2, 3),
    }, module)

    assert decoded["received_timestamp"] == "2026-01-02T03:04:05Z"
    assert decoded["event_timestamp"] is None
    assert decoded["occurred"] == "2025-12-31T22:02:03Z"


def test_origin_and_backup_use_the_same_generic_projection_code(tmp_path):
    envelope, snapshot = origin_envelope(include_backup=True)
    origin = next(item for item in snapshot.modules if item.name == "origin_v1")
    backup = next(item for item in snapshot.modules if item.name == "backup")
    store = FactoryProjectionStore(tmp_path)

    for index, module in enumerate((origin, backup)):
        schema = module_schema(module)
        row = projection_row(envelope, module, schema)
        assert row is not None
        table = rows_to_table(schema, [row])
        identity = ProjectionIdentity(
            tenant_id="tenant-a",
            factory_release=snapshot.version,
            module_content_hash=module.content_hash,
            source_set_hash=("a" if index == 0 else "b") * 64,
        )
        physical = store.write(identity, schema, table)
        assert physical.row_count == 1
        rows = store.read_rows(identity, schema, physical_sha256=physical.physical_sha256, row_count=1)
        assert rows[0]["record_id"] == str(envelope.expected.core.record_id)
        assert rows[0]["tenant_id"] == "tenant-a"
        assert rows[0]["event_timestamp"] is None


def test_range_and_declared_filter_validation():
    _, _, module = all_types_envelope()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    before = datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert validate_range(start, before) == (start, before)
    with pytest.raises(ValueError, match="factory_projection_range_invalid"):
        validate_range(start, start)
    with pytest.raises(ValueError, match="factory_projection_range_invalid"):
        validate_range(start, datetime(2026, 2, 2, tzinfo=timezone.utc))
    with pytest.raises(ValueError, match="factory_projection_range_invalid"):
        validate_range(start.replace(tzinfo=None), before)

    filters = validate_filters(module, {
        "signed": -42,
        "ratio": 1,
        "address": "2001:0db8:0:0:0:0:0:1",
        "payload": {"nested": [1, False, None]},
    })
    assert [item.name for item in filters] == ["address", "payload", "ratio", "signed"]
    assert filters[0].value == "2001:db8::1"
    assert filters[1].value == json.dumps({"nested": [1, False, None]}, sort_keys=True, separators=(",", ":"))
    assert filters[2].value == 1.0
    with pytest.raises(ValueError, match="factory_projection_filter_invalid"):
        validate_filters(module, {"missing": 1})
    with pytest.raises(ValueError, match="factory_projection_filter_invalid"):
        validate_filters(module, {"flag": 1})
    with pytest.raises(ValueError, match="factory_projection_filter_invalid"):
        validate_filters(module, {"signed": True})
    with pytest.raises(ValueError, match="factory_projection_filter_invalid"):
        validate_filters(module, {"occurred": "2026-01-01T00:00:00"})


def test_deleted_and_partial_files_are_not_accepted(tmp_path):
    envelope, snapshot, module = all_types_envelope()
    schema = module_schema(module)
    table = rows_to_table(schema, [projection_row(envelope, module, schema)])
    identity = ProjectionIdentity(
        tenant_id="tenant-a",
        factory_release=snapshot.version,
        module_content_hash=module.content_hash,
        source_set_hash=envelope.content_hash,
    )
    store = FactoryProjectionStore(tmp_path)
    physical = store.write(identity, schema, table)
    path = prefixed_path(
        tmp_path
        / "projections"
        / tenant_path_hash("tenant-a")
        / str(snapshot.version)
        / module.content_hash
        / f"{envelope.content_hash}.parquet"
    )
    path.with_suffix(".partial.tmp").write_bytes(b"partial")
    assert store.read_validated(
        identity,
        schema,
        physical_sha256=physical.physical_sha256,
        row_count=1,
    ) == physical
    path.unlink()
    with pytest.raises(ValueError, match="factory_projection_file_invalid"):
        store.read_validated(identity, schema, physical_sha256=physical.physical_sha256, row_count=1)


def test_schema_mismatch_and_malformed_identity_are_rejected(tmp_path):
    envelope, snapshot, module = all_types_envelope()
    schema = module_schema(module)
    table = rows_to_table(schema, [projection_row(envelope, module, schema)])
    identity = ProjectionIdentity(
        tenant_id="tenant-a",
        factory_release=snapshot.version,
        module_content_hash=module.content_hash,
        source_set_hash=envelope.content_hash,
    )
    store = FactoryProjectionStore(tmp_path)
    physical = store.write(identity, schema, table)

    _, other_snapshot = origin_envelope()
    other_module = next(item for item in other_snapshot.modules if item.name == "origin_v1")
    other_schema = module_schema(other_module)
    with pytest.raises(ValueError, match="factory_projection_schema_mismatch"):
        store.read_validated(identity, other_schema, physical_sha256=physical.physical_sha256, row_count=1)

    malformed = ProjectionIdentity(
        tenant_id="tenant-a",
        factory_release=snapshot.version,
        module_content_hash=module.content_hash,
        source_set_hash="not-a-64-hex-hash",
    )
    with pytest.raises(ValueError, match="factory_projection_identity_conflict"):
        store.write(malformed, schema, table)
