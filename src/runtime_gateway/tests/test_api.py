"""Runtime gateway contracts over mocked HTTP agent boundaries."""

import hashlib
import json
import os

from fastapi.testclient import TestClient
import httpx
from pydantic import ValidationError
import pytest

from runtime_gateway.api import create_app
from runtime_gateway.config import Settings
from runtime_gateway.errors import ERROR_CATALOG
from runtime_gateway.storage import RunStore


pytestmark = pytest.mark.db


def parser_body(ok=True):
    return {
        "ok": ok,
        "status": "parsed" if ok else "rejected",
        "dispatch_status": "covered" if ok else "unknown",
        "raw": "raw message",
        "parser_id": "custom.event",
        "parser_release": 7,
        "captures": {"message": "raw message"} if ok else {},
        "residual": "",
        "trace": [{"layer": "root"}],
        "error": None if ok else "no_parser_matched",
    }


def normalization_body(ok=True):
    return {
        "ok": ok,
        "parser_id": "custom.event",
        "raw": "raw message",
        "context": {"timezone": "UTC"},
        "captures": {"message": "raw message"},
        "normalized": {"event_message": "raw message"} if ok else {},
        "lineage": [],
        "unused_captures": {},
        "errors": [] if ok else ["normalization_profile_not_found"],
        "parser_trace": [{"layer": "root"}],
        "parser_release": 7,
        "normalization_release": 3,
    }


def mapping_body():
    return {
        "ok": True,
        "event": {"msgid": "1"},
        "lineage": [],
        "errors": [],
        "unmapped_normalized": [],
        "taxonomy": "mp_siem_28.0",
        "taxonomy_release": 4,
    }


def configured(**overrides):
    aliases = {
        "taxonomy_mode": "RUNTIME_TAXONOMY_MODE",
        "parser_url": "RUNTIME_PARSER_URL",
        "normalization_url": "RUNTIME_NORMALIZATION_URL",
        "taxonomy_url": "RUNTIME_TAXONOMY_URL",
        "state_database_url": "RUNTIME_STATE_DATABASE_URL",
        "upstream_bearer_token": "RUNTIME_UPSTREAM_BEARER_TOKEN",
        "bearer_token": "RUNTIME_API_BEARER_TOKEN",
    }
    values = {
        "taxonomy_mode": "mp",
        "parser_url": "http://parser",
        "normalization_url": "http://normalization",
        "taxonomy_url": "http://taxonomy",
    }
    selected = values | overrides
    return Settings(**{aliases.get(key, key): value for key, value in selected.items()})


def factory_configured(**overrides):
    values = {
        "parser_url": "http://parser",
        "normalization_url": "http://normalization",
        "taxonomy_url": "http://taxonomy",
    }
    return configured(**(values | overrides), taxonomy_mode="factory")


def factory_metadata():
    return {
        "record_id": "123e4567-e89b-12d3-a456-426655440000",
        "tenant_id": "tenant-a",
        "received_timestamp": "2024-01-02T03:04:05+03:00",
        "raw_reference": "archive://records/123e4567",
    }


def factory_mapping_body():
    return {
        "ok": True,
        "mode": "factory",
        "result": {
            "core": {
                "record_id": "123e4567-e89b-12d3-a456-426655440000",
                "tenant_id": "tenant-a",
                "schema_version": 2,
                "received_timestamp": "2024-01-02T00:04:05Z",
                "raw_reference": "archive://records/123e4567",
                "event_timestamp": None,
                "event_type": ["backup"],
                "event_modules": ["origin_v1"],
                "event_severity": "info",
                "message": "raw message",
            },
            "applied_modules": [{
                "name": "origin_v1",
                "description": "Proven log observer attributes kept separate from event participants",
                "fields": [{
                    "name": "origin_fqdn",
                    "type": "string",
                    "description": "Normalized hostname of the log observer",
                    "aliases": ["source_fqdn"],
                    "consumer": "Filter events by the normalized observer hostname",
                }],
                "content_hash": "d" * 64,
                "values": {"origin_fqdn": "edge.example.com"},
            }],
            "lineage": [{
                "field": "core.record_id",
                "value": "123e4567-e89b-12d3-a456-426655440000",
                "source_kind": "record_metadata",
                "source_value": "123e4567-e89b-12d3-a456-426655440000",
            }],
            "releases": {
                "parser_release": 7,
                "normalization_release": 3,
                "factory_release": 9,
                "factory_content_hash": "f" * 64,
                "event_type_dictionary_version": 2,
                "event_type_dictionary_content_hash": "e" * 64,
            },
        },
        "errors": [],
    }


def test_full_pipeline_returns_normalized_fields_and_event():
    calls = []

    def handler(request: httpx.Request):
        payload = json.loads(request.content)
        calls.append((
            request.url.path,
            payload,
            request.headers.get("authorization"),
            request.headers.get("x-runtime-run-id"),
        ))
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            body = normalization_body()
            body["runtime_run_id"] = "external-run"
            return httpx.Response(200, json=body)
        if request.url.path == "/v1/map":
            assert set(payload) == {"normalization", "parser_release", "normalization_release"}
            assert "parser_release" not in payload["normalization"]
            assert "normalization_release" not in payload["normalization"]
            assert "runtime_run_id" not in payload["normalization"]
            return httpx.Response(200, json=mapping_body())
        return httpx.Response(404, json={"ok": False})

    transport = httpx.MockTransport(handler)
    with TestClient(create_app(
        configured(upstream_bearer_token="internal"),
        transport=transport,
    )) as client:
        response = client.post("/v1/process", json={
            "raw": "raw message",
            "context": {"timezone": "UTC"},
        })
    assert response.status_code == 200
    body = response.json()
    assert body["normalized"] == {"event_message": "raw message"}
    assert body["event"] == {"msgid": "1"}
    assert "result" not in body and "mode" not in body
    assert body["releases"] == {"parser": 7, "normalization": 3, "taxonomy": 4}
    assert "stages" not in body
    assert [call[0] for call in calls] == ["/v1/parse", "/v1/normalize", "/v1/map"]
    assert calls[1][1]["captures"] == {"message": "raw message"}
    assert calls[1][1]["trace"] == [{"layer": "root"}]
    assert all(call[2] == "Bearer internal" for call in calls)
    assert all(call[3] == body["runtime_run_id"] for call in calls)


def test_gateway_requires_explicit_audit_database(monkeypatch):
    monkeypatch.setenv("RUNTIME_STATE_DATABASE_URL", "")
    with pytest.raises(ValidationError) as raised:
        Settings()
    assert "runtime_database_url_required" in str(raised.value)
    assert "runtime_database_url_required" in ERROR_CATALOG


