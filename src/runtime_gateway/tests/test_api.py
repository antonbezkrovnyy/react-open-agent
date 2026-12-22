"""Runtime gateway contracts over mocked HTTP agent boundaries."""

import json

from fastapi.testclient import TestClient
import httpx

from runtime_gateway.api import create_app
from runtime_gateway.config import Settings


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
    values = {
        "parser_url": "http://parser",
        "normalization_url": "http://normalization",
        "taxonomy_url": "http://taxonomy",
    }
    return Settings(**(values | overrides))


def test_full_pipeline_returns_normalized_fields_and_event():
    calls = []

    def handler(request: httpx.Request):
        payload = json.loads(request.content)
        calls.append((request.url.path, payload, request.headers.get("authorization")))
        if request.url.path == "/v1/parse":
            return httpx.Response(200, json=parser_body())
        if request.url.path == "/v1/normalize":
            return httpx.Response(200, json=normalization_body())
        if request.url.path == "/v1/map":
            assert "parser_release" not in payload["normalization"]
            assert "normalization_release" not in payload["normalization"]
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
    assert body["releases"] == {"parser": 7, "normalization": 3, "taxonomy": 4}
    assert "stages" not in body
    assert [call[0] for call in calls] == ["/v1/parse", "/v1/normalize", "/v1/map"]
    assert calls[1][1]["captures"] == {"message": "raw message"}
    assert calls[1][1]["trace"] == [{"layer": "root"}]
    assert all(call[2] == "Bearer internal" for call in calls)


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
