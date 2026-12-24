"""Factory archive, catalog and Core retry semantics without external services."""

from copy import deepcopy
from datetime import datetime, timezone
from uuid import UUID

from normalization_agent.domain.models.registry import NormalizationResult
import pytest
from sqlalchemy.orm import Session

from taxonomy_agent.config import ApiSettings
from taxonomy_agent.domain.models.factory import (
    FACTORY_ARCHIVE_SCHEMA_VERSION,
    FactoryArchiveEnvelope,
    FactoryPersistenceResult,
)
from taxonomy_agent.engine.factory import apply_factory, factory_result_matches
from taxonomy_agent.entrypoints.api import create_app
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_archive import FactoryArchiveError, FactoryArchiveStore
from taxonomy_agent.services.factory_core import ClickHouseFactoryCore
from taxonomy_agent.services.factory_persistence import FactoryPersistenceService
from taxonomy_agent.storage import factory_records
from taxonomy_agent.storage.db import engine
from taxonomy_agent.storage.factory_records import get_state

from fastapi.testclient import TestClient
from factory_projection_fixtures import all_types_envelope
from test_factory import RECORD_ID, make_record, make_snapshot, normalized_rule, origin_fields
from test_factory_control_plane import empty_genesis
from test_runtime import real_normalization_service


class FakeCore:
    def __init__(self):
        self.rows = []
        self.insert_calls = 0
        self.read_calls = 0
        self.fail_read = False
        self.crash_after_insert = False

    def insert(self, core):
        self.insert_calls += 1
        self.rows.append(deepcopy(core))
        if self.crash_after_insert:
            self.crash_after_insert = False
            raise RuntimeError("simulated crash after durable insert")

    def read(self, tenant_id, record_id):
        self.read_calls += 1
        if self.fail_read:
            raise ConnectionError("simulated ClickHouse outage")
        return [
            deepcopy(row)
            for row in self.rows
            if str(row.tenant_id) == str(tenant_id) and row.record_id == record_id
        ]


def make_envelope(*, tenant_id="tenant-a", fields=None, raw_reference="opaque://not/a/path", snapshot=None):
    record = make_record(fields or {}, raw=raw_reference).model_copy(update={
        "tenant_id": tenant_id,
        "raw_reference": raw_reference,
    })
    execution = apply_factory(snapshot or make_snapshot(), record)
    assert execution.ok, execution.errors
    normalization = NormalizationResult(
        ok=True,
        parser_id=record.observation.parser.parser_id,
        raw=record.observation.raw_evidence,
        context=record.observation.context,
        captures={},
        normalized={item.name: item.value for item in record.observation.normalized},
        lineage=[item.lineage for item in record.observation.normalized],
        unused_captures={},
        errors=[],
        parser_trace=[],
    )
    return FactoryArchiveEnvelope(
        schema_version=FACTORY_ARCHIVE_SCHEMA_VERSION,
        input=record,
        normalization=normalization,
        expected=execution.result,
    ).identified()


def make_service(tmp_path, monkeypatch, normalization_service, core=None):
    factory = RuntimeNativeTaxonomy(normalization_service)
    archive = FactoryArchiveStore(tmp_path / "archive")
    return FactoryPersistenceService(factory, archive, core or FakeCore()), archive