def test_gateway_mode_ignores_ambient_taxonomy_alias_and_python_field_name(monkeypatch):
    monkeypatch.delenv("RUNTIME_TAXONOMY_MODE", raising=False)
    monkeypatch.setenv("TAXONOMY_MODE", "mp")
    assert Settings().taxonomy_mode == "factory"
    assert Settings(taxonomy_mode="mp").taxonomy_mode == "factory"
    monkeypatch.setenv("RUNTIME_TAXONOMY_MODE", "mp")
    assert Settings().taxonomy_mode == "mp"


def test_default_factory_pipeline_returns_typed_result_and_factory_release(tmp_path):
    assert Settings().taxonomy_mode == "factory"
    calls = []

    def handler(request: httpx.Request):
        payload = json.loads(request.content)
        calls.append((request.url.path, payload))
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            assert set(payload) == {
                "normalization",
                "parser_release",
                "normalization_release",
                *factory_metadata(),
            }
            for name, value in factory_metadata().items():
                assert payload[name] == value
            assert "parser_release" not in payload["normalization"]
            assert "normalization_release" not in payload["normalization"]
            return httpx.Response(200, json=factory_mapping_body())
        return httpx.Response(404, json={"ok": False, "error": "not_found"})

    store = RunStore(os.environ["RUNTIME_STATE_DATABASE_URL"])
    with TestClient(create_app(
        factory_configured(state_database_url=store.database_url),
        transport=httpx.MockTransport(handler),
        run_store=store,
    )) as client:
        response = client.post("/v1/process", json={"raw": "raw message", **factory_metadata()})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "factory"
    assert body["result"] == factory_mapping_body()["result"]
    assert set(body["result"]) == {"core", "applied_modules", "lineage", "releases"}
    assert body["result"]["core"]["event_type"] == ["backup"]
    assert body["result"]["applied_modules"][0]["name"] == "origin_v1"
    assert body["releases"] == {"parser": 7, "normalization": 3, "factory": 9}
    assert "event" not in body
    assert "taxonomy" not in body
    assert "unmapped_normalized" not in body
    assert "mp_artifact" not in body
    assert "persistence" not in body
    assert [call[0] for call in calls] == ["/v1/parse", "/v1/normalize", "/v1/map"]
    stored = store.get_run(body["runtime_run_id"])
    assert stored["status"] == "succeeded"
    assert next(stage for stage in stored["stages"] if stage["stage"] == "taxonomy")["release"] == 9


def test_factory_persist_runtime_runs_even_with_authoring_never(tmp_path):
    paths = []
    persistence = {
        "ok": True,
        "state": "core_ready",
        "tenant_id": "tenant-a",
        "record_id": "123e4567-e89b-12d3-a456-426655440000",
        "content_hash": "a" * 64,
        "deduplicated": False,
        "errors": [],
    }

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        payload = json.loads(request.content)
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            return httpx.Response(200, json=factory_mapping_body())
        if request.url.path == "/v1/factory/persist":
            assert payload["expected"] == factory_mapping_body()["result"]
            for name, value in factory_metadata().items():
                assert payload[name] == value
            return httpx.Response(200, json=persistence)
        return httpx.Response(404, json={"ok": False, "error": "not_found"})

    store = RunStore(os.environ["RUNTIME_STATE_DATABASE_URL"])
    with TestClient(create_app(
        factory_configured(state_database_url=store.database_url),
        transport=httpx.MockTransport(handler),
        run_store=store,
    )) as client:
        response = client.post("/v1/process", json={
            "raw": "raw message",
            "authoring": "never",
            "persist": "runtime",
            **factory_metadata(),
        })

    assert response.status_code == 200, response.text
    assert response.json()["persistence"] == persistence
    assert paths == ["/v1/parse", "/v1/normalize", "/v1/map", "/v1/factory/persist"]
    stored = store.get_run(response.json()["runtime_run_id"])
    assert stored["status"] == "succeeded"
    assert stored["stages"][-1]["stage"] == "factory_persistence"
    assert stored["stages"][-1]["status"] == "succeeded"


def test_persist_runtime_rejects_normalized_target_and_mp_before_agent_calls():
    for settings, payload, expected_status, expected_error in (
        (
            factory_configured(),
            {"raw": "raw message", "target": "normalized", "persist": "runtime", **factory_metadata()},
            422,
            "persist_runtime_requires_event",
        ),
        (configured(), {"raw": "raw message", "persist": "runtime"}, 409, "persist_runtime_requires_factory"),
    ):
        calls = []

        def handler(request: httpx.Request):
            calls.append(request.url.path)
            return httpx.Response(500, json={"ok": False, "error": "agent_must_not_be_called"})

        with TestClient(create_app(settings, transport=httpx.MockTransport(handler))) as client:
            response = client.post("/v1/process", json=payload)
        assert response.status_code == expected_status, response.text
        assert response.json()["error"] == expected_error
        assert expected_error in ERROR_CATALOG
        assert calls == []


def test_factory_persistence_failure_fails_instead_of_degrading_to_none():
    paths = []

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            return httpx.Response(200, json=factory_mapping_body())
        if request.url.path == "/v1/factory/persist":
            return httpx.Response(200, json={
                "ok": False,
                "state": "core_failed",
                "tenant_id": "tenant-a",
                "record_id": "123e4567-e89b-12d3-a456-426655440000",
                "content_hash": "a" * 64,
                "deduplicated": False,
                "errors": ["factory_core_persist_failed:ConnectError"],
            })
        return httpx.Response(404, json={"ok": False, "error": "not_found"})

    with TestClient(create_app(factory_configured(), transport=httpx.MockTransport(handler))) as client:
        response = client.post("/v1/process", json={
            "raw": "raw message",
            "authoring": "never",
            "persist": "runtime",
            **factory_metadata(),
        })

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "factory_core_persist_failed:ConnectError"
    assert response.json()["stage"] == "factory_persistence"
    assert "persistence" not in response.json()
    assert paths == ["/v1/parse", "/v1/normalize", "/v1/map", "/v1/factory/persist"]


def test_factory_requires_each_record_metadata_field_before_any_agent_call(tmp_path):
    calls = []
    store = RunStore(os.environ["RUNTIME_STATE_DATABASE_URL"])

    def handler(request: httpx.Request):
        calls.append(request.url.path)
        return httpx.Response(500, json={"ok": False, "error": "agent_must_not_be_called"})

    with TestClient(create_app(
        factory_configured(state_database_url=store.database_url),
        transport=httpx.MockTransport(handler),
        run_store=store,
    )) as client:
        for name in factory_metadata():
            payload = factory_metadata()
            payload.pop(name)
            response = client.post("/v1/process", json={"raw": "raw message", **payload})
            assert response.status_code == 422, (name, response.text)
            assert response.json()["error"] == "factory_record_metadata_required"
            assert response.json()["fields"] == [name]
            stored = store.get_run(response.json()["runtime_run_id"])
            assert stored["status"] == "failed"
            assert stored["error"]["error"] == "factory_record_metadata_required"
            assert stored["stages"] == []

    assert calls == []
    assert "factory_record_metadata_required" in ERROR_CATALOG


