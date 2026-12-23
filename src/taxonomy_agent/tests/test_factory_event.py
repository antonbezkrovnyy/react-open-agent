"""Complete Factory event assembly and frontend-shaped API behavior."""

from datetime import timedelta
from uuid import UUID

from fastapi.testclient import TestClient
import pytest

from factory_projection_fixtures import origin_envelope
from taxonomy_agent.config import ApiSettings
from taxonomy_agent.entrypoints.api import create_app
from taxonomy_agent.services.factory_event import FactoryEventService

from test_factory_materialization import StubFactory, make_search


class LocalCore:
    def __init__(self, envelopes):
        self.cores = [envelope.expected.core for envelope in envelopes]
        self.calls = []

    def search(self, **kwargs):
        self.calls.append(kwargs)
        cores = []
        for core in self.cores:
            if str(core.tenant_id) != str(kwargs["tenant_id"]):
                continue
            if kwargs["record_id"] is not None and core.record_id != kwargs["record_id"]:
                continue
            if kwargs["received_start"] is not None and core.received_timestamp < kwargs["received_start"]:
                continue
            if kwargs["received_before"] is not None and core.received_timestamp >= kwargs["received_before"]:
                continue
            if kwargs["event_type"] is not None and kwargs["event_type"] not in core.event_type:
                continue
            if kwargs["event_severity"] is not None and core.event_severity != kwargs["event_severity"]:
                continue
            if kwargs["message_contains"] is not None and (
                core.message is None or kwargs["message_contains"].lower() not in core.message.lower()
            ):
                continue
            cores.append(core)
        cores.sort(key=lambda core: (core.received_timestamp, str(core.record_id)))
        offset = kwargs["offset"]
        return cores[offset:offset + kwargs["limit"]]


def make_event_service(tmp_path, monkeypatch, snapshot, envelopes):
    modules, archive, _, reader = make_search(tmp_path, monkeypatch, snapshot, envelopes)
    core = LocalCore(envelopes)
    service = FactoryEventService(StubFactory(snapshot), archive, core, modules)
    return service, core, reader


def event_search(service, envelope, snapshot, *, materialize="never", limit=50, offset=0, event_type=None):
    core = envelope.expected.core
    return service.search(
        tenant_id=core.tenant_id,
        record_id=core.record_id,
        received_start=None,
        received_before=None,
        event_type=event_type,
        event_severity=None,
        message_contains=None,
        materialize=materialize,
        limit=limit,
        offset=offset,
    )