def test_archive_roundtrip_covers_all_field_types_and_opaque_raw_reference(tmp_path):
    fields = {
        "text": ("string", "example"),
        "signed": ("integer", -42),
        "ratio": ("number", 1.25),
        "flag": ("boolean", True),
        "address": ("ip", "2001:db8::1"),
        "occurred": ("timestamp", "2026-01-01T01:02:03+03:00"),
        "payload": ("json", {"nested": [1, False, None]}),
    }
    envelope, _, _ = all_types_envelope()
    envelope = envelope.model_copy(update={
        "input": envelope.input.model_copy(update={
            "raw_reference": "../../opaque/reference",
            "observation": envelope.input.observation.model_copy(update={"raw_evidence": "../../opaque/reference"}),
        }),
        "normalization": envelope.normalization.model_copy(update={"raw": "../../opaque/reference"}),
        "content_hash": "",
    }).identified()
    store = FactoryArchiveStore(tmp_path / "archive")

    first_hash = store.put(envelope)
    first_read, first_bytes = store.read(first_hash)
    second_hash = store.put(envelope)
    second_read, second_bytes = store.read(second_hash)

    assert first_hash == second_hash == envelope.content_hash
    assert first_read.model_dump(mode="json") == second_read.model_dump(mode="json") == envelope.model_dump(mode="json")
    assert first_bytes == second_bytes
    assert first_read.input.raw_reference == "../../opaque/reference"
    assert first_read.input.observation.raw_evidence == "../../opaque/reference"
    assert first_read.normalization.raw == "../../opaque/reference"
    values = {item.name: item.value for item in first_read.input.observation.normalized}
    for name, (_, expected) in fields.items():
        assert values[name] == expected
    assert {path.name for path in (tmp_path / "archive").iterdir()} == {f"{first_hash}.json.gz"}

    with pytest.raises(FactoryArchiveError, match="factory_archive_not_found"):
        store.read("0" * 64)
    (tmp_path / "archive" / f"{first_hash}.json.gz").write_bytes(b"not gzip")
    with pytest.raises(FactoryArchiveError, match="factory_archive_corrupt"):
        store.read(first_hash)


def test_legacy_archive_without_module_semantics_roundtrips_and_replays(tmp_path):
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    current = make_envelope(fields={"event_kind": ("string", "backup_job"), **origin_fields()}, snapshot=snapshot)
    assert current.expected.applied_modules
    legacy_modules = [
        item.model_copy(update={"description": None, "fields": None})
        for item in current.expected.applied_modules
    ]
    legacy = current.model_copy(update={
        "expected": current.expected.model_copy(update={
            "core": current.expected.core.model_copy(update={"schema_version": 1, "event_modules": None}),
            "applied_modules": legacy_modules,
        }),
        "content_hash": "",
    }).identified()
    store = FactoryArchiveStore(tmp_path / "legacy-archive")

    stored_hash = store.put(legacy)
    read_back, _ = store.read(stored_hash)
    replay = apply_factory(snapshot, read_back.input)

    assert stored_hash == legacy.content_hash
    assert read_back.model_dump(mode="json") == legacy.model_dump(mode="json")
    assert all("description" not in item and "fields" not in item for item in read_back.model_dump(mode="json")["expected"]["applied_modules"])
    assert replay.ok and factory_result_matches(replay.result, read_back.expected)
    assert replay.result.core.schema_version == 2
    assert replay.result.core.event_modules == [item.name for item in replay.result.applied_modules]


def test_uncovered_live_record_is_not_archived_or_persisted(tmp_path):
    snapshot = make_snapshot()
    record = make_record({"unique_fact": ("string", "uncovered")})
    normalization = NormalizationResult(
        ok=True,
        parser_id=record.observation.parser.parser_id,
        raw=record.observation.raw_evidence,
        context=record.observation.context,
        captures={},
        normalized={"unique_fact": "uncovered"},
        lineage=[record.observation.normalized[0].lineage],
        unused_captures={},
        errors=[],
        parser_trace=[],
    )
    envelope = FactoryArchiveEnvelope(
        schema_version=FACTORY_ARCHIVE_SCHEMA_VERSION,
        input=record,
        normalization=normalization,
        expected=apply_factory(snapshot, record).result,
    ).identified()
    core = FakeCore()
    archive = FactoryArchiveStore(tmp_path / "archive")

    class Factory:
        def map_normalized_detailed(self, normalization, **metadata):
            return envelope.input, apply_factory(snapshot, envelope.input)

    service = FactoryPersistenceService(Factory(), archive, core)
    result = service.persist_normalized(
        envelope.normalization,
        record_id=envelope.input.record_id,
        tenant_id=envelope.input.tenant_id,
        received_timestamp=envelope.input.received_timestamp,
        raw_reference=envelope.input.raw_reference,
        parser_release=envelope.input.observation.parser.parser_release,
        normalization_release=envelope.input.observation.parser.normalization_release,
        expected=envelope.expected,
    )

    assert result.ok is False
    assert "factory_unused_normalized_reasons_required:unique_fact" in result.errors
    assert core.insert_calls == 0
    assert archive.content_hashes() == []