def test_factory_rejects_invalid_record_metadata_before_any_agent_call(tmp_path):
    calls = []
    store = RunStore(os.environ["RUNTIME_STATE_DATABASE_URL"])

    def handler(request: httpx.Request):
        calls.append(request.url.path)
        return httpx.Response(500, json={"ok": False, "error": "agent_must_not_be_called"})

    invalid_values = {
        "record_id": "not-a-uuid",
        "tenant_id": " ",
        "received_timestamp": "2024-01-02T03:04:05",
        "raw_reference": " ",
    }
    with TestClient(create_app(
        factory_configured(state_database_url=store.database_url),
        transport=httpx.MockTransport(handler),
        run_store=store,
    )) as client:
        for name, value in invalid_values.items():
            response = client.post("/v1/process", json={
                "raw": "raw message",
                **factory_metadata(),
                name: value,
            })
            assert response.status_code == 422, (name, response.text)
            assert response.json().get("error") == "factory_record_metadata_invalid", response.text
            assert response.json()["fields"] == [name]
            stored = store.get_run(response.json()["runtime_run_id"])
            assert stored["status"] == "failed"
            assert stored["error"]["error"] == "factory_record_metadata_invalid"
            assert stored["stages"] == []

    assert calls == []
    assert "factory_record_metadata_invalid" in ERROR_CATALOG


def test_factory_missing_registry_triggers_research_with_record_metadata_then_replays():
    calls = []

    def handler(request: httpx.Request):
        payload = json.loads(request.content)
        calls.append((request.url.path, payload))
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map" and len([path for path, _ in calls if path == "/v1/map"]) == 1:
            return httpx.Response(200, json={
                **factory_mapping_body(),
                "ok": False,
                "errors": ["factory_active_release_missing"],
            })
        if request.url.path == "/v1/map":
            return httpx.Response(200, json=factory_mapping_body())
        if request.url.path == "/v1/research":
            assert payload["record_id"] == factory_metadata()["record_id"]
            assert payload["tenant_id"] == factory_metadata()["tenant_id"]
            assert payload["received_timestamp"] == factory_metadata()["received_timestamp"]
            assert payload["raw_reference"] == factory_metadata()["raw_reference"]
            return httpx.Response(200, json={
                "ok": True,
                "mapping": factory_mapping_body(),
                "case": {"case_id": "factory-case"},
                "research_id": 5,
                "publish": {"version": 9},
            })
        return httpx.Response(404, json={"ok": False, "error": "unexpected"})

    with TestClient(create_app(factory_configured(), transport=httpx.MockTransport(handler))) as client:
        response = client.post("/v1/process", json={
            "raw": "raw message",
            "authoring": "auto",
            **factory_metadata(),
        })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["result"]["releases"]["factory_release"] == 9
    assert [path for path, _ in calls] == [
        "/v1/parse",
        "/v1/normalize",
        "/v1/map",
        "/v1/research",
    ]
    assert len(body["authoring"]["stages"]) == 1


def test_factory_internal_requirement_replays_new_normalization_release_before_persist(tmp_path):
    calls = []
    normalize_calls = 0
    map_calls = 0
    persistence = {
        "ok": True,
        "state": "core_ready",
        "tenant_id": "tenant-a",
        "record_id": "123e4567-e89b-12d3-a456-426655440000",
        "content_hash": "a" * 64,
        "deduplicated": False,
        "errors": [],
    }

    def successful_mapping():
        body = factory_mapping_body()
        body["result"]["releases"]["normalization_release"] = 2
        body["result"]["releases"]["factory_release"] = 10
        return body

    def handler(request: httpx.Request):
        nonlocal normalize_calls, map_calls
        payload = json.loads(request.content)
        calls.append((request.url.path, payload))
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            normalize_calls += 1
            body = normalization_body()
            body["normalization_release"] = normalize_calls
            if normalize_calls == 2:
                body["normalized"]["event_version"] = "2"
            return httpx.Response(200, json=body)
        if request.url.path == "/v1/map":
            map_calls += 1
            if map_calls == 1:
                return httpx.Response(200, json={
                    **successful_mapping(),
                    "ok": False,
                    "errors": ["factory_active_release_missing"],
                })
            assert payload["normalization_release"] == 2
            assert payload["normalization"]["normalized"]["event_version"] == "2"
            return httpx.Response(200, json=successful_mapping())
        if request.url.path == "/v1/research":
            assert payload["normalization_release"] == 1
            return httpx.Response(200, json={
                "ok": True,
                "mapping": successful_mapping(),
                "decision": "semantic_requirement",
                "requirement_id": "internal-factory-requirement",
                "case_id": "factory-case",
                "research_id": 5,
                "active_release": 10,
                "open_feedback": 0,
            })
        if request.url.path == "/v1/factory/persist":
            assert payload["normalization_release"] == 2
            assert payload["normalization"]["normalized"]["event_version"] == "2"
            assert payload["expected"] == successful_mapping()["result"]
            return httpx.Response(200, json=persistence)
        return httpx.Response(404, json={"ok": False, "error": "unexpected"})

    store = RunStore(os.environ["RUNTIME_STATE_DATABASE_URL"])
    with TestClient(create_app(
        factory_configured(state_database_url=store.database_url),
        transport=httpx.MockTransport(handler),
        run_store=store,
    )) as client:
        response = client.post("/v1/process", json={
            "raw": "raw message",
            "authoring": "auto",
            "persist": "runtime",
            **factory_metadata(),
        })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["normalized"]["event_version"] == "2"
    assert body["releases"] == {"parser": 7, "normalization": 2, "factory": 10}
    assert body["persistence"] == persistence
    assert body["authoring"]["stages"] == [{
        "stage": "taxonomy",
        "decision": "semantic_requirement",
        "case_id": "factory-case",
        "research_id": 5,
        "active_release": 10,
        "open_feedback": 0,
        "requirement_id": "internal-factory-requirement",
    }]
    assert [path for path, _ in calls] == [
        "/v1/parse",
        "/v1/normalize",
        "/v1/map",
        "/v1/research",
        "/v1/parse",
        "/v1/normalize",
        "/v1/map",
        "/v1/factory/persist",
    ]
    assert store.get_run(body["runtime_run_id"])["status"] == "succeeded"


