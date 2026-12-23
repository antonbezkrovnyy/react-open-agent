"""Iceberg source-set commits, pinned reads and crash recovery without external services."""

import copy
from pathlib import Path
import shutil
import tempfile
from uuid import UUID

import httpx
from pyiceberg.catalog import load_catalog
import pytest

from factory_projection_fixtures import all_types_envelope, origin_envelope, plan_for_test
from taxonomy_agent.services.factory_iceberg_bootstrap import FactoryLakeBootstrap
from taxonomy_agent.services.factory_iceberg_store import FactoryIcebergConfig, FactoryIcebergProjectionStore
from taxonomy_agent.services.factory_projection_schema import decode_row, module_schema, projection_row, rows_to_table
from taxonomy_agent.services.factory_projection_store import ProjectionIdentity

from test_factory_materialization import make_search, search


def make_iceberg_store(request):
    root = Path(tempfile.mkdtemp(prefix="factory-iceberg-"))
    request.addfinalizer(lambda: shutil.rmtree(root, ignore_errors=True))
    warehouse = root / "w"
    config = FactoryIcebergConfig(
        rest_uri="http://polaris.invalid/api/catalog",
        warehouse="factory",
        warehouse_uri=warehouse.as_posix(),
        credential="test:test",
        oauth2_server_uri="http://polaris.invalid/api/catalog/v1/oauth/tokens",
        s3_endpoint="http://seaweedfs.invalid:8333",
        s3_access_key_id="test",
        s3_secret_access_key="test",
    )
    catalog = load_catalog("factory-test", type="in-memory", warehouse=warehouse.as_posix())
    return FactoryIcebergProjectionStore(config, catalog=catalog), catalog


def origin_identity(envelope, snapshot, module, source_set_hash=None):
    return ProjectionIdentity(
        tenant_id=str(envelope.expected.core.tenant_id),
        factory_release=snapshot.version,
        module_content_hash=module.content_hash,
        source_set_hash=source_set_hash or envelope.content_hash,
    )