def test_retry_restart_conflict_and_crash_reconciliation(tmp_path, monkeypatch, normalization_service):
    core = FakeCore()
    service, archive = make_service(tmp_path, monkeypatch, normalization_service, core)
    envelope = make_envelope()

    first = service.persist_envelope(envelope)
    assert first.ok and first.state == "core_ready" and not first.deduplicated
    assert core.insert_calls == 1
    with Session(engine()) as session:
        assert get_state(
            session,
            tenant_id="tenant-a",
            record_id=str(envelope.expected.core.record_id),
        )["state"] == "core_ready"
    second = service.persist_envelope(envelope)
    assert second.ok and second.deduplicated
    assert core.insert_calls == 1

    restarted = FactoryPersistenceService(service._factory, archive, core)
    third = restarted.persist_envelope(envelope)
    assert third.ok and third.deduplicated
    assert core.insert_calls == 1
    assert len(core.rows) == 1
    assert restarted.read_archive(envelope.content_hash).model_dump(mode="json") == envelope.model_dump(mode="json")
    assert restarted.read_core("tenant-b", envelope.expected.core.record_id) == []

    changed_core = envelope.expected.core.model_copy(update={"event_severity": "info"})
    changed = envelope.model_copy(update={
        "expected": envelope.expected.model_copy(update={"core": changed_core}),
        "content_hash": "",
    }).identified()
    conflict = restarted.persist_envelope(changed)
    assert conflict.ok is False
    assert conflict.errors == ["factory_archive_identity_conflict"]
    assert len(core.rows) == 1 and core.rows[0].event_severity is None

    crashing_envelope = make_envelope(tenant_id="crash-tenant")
    core.crash_after_insert = True
    crashed = restarted.persist_envelope(crashing_envelope)
    assert crashed.ok is False and crashed.state == "core_failed"
    assert crashed.errors[0].startswith("factory_core_persist_failed:RuntimeError")
    assert len(core.rows) == 2
    with Session(engine()) as session:
        assert get_state(
            session,
            tenant_id="crash-tenant",
            record_id=str(crashing_envelope.expected.core.record_id),
        )["state"] == "core_failed"
    reconciled = restarted.persist_envelope(crashing_envelope)
    assert reconciled.ok and reconciled.deduplicated
    assert core.insert_calls == 2
    assert len(core.rows) == 2


def test_clickhouse_failure_is_retryable_and_archive_failure_prevents_core(
    tmp_path,
    monkeypatch,
    normalization_service,
):
    core = FakeCore()
    core.fail_read = True
    service, _ = make_service(tmp_path, monkeypatch, normalization_service, core)
    envelope = make_envelope()

    failed = service.persist_envelope(envelope)
    assert failed.ok is False and failed.state == "core_failed"
    assert failed.errors == ["factory_core_persist_failed:ConnectionError"]
    assert "factory_core_persist_failed" in failed.errors[0]
    assert core.insert_calls == 0

    core.fail_read = False
    recovered = service.persist_envelope(envelope)
    assert recovered.ok and recovered.state == "core_ready"
    assert core.insert_calls == 1

    class FailedArchive:
        def put(self, envelope):
            raise FactoryArchiveError("factory_archive_write_failed")

    failed_core = FakeCore()
    unavailable = FactoryPersistenceService(service._factory, FailedArchive(), failed_core)
    rejected = unavailable.persist_envelope(make_envelope(tenant_id="archive-failure"))
    assert rejected.ok is False and rejected.errors == ["factory_archive_write_failed"]
    assert failed_core.read_calls == 0 and failed_core.insert_calls == 0