def test_factory_internal_requirement_replay_failure_blocks_persistence(tmp_path):
    persist_calls = 0
    normalize_calls = 0

    def handler(request: httpx.Request):
        nonlocal normalize_calls, persist_calls
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            normalize_calls += 1
            body = normalization_body()
            body["normalization_release"] = normalize_calls
            return httpx.Response(200, json=body)
        if request.url.path == "/v1/map":
            return httpx.Response(200, json={
                **factory_mapping_body(),
                "ok": False,
                "errors": ["factory_replay_failed"],
            })
        if request.url.path == "/v1/research":
            return httpx.Response(200, json={
                "ok": True,
                "mapping": factory_mapping_body(),
                "decision": "semantic_requirement",
                "requirement_id": "internal-factory-requirement",
                "case_id": "factory-case",
                "research_id": 5,
                "active_release": 10,
                "open_feedback": 0,
            })
        if request.url.path == "/v1/factory/persist":
            persist_calls += 1
            return httpx.Response(200, json={"ok": True, "state": "core_ready"})
        return httpx.Response(404, json={"ok": False, "error": "unexpected"})

    store = RunStore(os.environ["RUNTIME_STATE_DATABASE_URL"])
    with TestClient(create_app(
        factory_configured(state_database_url=store.database_url),
        transport=httpx.MockTransport(handler),
        run_store=store,
    )) as client:
        response = client.post("/v1/process", json={
            "raw": "raw message",
            "authoring": "auto",
            "persist": "runtime",
            **factory_metadata(),
        })
        stored = client.get(f"/v1/runs/{response.json()['runtime_run_id']}")

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "factory_replay_failed"
    assert persist_calls == 0
    assert stored.json()["run"]["status"] == "failed"


def test_factory_empty_registry_and_mapping_fail_without_mp_fallback():
    for code in ("factory_active_release_missing", "factory_mapping_not_found:custom.event:3"):
        calls = []

        def handler(request: httpx.Request):
            calls.append(request.url.path)
            if request.url.path == "/v1/parse":
                return httpx.Response(200, json=parser_body())
            if request.url.path == "/v1/normalize":
                return httpx.Response(200, json=normalization_body())
            if request.url.path == "/v1/map":
                return httpx.Response(200, json={
                    **factory_mapping_body(),
                    "ok": False,
                    "errors": [code],
                })
            if request.url.path == "/v1/research":
                return httpx.Response(200, json={"ok": False, "error": code})
            return httpx.Response(404, json={"ok": False, "error": "mp_fallback_must_not_run"})

        with TestClient(create_app(factory_configured(), transport=httpx.MockTransport(handler))) as client:
            response = client.post("/v1/process", json={
                "raw": "raw message",
                "authoring": "auto",
                **factory_metadata(),
            })
        assert response.status_code == 422, response.text
        assert response.json()["error"] == code
        assert calls == ["/v1/parse", "/v1/normalize", "/v1/map", "/v1/research"]


def test_factory_mp_artifact_proxies_reject_before_taxonomy_calls():
    calls = []

    def handler(request: httpx.Request):
        calls.append(request.url.path)
        return httpx.Response(500, json={"ok": False, "error": "mp_store_must_not_be_called"})

    with TestClient(create_app(factory_configured(), transport=httpx.MockTransport(handler))) as client:
        responses = [
            client.get("/v1/mp-artifacts"),
            client.get("/v1/mp-artifacts/missing/formula.xp"),
        ]
    for response in responses:
        assert response.status_code == 409, response.text
        assert response.json()["error"] == "config_mode_mismatch:expected=mp:actual=factory"
    assert calls == []
    assert "config_mode_mismatch" in ERROR_CATALOG


def test_factory_semantic_requirement_proxy_is_mode_independent():
    calls = []

    def handler(request: httpx.Request):
        payload = json.loads(request.content) if request.content else None
        calls.append((request.url.path, payload))
        if request.url.path == "/v1/requirements" and request.method == "GET":
            return httpx.Response(200, json={"ok": True, "items": [], "total": 0})
        if request.url.path == "/v1/requirements" and request.method == "POST":
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {"requirement_id": "req-1", "revision": 0, "status": "pending"},
            })
        return httpx.Response(404, json={"ok": False, "error": "unexpected"})

    with TestClient(create_app(factory_configured(), transport=httpx.MockTransport(handler))) as client:
        listed = client.get("/v1/requirements")
        created = client.post("/v1/requirements", json={
            "parser_id": "custom.event",
            "factory_record": factory_metadata(),
            "capabilities": [{
                "semantic_capability": "cef.version",
                "expected_contract": {"type": "string", "source_capture": "$.cef_version"},
                "evidence": [{"raw": "raw message", "value": "0"}],
            }],
            "base_parser_release": 1,
            "base_normalization_release": 1,
            "base_taxonomy_release": 1,
        })
        stored = client.get(f"/v1/runs/{created.json()['runtime_run_id']}")

    assert listed.status_code == 200 and listed.json()["total"] == 0
    assert created.status_code == 200, created.text
    assert created.json()["requirement"]["requirement_id"] == "req-1"
    assert calls[0][0] == "/v1/requirements"
    assert calls[1][1]["factory_record"] == factory_metadata()
    assert stored.json()["run"]["raw_sha256"] == hashlib.sha256(b"raw message").hexdigest()


def test_factory_module_search_proxy_and_mp_scope_guard():
    calls = []
    payload = {
        "tenant_id": "tenant-a",
        "module_name": "origin_v1",
        "factory_release": 9,
        "received_start": "2024-01-02T00:00:00Z",
        "received_before": "2024-01-03T00:00:00Z",
        "materialize": "never",
        "filters": {"origin_ip": "192.0.2.10"},
        "limit": 10,
    }
    expected = {"ok": True, "status": "ready", "records": [{"origin_ip": "192.0.2.10"}]}

    def handler(request: httpx.Request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=expected)

    transport = httpx.MockTransport(handler)
    with TestClient(create_app(factory_configured(), transport=transport)) as client:
        response = client.post("/v1/factory/modules/search", json=payload)
    assert response.status_code == 200 and response.json() == expected
    assert calls == [("/v1/factory/modules/search", payload)]

    with TestClient(create_app(configured(), transport=transport)) as client:
        denied = client.post("/v1/factory/modules/search", json=payload)
    assert denied.status_code == 409, denied.text
    assert denied.json()["error"] == "config_mode_mismatch:expected=factory:actual=mp"
    assert len(calls) == 1


def test_factory_event_search_proxy_and_mp_scope_guard():
    calls = []
    payload = {"tenant_id": "tenant-a", "record_id": "123e4567-e89b-12d3-a456-426655440000"}
    expected = {
        "ok": True,
        "status": "ready",
        "events": [{"core": {}, "applied_modules": [], "lineage": [], "releases": {}}],
    }

    def handler(request: httpx.Request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=expected)

    transport = httpx.MockTransport(handler)
    with TestClient(create_app(factory_configured(), transport=transport)) as client:
        response = client.post("/v1/factory/events/search", json=payload)
    assert response.status_code == 200 and response.json() == expected
    assert calls == [("/v1/factory/events/search", payload)]

    with TestClient(create_app(configured(), transport=transport)) as client:
        denied = client.post("/v1/factory/events/search", json=payload)
    assert denied.status_code == 409, denied.text
    assert denied.json()["error"] == "config_mode_mismatch:expected=factory:actual=mp"
    assert len(calls) == 1


