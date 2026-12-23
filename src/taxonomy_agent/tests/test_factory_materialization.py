"""Materialization catalog, lazy generation and typed search behavior."""

from concurrent.futures import ThreadPoolExecutor
import time
from uuid import UUID

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from factory_projection_fixtures import all_types_envelope, origin_envelope, prefixed_path
from taxonomy_agent.config import ApiSettings
from taxonomy_agent.entrypoints.api import create_app
from taxonomy_agent.services.factory_archive import FactoryArchiveStore
from taxonomy_agent.services.factory_materialization import FactoryMaterializationService
from taxonomy_agent.services.factory_projection_schema import decode_row, validate_filters
from taxonomy_agent.services.factory_projection_search import FactoryModuleSearchService
from taxonomy_agent.services.factory_projection_store import FactoryProjectionStore, tenant_path_hash
from taxonomy_agent.storage.db import engine, ensure_schema
from taxonomy_agent.storage.factory_materializations import get_generation, upsert_generation
from taxonomy_agent.storage.models import TaxonomyFactoryMaterializationRecord
from sqlalchemy import select


class StubFactory:
    def __init__(self, snapshot):
        self.snapshot = snapshot

    def load_release(self, version):
        return self.snapshot if version == self.snapshot.version else None

    def status(self):
        return {
            "ok": True,
            "mode": "factory",
            "release": self.snapshot.version,
            "content_hash": self.snapshot.content_hash,
        }


class StoreReader:
    def __init__(self, store):
        self.store = store
        self.calls = 0

    def read(self, plan, file, filters, limit, record_id=None):
        self.calls += 1
        rows = self.store.read_rows(
            plan.identity,
            plan.schema,
            physical_sha256=file.physical_sha256,
            row_count=file.row_count,
            iceberg_table=file.iceberg_table or None,
            snapshot_id=file.snapshot_id,
        )
        predicates = validate_filters(plan.module, filters)
        filtered = []
        for row in rows:
            if row["tenant_id"] != plan.tenant_id:
                continue
            if record_id is not None and row["record_id"] != str(record_id):
                continue
            if not (plan.received_start <= row["received_timestamp"] < plan.received_before):
                continue
            if any(row[item.name] != item.value for item in predicates):
                continue
            filtered.append(decode_row(row, plan.module))
        return filtered[:limit]

    def close(self):
        return None


def make_search(tmp_path, monkeypatch, snapshot, envelopes, projection_store=None):
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{tmp_path / 'materialization.db'}")
    ensure_schema()
    archive = FactoryArchiveStore(tmp_path / "archive")
    for envelope in envelopes:
        archive.put(envelope)
    projections = projection_store or FactoryProjectionStore(tmp_path / "archive")
    materialization = FactoryMaterializationService(StubFactory(snapshot), archive, projections)
    reader = StoreReader(projections)
    return FactoryModuleSearchService(materialization, reader), archive, projections, reader


def search(service, envelope, snapshot, module_name, *, materialize="never", filters=None, limit=100):
    core = envelope.expected.core
    return service.search(
        tenant_id=core.tenant_id,
        module_name=module_name,
        factory_release=snapshot.version,
        received_start=core.received_timestamp.replace(hour=0, minute=0, second=0, microsecond=0),
        received_before=core.received_timestamp.replace(hour=23, minute=59, second=59, microsecond=999999),
        materialize=materialize,
        filters=filters or {},
        limit=limit,
    )


def projection_path(tmp_path, plan):
    return prefixed_path(
        tmp_path
        / "archive"
        / "projections"
        / tenant_path_hash(plan.tenant_id)
        / str(plan.factory_release)
        / plan.module.content_hash
        / f"{plan.source_set_hash}.parquet"
    )