def test_catalog_failure_stops_before_core(tmp_path, monkeypatch, normalization_service):
    core = FakeCore()
    service, _ = make_service(tmp_path, monkeypatch, normalization_service, core)

    def fail_catalog(**kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(factory_records, "upsert_archived", fail_catalog)
    result = service.persist_envelope(make_envelope())

    assert result.ok is False and result.state == "archived"
    assert result.errors == ["factory_archive_catalog_failed"]
    assert core.read_calls == 0 and core.insert_calls == 0


def test_core_ready_catalog_driver_error_is_sanitized(tmp_path, monkeypatch, normalization_service):
    core = FakeCore()
    service, _ = make_service(tmp_path, monkeypatch, normalization_service, core)

    class SqlDriverError(Exception):
        pass

    def fail_mark(*args, **kwargs):
        raise SqlDriverError("driver-specific failure")

    monkeypatch.setattr(service, "_mark", fail_mark)
    result = service.persist_envelope(make_envelope())

    assert result.ok is False and result.state == "core_failed"
    assert result.errors == ["factory_archive_catalog_failed"]
    assert "driver-specific failure" not in result.model_dump_json()


def test_uuid_tenant_null_time_empty_and_multi_event_types(tmp_path, monkeypatch, normalization_service):
    core = FakeCore()
    service, _ = make_service(tmp_path, monkeypatch, normalization_service, core)
    tenant_uuid = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    empty = make_envelope(tenant_id=tenant_uuid)
    multi_record = make_record({"event_kinds": ("json", ["backup", "scheduled"])}).model_copy(
        update={
            "tenant_id": tenant_uuid,
            "record_id": UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"),
        },
    )
    multi_execution = apply_factory(make_snapshot([normalized_rule("event_kinds", "event_type")]), multi_record)
    assert multi_execution.ok
    multi = FactoryArchiveEnvelope(
        schema_version=FACTORY_ARCHIVE_SCHEMA_VERSION,
        input=multi_record,
        normalization=NormalizationResult(
            ok=True,
            parser_id=multi_record.observation.parser.parser_id,
            raw=multi_record.observation.raw_evidence,
            context=multi_record.observation.context,
            captures={},
            normalized={"event_kinds": ["backup", "scheduled"]},
            lineage=[multi_record.observation.normalized[0].lineage],
            unused_captures={},
            errors=[],
            parser_trace=[],
        ),
        expected=multi_execution.result,
    ).identified()

    empty_result = service.persist_envelope(empty)
    multi_result = service.persist_envelope(multi)

    assert empty_result.ok and multi_result.ok
    empty_core = service.read_core(tenant_uuid, empty.expected.core.record_id)[0]
    multi_core = service.read_core(tenant_uuid, multi.expected.core.record_id)[0]
    assert empty_core.event_timestamp is None and empty_core.event_type == []
    assert multi_core.event_timestamp is None
    assert multi_core.event_type == ["backup", "scheduled_task"]
    assert service.read_core("tenant-b", multi.expected.core.record_id) == []


def test_core_identity_conflict_does_not_overwrite(tmp_path, monkeypatch, normalization_service):
    core = FakeCore()
    service, _ = make_service(tmp_path, monkeypatch, normalization_service, core)
    envelope = make_envelope()
    core.rows.append(envelope.expected.core.model_copy(update={"message": "different"}))

    result = service.persist_envelope(envelope)

    assert result.ok is False and result.errors == ["factory_core_identity_conflict"]
    assert core.insert_calls == 0
    assert core.rows[0].message == "different"


def test_failed_mapping_and_expected_mismatch_have_no_archive_or_core_writes(
    tmp_path,
    monkeypatch,
    normalization_service,
    normalization_result,
    observation,
    replay_data,
    field_metadata,
):
    core = FakeCore()
    service, _ = make_service(tmp_path, monkeypatch, normalization_service, core)
    expected = make_envelope().expected
    failed = service.persist_normalized(
        normalization_result,
        record_id=RECORD_ID,
        tenant_id="tenant-a",
        received_timestamp=datetime(2024, 1, 2, tzinfo=timezone.utc),
        raw_reference="archive://record",
        parser_release=1,
        normalization_release=1,
        expected=expected,
    )
    assert failed.ok is False and failed.content_hash == ""
    assert failed.errors[0] == "factory_mapping_not_persistable"
    assert core.read_calls == 0 and core.insert_calls == 0

    normalization = real_normalization_service(replay_data, field_metadata)
    real_factory = RuntimeNativeTaxonomy(normalization)
    genesis = empty_genesis(observation)
    assert real_factory.publish_genesis(genesis)["ok"] is True
    persistence = FactoryPersistenceService(real_factory, FactoryArchiveStore(tmp_path / "archive"), core)
    mismatched = persistence.persist_normalized(
        normalization_result,
        record_id=RECORD_ID,
        tenant_id="tenant-a",
        received_timestamp=datetime(2024, 1, 2, tzinfo=timezone.utc),
        raw_reference="archive://record",
        parser_release=1,
        normalization_release=1,
        expected=expected,
    )
    assert mismatched.ok is False
    assert mismatched.errors == ["factory_expected_result_mismatch"]
    assert core.read_calls == 0 and core.insert_calls == 0


def test_clickhouse_driver_is_not_constructed_before_core_stage(monkeypatch):
    created = []

    def fake_client(**kwargs):
        created.append(kwargs)
        return object()

    monkeypatch.setattr("taxonomy_agent.services.factory_core.clickhouse_connect.get_client", fake_client)
    client = ClickHouseFactoryCore(
        host="127.0.0.1",
        port=8123,
        username="default",
        password=None,
        database="factory",
    )
    client.close()
    assert created == []


def test_failed_normalization_envelope_is_not_archived(tmp_path, monkeypatch, normalization_service):
    core = FakeCore()
    service, _ = make_service(tmp_path, monkeypatch, normalization_service, core)
    envelope = make_envelope()
    rejected_input = envelope.normalization.model_copy(update={
        "ok": False,
        "errors": ["normalization_failed"],
    })
    rejected = envelope.model_copy(update={
        "normalization": rejected_input,
        "content_hash": "",
    }).identified()

    result = service.persist_envelope(rejected)

    assert result.ok is False and result.errors == ["factory_mapping_not_persistable", "normalization_failed"]
    assert core.read_calls == 0 and core.insert_calls == 0


def test_invalid_clickhouse_database_is_catalogued():
    with pytest.raises(ValueError, match="factory_clickhouse_config_invalid"):
        ClickHouseFactoryCore(
            host="127.0.0.1",
            port=8123,
            username="default",
            password=None,
            database="factory;DROP",
        )


def test_persistence_endpoint_uses_typed_expected_result(
    tmp_path,
    monkeypatch,
    normalization_service,
    normalization_result,
):
    factory = RuntimeNativeTaxonomy(normalization_service)
    expected = make_envelope().expected
    captured = {}

    class Persistence:
        def persist_normalized(self, normalization, **kwargs):
            captured["normalization"] = normalization
            captured.update(kwargs)
            return FactoryPersistenceResult(
                ok=True,
                state="core_ready",
                tenant_id=expected.core.tenant_id,
                record_id=expected.core.record_id,
                content_hash="a" * 64,
                deduplicated=False,
                errors=[],
            )

    with TestClient(create_app(
        ApiSettings(factory_archive_dir=str(tmp_path / "archive")),
        taxonomy_service=factory,
        factory_persistence_service=Persistence(),
    )) as client:
        response = client.post("/v1/factory/persist", json={
            "normalization": normalization_result.model_dump(mode="json"),
            "record_id": str(expected.core.record_id),
            "tenant_id": str(expected.core.tenant_id),
            "received_timestamp": expected.core.received_timestamp.isoformat(),
            "raw_reference": expected.core.raw_reference,
            "parser_release": 1,
            "normalization_release": 1,
            "expected": expected.model_dump(mode="json"),
        })
        config = client.get("/v1/config")

    assert response.status_code == 200, response.text
    assert response.json()["state"] == "core_ready"
    assert captured["expected"].model_dump(mode="json") == expected.model_dump(mode="json")
    assert config.json()["settings"]["factory_persistence"]["archive_dir"] == "<redacted>"
    assert config.json()["settings"]["factory_persistence"]["clickhouse_host"] == "<redacted>"