def test_missing_semantic_input_uses_one_typed_bundle_and_deterministic_replay(tmp_path):
    capabilities = [
        {
            "semantic_capability": "event_timestamp",
            "expected_contract": {"type": "timestamp"},
            "evidence": [{"raw": "raw message", "value": "2026-12-18T12:00:00Z"}],
        },
        {
            "semantic_capability": "event_action",
            "expected_contract": {"type": "string"},
            "evidence": [{"raw": "raw message", "value": "deny"}],
        },
    ]
    calls = []
    map_calls = 0

    def handler(request: httpx.Request):
        nonlocal map_calls
        payload = json.loads(request.content) if request.content else {}
        calls.append((request.url.path, payload, request.headers.get("x-runtime-run-id")))
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            map_calls += 1
            if map_calls == 1:
                return httpx.Response(200, json={
                    **mapping_body(),
                    "ok": False,
                    "event": {},
                    "errors": ["missing_required_field:time", "missing_required_field:action"],
                })
            return httpx.Response(200, json={**mapping_body(), "taxonomy_release": 5})
        if request.url.path == "/v1/requirements/discover":
            return httpx.Response(200, json={"ok": True, "capabilities": capabilities, "taxonomy_release": 4})
        if request.url.path == "/v1/requirements" and request.method == "POST":
            assert payload["capabilities"] == capabilities
            assert payload["base_parser_release"] == 7
            assert payload["base_normalization_release"] == 3
            assert payload["base_taxonomy_release"] == 4
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {"requirement_id": "root-1", "status": "pending", "revision": 2},
            })
        if request.url.path == "/v1/requirements/root-1/execute":
            assert payload == {"expected_revision": 2}
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {
                    "requirement_id": "root-1",
                    "status": "succeeded",
                    "revision": 8,
                    "taxonomy_release": 5,
                },
                "readback": {"event": {"msgid": "1"}},
            })
        return httpx.Response(404, json={"ok": False, "error": "not_found"})

    store = RunStore(os.environ["RUNTIME_STATE_DATABASE_URL"])
    with TestClient(create_app(
        configured(state_database_url=store.database_url),
        transport=httpx.MockTransport(handler),
        run_store=store,
    )) as client:
        response = client.post("/v1/process", json={"raw": "raw message", "authoring": "auto"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["event"] == {"msgid": "1"}
    assert body["releases"] == {"parser": 7, "normalization": 3, "taxonomy": 5}
    assert body["authoring"]["stages"] == [{
        "stage": "taxonomy_requirement",
        "decision": "semantic_requirement",
        "requirement_id": "root-1",
        "active_release": 5,
    }]
    assert [call[0] for call in calls] == [
        "/v1/parse",
        "/v1/normalize",
        "/v1/map",
        "/v1/requirements/discover",
        "/v1/requirements",
        "/v1/requirements/root-1/execute",
        "/v1/parse",
        "/v1/normalize",
        "/v1/map",
    ]
    assert all(call[2] == body["runtime_run_id"] for call in calls)
    assert store.get_run(body["runtime_run_id"])["status"] == "succeeded"


def test_factory_missing_semantic_input_uses_shared_requirement_flow(tmp_path):
    capabilities = [{
        "semantic_capability": "origin_v1.origin_ip",
        "expected_contract": {"type": "ip", "source_capture": "$.observer_ip"},
        "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
    }]
    calls = []
    map_calls = 0

    def handler(request: httpx.Request):
        nonlocal map_calls
        payload = json.loads(request.content) if request.content else {}
        calls.append((request.url.path, payload, request.headers.get("x-runtime-run-id")))
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            map_calls += 1
            if map_calls == 1:
                return httpx.Response(200, json={
                    **factory_mapping_body(),
                    "ok": False,
                    "errors": ["factory_module_incomplete:origin_v1:origin_ip"],
                })
            successful = factory_mapping_body()
            successful["result"]["releases"]["factory_release"] = 10
            return httpx.Response(200, json=successful)
        if request.url.path == "/v1/requirements/discover":
            assert payload["record_id"] == factory_metadata()["record_id"]
            return httpx.Response(200, json={"ok": True, "capabilities": capabilities, "taxonomy_release": 9})
        if request.url.path == "/v1/requirements" and request.method == "POST":
            assert payload["capabilities"] == capabilities
            assert payload["base_taxonomy_release"] == 9
            assert payload["factory_record"] == factory_metadata()
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {"requirement_id": "factory-req-1", "status": "pending", "revision": 2},
            })
        if request.url.path == "/v1/requirements/factory-req-1/execute":
            assert payload == {"expected_revision": 2}
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {
                    "requirement_id": "factory-req-1",
                    "status": "succeeded",
                    "taxonomy_release": 10,
                },
            })
        return httpx.Response(404, json={"ok": False, "error": "not_found"})

    store = RunStore(os.environ["RUNTIME_STATE_DATABASE_URL"])
    with TestClient(create_app(
        factory_configured(state_database_url=store.database_url),
        transport=httpx.MockTransport(handler),
        run_store=store,
    )) as client:
        response = client.post("/v1/process", json={
            "raw": "raw message",
            "authoring": "auto",
            **factory_metadata(),
        })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["result"]["releases"]["factory_release"] == 10
    assert body["authoring"]["stages"] == [{
        "stage": "taxonomy_requirement",
        "decision": "semantic_requirement",
        "requirement_id": "factory-req-1",
        "active_release": 10,
    }]
    assert [call[0] for call in calls] == [
        "/v1/parse",
        "/v1/normalize",
        "/v1/map",
        "/v1/requirements/discover",
        "/v1/requirements",
        "/v1/requirements/factory-req-1/execute",
        "/v1/parse",
        "/v1/normalize",
        "/v1/map",
    ]
    assert all(call[2] == body["runtime_run_id"] for call in calls)
    assert store.get_run(body["runtime_run_id"])["status"] == "succeeded"