def test_complete_event_cold_auto_warm_never_and_cross_tenant_empty(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope()
    service, _, reader = make_event_service(tmp_path, monkeypatch, snapshot, [envelope])

    missing = event_search(service, envelope, snapshot)
    assert missing.ok is False and missing.status == "materialization_required"
    assert missing.missing_modules == ["origin_v1"] and missing.events == []
    assert reader.calls == 0

    cold = event_search(service, envelope, snapshot, materialize="auto", event_type="backup")
    assert cold.ok and cold.status == "ready" and cold.materialized
    assert len(cold.events) == 1
    assert cold.events[0].model_dump(mode="json") == envelope.expected.model_dump(mode="json")
    assert "factory/projections" not in cold.model_dump_json()

    warm = event_search(service, envelope, snapshot)
    assert warm.ok and not warm.materialized
    assert warm.events == cold.events
    empty = service.search(
        tenant_id="tenant-b",
        record_id=envelope.expected.core.record_id,
        materialize="never",
        limit=50,
        offset=0,
    )
    assert empty.ok and empty.status == "empty" and empty.events == []


def test_partial_projection_coverage_is_incomplete_without_partial_event(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope(include_backup=True)
    service, _, _ = make_event_service(tmp_path, monkeypatch, snapshot, [envelope])
    core = envelope.expected.core
    modules = service._modules

    received_day = core.received_timestamp.replace(hour=0, minute=0, second=0, microsecond=0)
    origin_only = modules.search(
        tenant_id=core.tenant_id,
        module_name="origin_v1",
        factory_release=snapshot.version,
        received_start=received_day,
        received_before=received_day + timedelta(days=1),
        materialize="auto",
        filters={},
        limit=1000,
        record_id=core.record_id,
    )
    assert origin_only.ok

    incomplete = event_search(service, envelope, snapshot)
    assert incomplete.ok is False and incomplete.status == "materialization_incomplete"
    assert incomplete.missing_modules == ["backup"]
    assert incomplete.errors == ["materialization_incomplete"]
    assert incomplete.events == []

    completed = event_search(service, envelope, snapshot, materialize="auto")
    assert completed.ok and completed.events[0].model_dump(mode="json") == envelope.expected.model_dump(mode="json")


def test_event_pages_are_complete_and_have_stable_next_offset(tmp_path, monkeypatch):
    first, snapshot = origin_envelope()
    second, _ = origin_envelope(record_id=UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"))
    service, _, _ = make_event_service(tmp_path, monkeypatch, snapshot, [first, second])

    first_page = service.search(
        tenant_id="tenant-a",
        received_start=first.expected.core.received_timestamp - timedelta(days=1),
        received_before=first.expected.core.received_timestamp + timedelta(days=1),
        materialize="auto",
        limit=1,
        offset=0,
    )
    assert first_page.ok and len(first_page.events) == 1
    assert first_page.has_more is True and first_page.next_offset == 1

    second_page = service.search(
        tenant_id="tenant-a",
        received_start=second.expected.core.received_timestamp - timedelta(days=1),
        received_before=second.expected.core.received_timestamp + timedelta(days=1),
        materialize="never",
        limit=1,
        offset=1,
    )
    assert second_page.ok and len(second_page.events) == 1
    assert second_page.events[0].core.record_id == second.expected.core.record_id
    assert second_page.has_more is False and second_page.next_offset is None


def test_event_http_contract_and_range_error(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope()
    service, _, _ = make_event_service(tmp_path, monkeypatch, snapshot, [envelope])
    payload = {
        "tenant_id": "tenant-a",
        "record_id": str(envelope.expected.core.record_id),
        "materialize": "never",
        "limit": 10,
        "offset": 0,
    }
    with TestClient(create_app(
        ApiSettings(mode="factory"),
        taxonomy_service=StubFactory(snapshot),
        factory_event_service=service,
    )) as client:
        missing = client.post(
            "/v1/factory/events/search",
            json=payload,
            headers={"X-Runtime-Run-Id": "b" * 32},
        )
        ready = client.post(
            "/v1/factory/events/search",
            json={**payload, "materialize": "auto"},
        )
        invalid = client.post(
            "/v1/factory/events/search",
            json={"tenant_id": "tenant-a", "materialize": "never"},
        )

    assert missing.status_code == 200 and missing.json()["status"] == "materialization_required"
    assert missing.json()["runtime_run_id"] == "b" * 32
    assert ready.status_code == 200 and ready.json()["status"] == "ready", ready.text
    assert ready.json()["events"][0]["core"]["record_id"] == str(envelope.expected.core.record_id)
    assert set(ready.json()["events"][0]) == {"core", "applied_modules", "lineage", "releases"}
    assert invalid.status_code == 200 and invalid.json()["error"] == "factory_projection_range_invalid"


def test_archived_replay_mismatch_is_not_returned_as_complete_event(tmp_path, monkeypatch):
    envelope, snapshot = origin_envelope()
    origin = envelope.expected.applied_modules[0]
    forged = envelope.model_copy(update={
        "expected": envelope.expected.model_copy(update={
            "applied_modules": [origin.model_copy(update={
                "values": {**origin.values, "origin_fqdn": "forged.example.com"},
            })],
        }),
    }).identified()
    service, _, _ = make_event_service(tmp_path, monkeypatch, snapshot, [forged])

    with pytest.raises(ValueError, match="factory_expected_result_mismatch"):
        event_search(service, forged, snapshot, materialize="auto")