def test_iceberg_all_types_commit_reuse_partitioning_and_pinned_late_arrival(tmp_path, request):
    store, catalog = make_iceberg_store(request)
    first, snapshot = origin_envelope()
    module = next(item for item in snapshot.modules if item.name == "origin_v1")
    schema = module_schema(module)
    first_row = projection_row(first, module, schema)
    assert first_row is not None
    identity = origin_identity(first, snapshot, module)

    physical = store.write(identity, schema, rows_to_table(schema, [first_row]))

    assert physical.snapshot_id is not None
    assert physical.iceberg_table == f"factory.origin_v1__{schema.content_hash[:16]}"
    assert physical.row_count == 1 and physical.bytes > 0
    table = catalog.load_table(("factory", f"origin_v1__{schema.content_hash[:16]}"))
    assert len(table.metadata.snapshots) == 1
    partition_fields = table.spec().fields
    assert [table.schema().find_field(field.source_id).name for field in partition_fields] == [
        "tenant_id",
        "received_timestamp",
    ]
    repeated = store.write(identity, schema, rows_to_table(schema, [first_row]))
    assert repeated.snapshot_id == physical.snapshot_id
    assert len(table.metadata.snapshots) == 1

    second, _ = origin_envelope(record_id=UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"))
    second_row = projection_row(second, module, schema)
    assert second_row is not None
    late_identity = origin_identity(first, snapshot, module, source_set_hash="b" * 64)
    late = store.write(late_identity, schema, rows_to_table(schema, [first_row, second_row]))
    assert late.snapshot_id != physical.snapshot_id and late.row_count == 2
    table = catalog.load_table(("factory", f"origin_v1__{schema.content_hash[:16]}"))
    assert len(table.metadata.snapshots) == 2

    pinned = store.read_validated(
        identity,
        schema,
        physical_sha256=physical.physical_sha256,
        row_count=physical.row_count,
        iceberg_table=physical.iceberg_table,
        snapshot_id=physical.snapshot_id,
    )
    assert pinned.snapshot_id == physical.snapshot_id and pinned.row_count == 1
    late_rows = store.read_rows(
        late_identity,
        schema,
        physical_sha256=late.physical_sha256,
        row_count=late.row_count,
        iceberg_table=late.iceberg_table,
        snapshot_id=late.snapshot_id,
    )
    assert len(late_rows) == 2


def test_iceberg_every_field_type_roundtrip_and_snapshot_conflict(tmp_path, request):
    store, catalog = make_iceberg_store(request)
    envelope, snapshot, module = all_types_envelope()
    schema = module_schema(module)
    row = projection_row(envelope, module, schema)
    assert row is not None
    table = rows_to_table(schema, [row])
    identity = origin_identity(envelope, snapshot, module)

    physical = store.write(identity, schema, table)
    rows = store.read_rows(
        identity,
        schema,
        physical_sha256=physical.physical_sha256,
        row_count=1,
        iceberg_table=physical.iceberg_table,
        snapshot_id=physical.snapshot_id,
    )
    decoded = decode_row(rows[0], module)
    assert decoded["text"] == "example"
    assert decoded["signed"] == -42 and type(decoded["signed"]) is int
    assert decoded["ratio"] == 1.25 and type(decoded["ratio"]) is float
    assert decoded["flag"] is True
    assert decoded["address"] == "2001:db8::1"
    assert decoded["occurred"] == "2025-12-31T22:02:03Z"
    assert decoded["payload"] == {"nested": [1, False, None]}

    changed = {**row, "text": "conflicting logical content"}
    iceberg = catalog.load_table(("factory", f"all_types__{schema.content_hash[:16]}"))
    iceberg.overwrite(
        rows_to_table(schema, [changed]),
        snapshot_properties={"factory.source_set_hash": identity.source_set_hash},
    )
    with pytest.raises(ValueError, match="factory_projection_identity_conflict"):
        store.write(identity, schema, table)


def test_iceberg_snapshot_fingerprint_and_table_identity_are_enforced(tmp_path, request):
    store, _ = make_iceberg_store(request)
    envelope, snapshot = origin_envelope()
    module = next(item for item in snapshot.modules if item.name == "origin_v1")
    schema = module_schema(module)
    row = projection_row(envelope, module, schema)
    identity = origin_identity(envelope, snapshot, module)
    physical = store.write(identity, schema, rows_to_table(schema, [row]))

    with pytest.raises(ValueError, match="factory_projection_file_invalid"):
        store.read_validated(
            identity,
            schema,
            physical_sha256="0" * 64,
            row_count=1,
            iceberg_table=physical.iceberg_table,
            snapshot_id=physical.snapshot_id,
        )
    with pytest.raises(ValueError, match="factory_projection_identity_conflict"):
        store.read_validated(
            identity,
            schema,
            physical_sha256=physical.physical_sha256,
            row_count=1,
            iceberg_table="factory.other_table",
            snapshot_id=physical.snapshot_id,
        )


def test_existing_catalog_with_different_storage_config_is_rejected(request):
    store, _ = make_iceberg_store(request)
    bootstrap = FactoryLakeBootstrap(store._config)
    expected = bootstrap._catalog_payload()["catalog"]
    bootstrap.close()

    def matching(request: httpx.Request):
        return httpx.Response(200, json={"catalog": expected})

    bootstrap = FactoryLakeBootstrap(store._config, client=httpx.Client(transport=httpx.MockTransport(matching)))
    bootstrap._validate_existing_catalog()
    bootstrap.close()
    mismatched = copy.deepcopy(expected)
    mismatched["storageConfigInfo"]["endpoint"] = "http://unexpected-storage"

    def conflicting(request: httpx.Request):
        return httpx.Response(200, json={"catalog": mismatched})

    bootstrap = FactoryLakeBootstrap(store._config, client=httpx.Client(transport=httpx.MockTransport(conflicting)))
    with pytest.raises(ValueError, match="factory_iceberg_config_invalid"):
        bootstrap._validate_existing_catalog()
    bootstrap.close()


def test_rest_connection_failure_is_typed_and_never_ready(tmp_path, monkeypatch, request):
    envelope, snapshot = origin_envelope()
    configured_store, _ = make_iceberg_store(request)

    class UnavailableCatalog:
        def load_table(self, identifier):
            raise OSError("Polaris is unavailable")

    store = FactoryIcebergProjectionStore(configured_store._config)
    store._catalog = UnavailableCatalog()
    service, _, _, _ = make_search(tmp_path, monkeypatch, snapshot, [envelope], projection_store=store)

    failed = search(service, envelope, snapshot, "origin_v1", materialize="auto")

    assert failed.ok is False and failed.status == "materialization_failed"
    assert failed.records == []
    assert service._materialization.current_ready(plan_for_test(
        service._materialization,
        envelope,
        snapshot,
        "origin_v1",
    )) is None


def test_failed_commit_is_not_ready_and_retry_reuses_existing_snapshot(tmp_path, monkeypatch, request):
    envelope, snapshot = origin_envelope()
    store, catalog = make_iceberg_store(request)

    class CrashAfterCommit(FactoryIcebergProjectionStore):
        def __init__(self, config, *, catalog):
            super().__init__(config, catalog=catalog)
            self.committed = None

        def write(self, identity, schema, table, *, replace_invalid=False):
            self.committed = super().write(identity, schema, table, replace_invalid=replace_invalid)
            raise RuntimeError("intentional post-commit crash")

    crashing = CrashAfterCommit(store._config, catalog=catalog)
    service, _, _, _ = make_search(tmp_path, monkeypatch, snapshot, [envelope], projection_store=crashing)
    failed = search(service, envelope, snapshot, "origin_v1", materialize="auto")
    assert failed.ok is False and failed.status == "materialization_failed"
    assert crashing.committed is not None
    table = catalog.load_table(("factory", f"origin_v1__{crashing.committed.iceberg_table.split('__')[-1]}"))
    assert len(table.metadata.snapshots) == 1
    assert service._materialization.current_ready(plan_for_test(
        service._materialization,
        envelope,
        snapshot,
        "origin_v1",
    )) is None

    recovered_store = FactoryIcebergProjectionStore(store._config, catalog=catalog)
    service._materialization._projections = recovered_store
    service._reader.store = recovered_store
    recovered = search(service, envelope, snapshot, "origin_v1", materialize="auto")
    assert recovered.ok and recovered.status == "ready"
    assert recovered.physical_sha256 == crashing.committed.physical_sha256
    assert len(table.metadata.snapshots) == 1
    ready = service._materialization.current_ready(plan_for_test(
        service._materialization,
        envelope,
        snapshot,
        "origin_v1",
    ))
    assert ready is not None and ready.snapshot_id == crashing.committed.snapshot_id