def test_incomplete_semantic_discovery_preserves_original_mapping_failure():
    paths = []

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            return httpx.Response(200, json={
                **mapping_body(),
                "ok": False,
                "event": {},
                "errors": ["missing_required_field:time"],
            })
        if request.url.path == "/v1/requirements/discover":
            return httpx.Response(200, json={
                "ok": False,
                "error": "taxonomy_semantic_input_not_proven",
                "capabilities": [],
            })
        return httpx.Response(404, json={"ok": False, "error": "not_found"})

    with TestClient(create_app(configured(), transport=httpx.MockTransport(handler))) as client:
        response = client.post("/v1/process", json={"raw": "raw message", "authoring": "auto"})
    assert response.status_code == 422
    assert response.json()["error"] == "missing_required_field:time"
    assert "event" not in response.json()
    assert paths == ["/v1/parse", "/v1/normalize", "/v1/map", "/v1/requirements/discover"]


def test_never_mode_and_mixed_mapping_errors_do_not_discover():
    for authoring, errors in (
        ("never", ["missing_required_field:time"]),
        ("auto", ["invalid_datetime:time", "missing_required_field:time"]),
    ):
        paths = []

        def handler(request: httpx.Request):
            paths.append(request.url.path)
            if request.url.path == "/v1/parse":
                return httpx.Response(200, json=parser_body())
            if request.url.path == "/v1/normalize":
                return httpx.Response(200, json=normalization_body())
            if request.url.path == "/v1/map":
                return httpx.Response(200, json={
                    **mapping_body(),
                    "ok": False,
                    "event": {},
                    "errors": errors,
                })
            return httpx.Response(404, json={"ok": False, "error": "not_found"})

        with TestClient(create_app(configured(), transport=httpx.MockTransport(handler))) as client:
            response = client.post("/v1/process", json={"raw": "raw message", "authoring": authoring})
        assert response.status_code == 422
        assert paths == ["/v1/parse", "/v1/normalize", "/v1/map"]


def test_failed_semantic_requirement_has_no_success_replay():
    paths = []

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            return httpx.Response(200, json={
                **mapping_body(),
                "ok": False,
                "event": {},
                "errors": ["missing_required_field:time"],
            })
        if request.url.path == "/v1/requirements/discover":
            return httpx.Response(200, json={
                "ok": True,
                "capabilities": [{
                    "semantic_capability": "event_timestamp",
                    "expected_contract": {"type": "timestamp"},
                    "evidence": [{"raw": "raw message", "value": "2026-12-18T12:00:00Z"}],
                }],
            })
        if request.url.path == "/v1/requirements" and request.method == "POST":
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {"requirement_id": "root-1", "status": "pending", "revision": 0},
            })
        if request.url.path == "/v1/requirements/root-1/execute":
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {"requirement_id": "root-1", "status": "failed", "revision": 2},
                "error": "requirement_replay_failed",
            })
        return httpx.Response(404, json={"ok": False, "error": "not_found"})

    with TestClient(create_app(configured(), transport=httpx.MockTransport(handler))) as client:
        response = client.post("/v1/process", json={"raw": "raw message", "authoring": "auto"})
    assert response.status_code == 422
    assert response.json()["error"] == "requirement_replay_failed"
    assert paths == [
        "/v1/parse",
        "/v1/normalize",
        "/v1/map",
        "/v1/requirements/discover",
        "/v1/requirements",
        "/v1/requirements/root-1/execute",
    ]


def test_mp_artifact_is_returned_and_downloaded_through_gateway(tmp_path):
    artifact = {"artifact_id": "a" * 64, "formula_sha256": "b" * 64, "taxonomy_release": 4}
    formula = b"TEXT = 'example'\n"
    package = b"PK\x05\x06" + (b"\x00" * 18)

    def handler(request: httpx.Request):
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            return httpx.Response(200, json={**mapping_body(), "mp_artifact": artifact})
        if request.url.path == "/v1/mp-artifacts":
            assert request.url.params["runtime_run_id"] == "a" * 32
            assert request.url.params["limit"] == "100"
            return httpx.Response(200, json={"ok": True, "items": [artifact], "total": 1})
        if request.url.path == f"/v1/mp-artifacts/{artifact['artifact_id']}":
            return httpx.Response(200, json={"ok": True, "artifact": artifact})
        if request.url.path == f"/v1/mp-artifacts/{artifact['artifact_id']}/formula.xp":
            return httpx.Response(
                200,
                content=formula,
                headers={"content-type": "text/plain", "content-disposition": 'attachment; filename="formula.xp"'},
            )
        if request.url.path == f"/v1/mp-artifacts/{artifact['artifact_id']}/package.zip":
            return httpx.Response(200, content=package, headers={"content-type": "application/zip"})
        return httpx.Response(404, json={"ok": False, "error": "not_found"})

    url = os.environ["RUNTIME_STATE_DATABASE_URL"]
    with TestClient(create_app(
        configured(state_database_url=url),
        transport=httpx.MockTransport(handler),
    )) as client:
        processed = client.post("/v1/process", json={"raw": "raw message", "authoring": "never"})
        listed = client.get(f"/v1/mp-artifacts?runtime_run_id={'a' * 32}")
        detail = client.get(f"/v1/mp-artifacts/{artifact['artifact_id']}")
        downloaded = client.get(f"/v1/mp-artifacts/{artifact['artifact_id']}/formula.xp")
        zipped = client.get(f"/v1/mp-artifacts/{artifact['artifact_id']}/package.zip")
    assert processed.status_code == 200, processed.text
    assert processed.json()["mp_artifact"] == artifact
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"] == [artifact]
    assert detail.json()["artifact"] == artifact
    assert downloaded.content == formula
    assert downloaded.headers["content-disposition"] == 'attachment; filename="formula.xp"'
    assert zipped.content == package