def test_cold_auto_warm_never_late_arrivals_and_cross_tenant_denial(tmp_path, monkeypatch):
    first, snapshot = origin_envelope()
    service, archive, _, reader = make_search(tmp_path, monkeypatch, snapshot, [first])
    original_archive = archive.content_hashes()

    missing = search(service, first, snapshot, "origin_v1")
    assert missing.ok is False and missing.status == "materialization_required"
    assert reader.calls == 0
    assert archive.content_hashes() == original_archive
    with Session(engine()) as session:
        assert session.scalars(select(TaxonomyFactoryMaterializationRecord)).all() == []

    cold = search(service, first, snapshot, "origin_v1", materialize="auto")
    assert cold.ok and cold.status == "ready" and cold.materialized
    assert cold.source_row_count == 1
    assert cold.records[0]["origin_fqdn"] == "edge.example.com"
    assert cold.records[0]["origin_ip"] == "192.0.2.10"
    assert cold.records[0]["tenant_id"] == "tenant-a"
    assert "factory/projections" not in cold.model_dump_json()
    assert archive.content_hashes() == original_archive

    warm = search(service, first, snapshot, "origin_v1")
    assert warm.ok and not warm.materialized
    assert warm.records == cold.records
    assert warm.physical_sha256 == cold.physical_sha256

    denied = search(service, first, snapshot, "origin_v1", filters={"origin_ip": "192.0.2.10"})
    assert denied.ok and len(denied.records) == 1
    wrong_tenant = service.search(
        tenant_id="tenant-b",
        module_name="origin_v1",
        factory_release=snapshot.version,
        received_start=first.expected.core.received_timestamp,
        received_before=first.expected.core.received_timestamp.replace(hour=23),
        materialize="auto",
        filters={},
        limit=100,
    )
    assert wrong_tenant.ok and wrong_tenant.status == "empty"
    assert wrong_tenant.records == [] and wrong_tenant.source_row_count == 0

    second, _ = origin_envelope(record_id=UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"))
    archive.put(second)
    stale = search(service, second, snapshot, "origin_v1")
    assert stale.ok is False and stale.status == "materialization_required"
    expanded = search(service, second, snapshot, "origin_v1", materialize="auto")
    assert expanded.ok and expanded.source_row_count == 2
    assert expanded.source_set_hash != cold.source_set_hash
    assert expanded.generation_id != cold.generation_id
    assert len(expanded.records) == 2


def test_module_search_http_contract_and_error_response(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope()
    service, _, _, _ = make_search(tmp_path, monkeypatch, snapshot, [envelope])
    payload = {
        "tenant_id": "tenant-a",
        "module_name": "origin_v1",
        "factory_release": snapshot.version,
        "received_start": "2026-01-02T00:00:00Z",
        "received_before": "2026-01-03T00:00:00Z",
        "materialize": "never",
        "filters": {"origin_ip": "192.0.2.10"},
        "limit": 10,
    }
    with TestClient(create_app(
        ApiSettings(mode="factory"),
        taxonomy_service=StubFactory(snapshot),
        factory_module_search_service=service,
    )) as client:
        missing = client.post(
            "/v1/factory/modules/search",
            json=payload,
            headers={"X-Runtime-Run-Id": "a" * 32},
        )
        cold = client.post(
            "/v1/factory/modules/search",
            json={**payload, "materialize": "auto"},
        )
        invalid = client.post(
            "/v1/factory/modules/search",
            json={**payload, "filters": {"missing": 1}},
        )

    assert missing.status_code == 200 and missing.json()["status"] == "materialization_required"
    assert missing.json()["runtime_run_id"] == "a" * 32
    assert cold.status_code == 200 and cold.json()["status"] == "ready", cold.text
    assert cold.json()["materialized"] is True
    assert cold.json()["records"][0]["origin_fqdn"] == "edge.example.com"
    assert invalid.status_code == 200
    assert invalid.json()["error"] == "factory_projection_filter_invalid:missing"


def test_archived_expected_result_must_match_deterministic_replay(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope()
    applied = envelope.expected.applied_modules
    origin = next(item for item in applied if item.name == "origin_v1")
    forged_origin = origin.model_copy(update={
        "values": {**origin.values, "origin_fqdn": "forged.example.com"},
    })
    forged = envelope.model_copy(update={
        "expected": envelope.expected.model_copy(update={
            "applied_modules": [forged_origin if item.name == "origin_v1" else item for item in applied],
        }),
    }).identified()
    service, _, _, reader = make_search(tmp_path, monkeypatch, snapshot, [forged])

    with pytest.raises(ValueError, match="factory_expected_result_mismatch"):
        search(service, forged, snapshot, "origin_v1", materialize="auto")

    assert reader.calls == 0
    with Session(engine()) as session:
        assert session.scalars(select(TaxonomyFactoryMaterializationRecord)).all() == []


def test_corrupt_archive_fails_instead_of_producing_incomplete_coverage(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope()
    service, archive, _, reader = make_search(tmp_path, monkeypatch, snapshot, [envelope])
    path = tmp_path / "archive" / f"{envelope.content_hash}.json.gz"
    path.write_bytes(b"not-a-gzip-archive")

    with pytest.raises(ValueError, match="factory_archive_corrupt"):
        search(service, envelope, snapshot, "origin_v1", materialize="auto")

    assert reader.calls == 0
    assert archive.content_hashes() == [envelope.content_hash]
    with Session(engine()) as session:
        assert session.scalars(select(TaxonomyFactoryMaterializationRecord)).all() == []


def test_concurrent_generation_has_one_writer_and_one_ready_file(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope()
    service, _, _, _ = make_search(tmp_path, monkeypatch, snapshot, [envelope])

    class CountingStore(FactoryProjectionStore):
        def __init__(self, root):
            super().__init__(root)
            self.writes = 0

        def write(self, identity, schema, table, *, replace_invalid=False):
            self.writes += 1
            time.sleep(0.05)
            return super().write(identity, schema, table, replace_invalid=replace_invalid)

    store = CountingStore(tmp_path / "archive")
    service._materialization._projections = store
    service._reader.store = store
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(
            lambda _: search(service, envelope, snapshot, "origin_v1", materialize="auto"),
            range(4),
        ))

    assert all(result.ok for result in results)
    assert store.writes == 1
    assert len({result.source_set_hash for result in results}) == 1
    plan = service._materialization.plan(
        tenant_id="tenant-a",
        module_name="origin_v1",
        factory_release=snapshot.version,
        received_start=envelope.expected.core.received_timestamp.replace(hour=0, minute=0, second=0, microsecond=0),
        received_before=envelope.expected.core.received_timestamp.replace(hour=23, minute=59, second=59, microsecond=999999),
    )
    assert projection_path(tmp_path, plan).exists()
    with Session(engine()) as session:
        assert len(session.scalars(select(TaxonomyFactoryMaterializationRecord)).all()) == 1


def test_deleted_changed_and_partial_files_are_stale_and_rebuilt(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope()
    service, _, _, reader = make_search(tmp_path, monkeypatch, snapshot, [envelope])
    search(service, envelope, snapshot, "origin_v1", materialize="auto")
    plan = service._materialization.plan(
        tenant_id="tenant-a",
        module_name="origin_v1",
        factory_release=snapshot.version,
        received_start=envelope.expected.core.received_timestamp.replace(hour=0, minute=0, second=0, microsecond=0),
        received_before=envelope.expected.core.received_timestamp.replace(hour=23, minute=59, second=59, microsecond=999999),
    )
    path = projection_path(tmp_path, plan)
    path.unlink()

    missing = search(service, envelope, snapshot, "origin_v1")
    assert missing.ok is False and missing.status == "stale"
    assert missing.errors == ["materialization_stale"]
    assert service._materialization.current_state(plan) == "ready"
    rebuilt = search(service, envelope, snapshot, "origin_v1", materialize="auto")
    assert rebuilt.ok and rebuilt.materialized and path.exists()

    with path.open("ab") as stream:
        stream.write(b"corrupt footer")
    corrupt = search(service, envelope, snapshot, "origin_v1")
    assert corrupt.ok is False and corrupt.status == "stale"
    assert service._materialization.current_state(plan) == "ready"
    repaired = search(service, envelope, snapshot, "origin_v1", materialize="auto")
    assert repaired.ok and repaired.materialized
    assert path.exists()
    path.with_suffix(".partial.tmp").write_bytes(b"partial")
    warm = search(service, envelope, snapshot, "origin_v1")
    assert warm.ok and warm.records == rebuilt.records
    assert reader.calls >= 3


def test_rename_crash_marks_failed_and_retry_is_idempotent(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope()
    service, _, _, reader = make_search(tmp_path, monkeypatch, snapshot, [envelope])

    class CrashStore(FactoryProjectionStore):
        def write(self, identity, schema, table, *, replace_invalid=False):
            super().write(identity, schema, table, replace_invalid=replace_invalid)
            raise RuntimeError("crash after atomic rename")

    store = CrashStore(tmp_path / "archive")
    service._materialization._projections = store
    service._reader.store = store
    failed = search(service, envelope, snapshot, "origin_v1", materialize="auto")
    assert failed.ok is False and failed.status == "materialization_failed"
    assert failed.errors[0].startswith("materialization_failed:RuntimeError")
    plan = service._materialization.plan(
        tenant_id="tenant-a",
        module_name="origin_v1",
        factory_release=snapshot.version,
        received_start=envelope.expected.core.received_timestamp.replace(hour=0, minute=0, second=0, microsecond=0),
        received_before=envelope.expected.core.received_timestamp.replace(hour=23, minute=59, second=59, microsecond=999999),
    )
    with Session(engine()) as session:
        record = get_generation(session, plan.generation_id)
        assert record is not None and record.state == "failed"
    stale = search(service, envelope, snapshot, "origin_v1")
    assert stale.ok is False and stale.status == "stale"

    service._materialization._projections = FactoryProjectionStore(tmp_path / "archive")
    service._reader.store = service._materialization._projections
    recovered = search(service, envelope, snapshot, "origin_v1", materialize="auto")
    assert recovered.ok and recovered.materialized
    warm = search(service, envelope, snapshot, "origin_v1")
    assert warm.ok and warm.records == recovered.records
    assert reader.calls >= 1


def test_release_filter_and_range_errors(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope()
    service, _, _, _ = make_search(tmp_path, monkeypatch, snapshot, [envelope])
    core = envelope.expected.core
    kwargs = {
        "tenant_id": core.tenant_id,
        "module_name": "origin_v1",
        "factory_release": snapshot.version,
        "received_start": core.received_timestamp,
        "received_before": core.received_timestamp.replace(hour=23),
        "materialize": "never",
        "filters": {},
        "limit": 100,
    }
    with pytest.raises(ValueError, match="factory_release_not_found"):
        service.search(**{**kwargs, "factory_release": 999})
    with pytest.raises(ValueError, match="factory_module_not_found"):
        service.search(**{**kwargs, "module_name": "missing"})
    with pytest.raises(ValueError, match="factory_projection_filter_invalid"):
        service.search(**{**kwargs, "filters": {"missing": 1}})
    with pytest.raises(ValueError, match="factory_projection_filter_invalid"):
        service.search(**{**kwargs, "limit": 0})


def test_all_field_types_are_returned_with_typed_values(tmp_path, monkeypatch):
    envelope, snapshot, _ = all_types_envelope()
    service, _, _, _ = make_search(tmp_path, monkeypatch, snapshot, [envelope])
    result = search(service, envelope, snapshot, "all_types", materialize="auto", filters={
        "address": "2001:0db8::1",
        "payload": {"nested": [1, False, None]},
    })

    assert result.ok and len(result.records) == 1
    row = result.records[0]
    assert row["signed"] == -42 and type(row["signed"]) is int
    assert row["ratio"] == 1.25 and type(row["ratio"]) is float
    assert row["flag"] is True
    assert row["address"] == "2001:db8::1"
    assert row["occurred"] == "2025-12-31T22:02:03Z"
    assert row["payload"] == {"nested": [1, False, None]}
    assert row["event_timestamp"] == "2025-12-31T22:02:03Z"


def test_catalog_failure_is_raised_when_row_never_materializes(tmp_path, monkeypatch):
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{tmp_path / 'catalog.db'}")
    ensure_schema()
    values = {
        "generation_id": "g1",
        "file_id": "f1",
        "tenant_id": "tenant-a",
        "module_name": "origin_v1",
        "kind": "parquet",
        "factory_release": 1,
        "factory_content_hash": "a" * 64,
        "module_content_hash": "b" * 64,
        "schema_content_hash": "c" * 64,
        "range_start": "2026-01-01T00:00:00+00:00",
        "range_end": "2026-01-02T00:00:00+00:00",
        "source_set_hash": "d" * 64,
        "physical_sha256": None,
        "bytes": None,
        "row_count": None,
        "min_received": None,
        "max_received": None,
        "state": "writing",
        "failure": None,
    }
    with Session(engine()) as session:
        monkeypatch.setattr(session, "get", lambda *args, **kwargs: None)
        with pytest.raises(RuntimeError, match="factory_projection_catalog_failed"):
            upsert_generation(session, values)