def test_missing_mp_artifact_triggers_explicit_taxonomy_research(tmp_path):
    artifact = {"artifact_id": "c" * 64, "taxonomy_release": 4}
    paths = []

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            return httpx.Response(200, json={
                **mapping_body(),
                "ok": False,
                "event": {},
                "errors": ["taxonomy_mp_artifact_not_found"],
            })
        if request.url.path == "/v1/research" and request.url.host == "taxonomy":
            return httpx.Response(200, json={
                "ok": True,
                "decision": "reuse",
                "case_id": "case-xp",
                "research_id": 9,
                "active_release": 4,
                "open_feedback": 0,
                "mapping": mapping_body(),
                "mp_artifact": artifact,
            })
        return httpx.Response(404, json={"ok": False})

    url = os.environ["RUNTIME_STATE_DATABASE_URL"]
    with TestClient(create_app(
        configured(state_database_url=url),
        transport=httpx.MockTransport(handler),
    )) as client:
        response = client.post("/v1/process", json={"raw": "raw message", "authoring": "auto"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mp_artifact"] == artifact
    assert body["authoring"]["stages"][0]["decision"] == "reuse"
    assert body["authoring"]["stages"][0]["mp_artifact"] == artifact
    assert paths == ["/v1/parse", "/v1/normalize", "/v1/map", "/v1/research"]


def test_gateway_proxies_semantic_requirements_with_runtime_run(tmp_path):
    url = os.environ["RUNTIME_STATE_DATABASE_URL"]
    store = RunStore(url)
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.url.path, request.headers.get("x-runtime-run-id")))
        if request.url.path == "/v1/requirements" and request.method == "POST":
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {"requirement_id": "root-1", "status": "pending", "revision": 0},
            })
        if request.url.path == "/v1/requirements/root-1/execute":
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {"requirement_id": "root-1", "status": "succeeded", "revision": 4},
                "readback": {"event": {"src.ip": "192.0.2.10"}},
            })
        return httpx.Response(404, json={"ok": False})

    with TestClient(create_app(
        configured(state_database_url=url),
        transport=httpx.MockTransport(handler),
        run_store=store,
    )) as client:
        created = client.post("/v1/requirements", json={
            "parser_id": "custom.event",
            "semantic_capability": "source.ip",
            "expected_contract": {"type": "ip"},
            "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
            "base_parser_release": 0,
            "base_normalization_release": 0,
            "base_taxonomy_release": 0,
        })
        runtime_run_id = created.json()["runtime_run_id"]
        executed = client.post(
            "/v1/requirements/root-1/execute",
            json={"expected_revision": 0},
            headers={"X-Runtime-Run-Id": runtime_run_id},
        )
    assert created.status_code == 200, created.text
    assert executed.status_code == 200, executed.text
    assert seen[0][1] == runtime_run_id
    assert seen[1][1] == runtime_run_id
    assert store.get_run(runtime_run_id)["status"] == "succeeded"
    assert store.get_run(runtime_run_id)["stages"] == []


def test_pending_semantic_requirement_resumes_after_restart_without_duplicate(tmp_path):
    url = os.environ["RUNTIME_STATE_DATABASE_URL"]
    state = {"pending": True, "creates": 0}
    execute_revisions = []

    def handler(request: httpx.Request):
        payload = json.loads(request.content) if request.content else {}
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            return httpx.Response(200, json={
                **mapping_body(),
                "ok": False,
                "event": {},
                "errors": ["missing_required_field:time"],
            })
        if request.url.path == "/v1/requirements/discover":
            return httpx.Response(200, json={
                "ok": True,
                "capabilities": [{
                    "semantic_capability": "event_timestamp",
                    "expected_contract": {"type": "timestamp"},
                    "evidence": [{"raw": "raw message", "value": "2026-12-18T12:00:00Z"}],
                }],
            })
        if request.url.path == "/v1/requirements" and request.method == "POST":
            state["creates"] += 1
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {"requirement_id": "root-1", "status": "pending", "revision": 0},
            })
        if request.url.path == "/v1/requirements/root-1/execute":
            execute_revisions.append(payload["expected_revision"])
            if state["pending"]:
                return httpx.Response(200, json={
                    "ok": False,
                    "error": "normalization_requirement_pending",
                    "requirement": {
                        "requirement_id": "root-1",
                        "status": "waiting_normalization",
                        "revision": 3,
                    },
                    "upstream": {"requirement": {"status": "waiting_parser"}},
                })
            return httpx.Response(200, json={
                "ok": True,
                "requirement": {
                    "requirement_id": "root-1",
                    "status": "succeeded",
                    "revision": 4,
                    "taxonomy_release": 5,
                },
                "readback": {"event": {"msgid": "1"}},
            })
        return httpx.Response(404, json={"ok": False, "error": "not_found"})

    transport = httpx.MockTransport(handler)
    store = RunStore(url)
    with TestClient(create_app(
        configured(state_database_url=url),
        transport=transport,
        run_store=store,
    )) as client:
        response = client.post("/v1/process", json={"raw": "raw message", "authoring": "auto"})
    assert response.status_code == 202, response.text
    runtime_run_id = response.json()["runtime_run_id"]
    assert response.json()["requirement"]["revision"] == 3
    assert store.get_run(runtime_run_id)["status"] == "running"

    state["pending"] = False
    restarted_store = RunStore(url)
    with TestClient(create_app(
        configured(state_database_url=url),
        transport=transport,
        run_store=restarted_store,
    )) as client:
        resumed = client.post(
            "/v1/requirements/root-1/execute",
            json={"expected_revision": 3},
            headers={"X-Runtime-Run-Id": runtime_run_id},
        )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["requirement"]["status"] == "succeeded"
    assert restarted_store.get_run(runtime_run_id)["status"] == "succeeded"
    assert execute_revisions == [0, 3]
    assert state["creates"] == 1


def test_identical_raw_gets_distinct_durable_run_ids_readable_after_restart():
    url = os.environ["RUNTIME_STATE_DATABASE_URL"]

    def handler(request: httpx.Request):
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        return httpx.Response(200, json=mapping_body())

    identifiers = []
    for _ in range(2):
        store = RunStore(url)
        with TestClient(create_app(
            configured(state_database_url=url),
            transport=httpx.MockTransport(handler),
            run_store=store,
        )) as client:
            response = client.post("/v1/process", json={"raw": "raw message"})
        assert response.status_code == 200
        identifiers.append(response.json()["runtime_run_id"])

    assert len(set(identifiers)) == 2
    with TestClient(create_app(
        configured(state_database_url=url),
        transport=httpx.MockTransport(handler),
        run_store=RunStore(url),
    )) as client:
        first = client.get(f"/v1/runs/{identifiers[0]}")
        second = client.get(f"/v1/runs/{identifiers[1]}")
        listed = client.get("/v1/runs")
    assert first.status_code == second.status_code == 200
    assert first.json()["run"]["status"] == "succeeded"
    assert first.json()["run"]["result"]["normalized"] == {"event_message": "raw message"}
    assert [stage["stage"] for stage in first.json()["run"]["stages"]] == [
        "parser",
        "normalization",
        "taxonomy",
    ]
    assert {item["runtime_run_id"] for item in listed.json()["items"]} == set(identifiers)


def test_runtime_evidence_aggregates_all_agents_by_exact_run_id(tmp_path):
    url = os.environ["RUNTIME_STATE_DATABASE_URL"]
    store = RunStore(url)
    runtime_run_id = store.create_run("same raw", target="event", authoring="never")
    headers = []

    def handler(request: httpx.Request):
        headers.append(request.headers.get("x-runtime-run-id"))
        if request.url.path == "/v1/traces":
            return httpx.Response(200, json={"ok": True, "items": [{"trace_id": f"{request.url.host}-trace"}]})
        if request.url.path == "/v1/feedback":
            return httpx.Response(200, json={"ok": True, "items": []})
        if request.url.path == "/v1/analysis/runs":
            assert request.url.params["runtime_run_id"] == runtime_run_id
            return httpx.Response(200, json={
                "ok": True,
                "items": [{"analysis_id": f"{request.url.host}-analysis", "runtime_run_id": runtime_run_id}],
            })
        return httpx.Response(404, json={"ok": False})

    with TestClient(create_app(
        configured(state_database_url=url),
        transport=httpx.MockTransport(handler),
        run_store=store,
    )) as client:
        response = client.get(f"/v1/runs/{runtime_run_id}/evidence")
    assert response.status_code == 200
    evidence = response.json()["evidence"]
    assert evidence["parser"]["traces"][0]["trace_id"] == "parser-trace"
    assert evidence["normalization"]["traces"][0]["trace_id"] == "normalization-trace"
    assert evidence["taxonomy"]["traces"][0]["trace_id"] == "taxonomy-trace"
    assert all(item["runtime_run_id"] == runtime_run_id for item in evidence["taxonomy"]["analysis_runs"])
    assert all(value == runtime_run_id for value in headers)
    assert store.get_run(runtime_run_id)["stages"] == []


def test_failure_before_agent_case_is_durable_and_has_runtime_run_id(tmp_path):
    url = os.environ["RUNTIME_STATE_DATABASE_URL"]

    def handler(request: httpx.Request):
        return httpx.Response(200, json=parser_body(ok=False))

    with TestClient(create_app(
        configured(state_database_url=url),
        transport=httpx.MockTransport(handler),
        run_store=RunStore(url),
    )) as client:
        response = client.post("/v1/process", json={"raw": "raw message", "authoring": "never"})
        runtime_run_id = response.json()["runtime_run_id"]
        stored = client.get(f"/v1/runs/{runtime_run_id}")
    assert response.status_code == 422
    assert stored.json()["run"]["status"] == "failed"
    assert stored.json()["run"]["error"]["error"] == "no_parser_matched"
    assert stored.json()["run"]["stages"][0]["status"] == "failed"


def test_normalized_target_does_not_call_taxonomy_and_can_include_trace():
    paths = []

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        return httpx.Response(200, json=normalization_body())

    with TestClient(create_app(configured(), transport=httpx.MockTransport(handler))) as client:
        response = client.post("/v1/process", json={
            "raw": "raw message",
            "target": "normalized",
            "include_trace": True,
        })
    assert response.status_code == 200
    assert response.json()["normalized"] == {"event_message": "raw message"}
    assert "event" not in response.json()
    assert response.json()["stages"]["parser"]["trace"] == [{"layer": "root"}]
    assert paths == ["/v1/parse", "/v1/normalize"]


def test_unknown_message_is_explicit_and_stops_before_normalization():
    paths = []

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        return httpx.Response(200, json=parser_body(ok=False))

    with TestClient(create_app(configured(), transport=httpx.MockTransport(handler))) as client:
        response = client.post("/v1/process", json={"raw": "raw message", "authoring": "never"})
    assert response.status_code == 422
    assert response.json()["stage"] == "parser"
    assert response.json()["error"] == "no_parser_matched"
    assert paths == ["/v1/parse"]


def test_missing_rules_auto_research_all_three_agents_then_replay():
    paths = []

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body(ok=False))
        if request.url.path == "/v1/research":
            if request.url.host == "parser":
                return httpx.Response(200, json={
                    "ok": True,
                    "response": {"decision": "new_branch"},
                    "case_id": "parser-case",
                    "research_id": 1,
                    "active_release": 7,
                    "open_feedback": 0,
                    "parser": parser_body(),
                })
            if request.url.host == "normalization":
                return httpx.Response(200, json={
                    "ok": True,
                    "decision": "new_profile",
                    "case_id": "normalization-case",
                    "research_id": 2,
                    "active_release": 3,
                    "open_feedback": 0,
                    "normalization": normalization_body(),
                })
            if request.url.host == "taxonomy":
                return httpx.Response(200, json={
                    "ok": True,
                    "decision": "new_mapping",
                    "case_id": "taxonomy-case",
                    "research_id": 3,
                    "active_release": 4,
                    "open_feedback": 0,
                    "mapping": mapping_body(),
                })
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body(ok=False))
        if request.url.path == "/v1/map":
            missing = mapping_body()
            missing["ok"] = False
            missing["event"] = {}
            missing["errors"] = ["taxonomy_mapping_not_found:custom.event:3"]
            return httpx.Response(200, json=missing)
        return httpx.Response(404, json={"ok": False})

    with TestClient(create_app(configured(), transport=httpx.MockTransport(handler))) as client:
        response = client.post("/v1/process", json={"raw": "raw message", "target": "event"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["normalized"] == {"event_message": "raw message"}
    assert body["event"] == {"msgid": "1"}
    assert [item["stage"] for item in body["authoring"]["stages"]] == [
        "parser",
        "normalization",
        "taxonomy",
    ]
    assert [item["open_feedback"] for item in body["authoring"]["stages"]] == [0, 0, 0]
    assert paths == [
        "/v1/parse",
        "/v1/research",
        "/v1/normalize",
        "/v1/research",
        "/v1/map",
        "/v1/research",
    ]


def test_auto_authoring_stops_on_rejected_parser_research():
    paths = []

    def handler(request: httpx.Request):
        paths.append(request.url.path)
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body(ok=False))
        return httpx.Response(200, json={"ok": False, "error": "authoring_incomplete"})

    with TestClient(create_app(configured(), transport=httpx.MockTransport(handler))) as client:
        response = client.post("/v1/process", json={"raw": "raw message"})
    assert response.status_code == 422
    assert response.json()["stage"] == "parser_authoring"
    assert response.json()["error"] == "authoring_incomplete"
    assert paths == ["/v1/parse", "/v1/research"]


def test_upstream_failure_is_a_honest_503_without_leaking_url():
    def handler(request: httpx.Request):
        raise httpx.ConnectError("offline", request=request)

    with TestClient(create_app(configured(), transport=httpx.MockTransport(handler))) as client:
        response = client.post("/v1/process", json={"raw": "raw message"})
    assert response.status_code == 503
    assert response.json()["error"] == "upstream_unavailable"
    assert response.json()["exception_type"] == "ConnectError"
    assert "http://parser" not in response.text


def test_gateway_token_and_sanitized_config():
    with TestClient(create_app(
        configured(bearer_token="external"),
        transport=httpx.MockTransport(lambda request: httpx.Response(500, json={"ok": False})),
    )) as client:
        denied = client.post("/v1/process", json={"raw": "raw message"})
        allowed = client.get("/v1/config", headers={"Authorization": "Bearer external"})
    assert denied.status_code == 401
    assert denied.json()["error"] == "api_unauthorized"
    assert allowed.status_code == 200
    assert allowed.json()["settings"]["parser_url"] == "<redacted>"
    assert allowed.json()["settings"]["state_database_url"] == "<redacted>"
    assert allowed.json()["settings"]["taxonomy_mode"] == "mp"
