"""Runtime gateway contracts over mocked HTTP agent boundaries."""

import json

from fastapi.testclient import TestClient
import httpx

from runtime_gateway.api import create_app
from runtime_gateway.config import Settings
from runtime_gateway.storage import RunStore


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
    assert body["releases"] == {"parser": 7, "normalization": 3, "taxonomy": 4}
    assert "stages" not in body
    assert [call[0] for call in calls] == ["/v1/parse", "/v1/normalize", "/v1/map"]
    assert calls[1][1]["captures"] == {"message": "raw message"}
    assert calls[1][1]["trace"] == [{"layer": "root"}]
    assert all(call[2] == "Bearer internal" for call in calls)
    assert all(call[3] == body["runtime_run_id"] for call in calls)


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

    store = RunStore(f"sqlite:///{(tmp_path / 'discovery.db').as_posix()}")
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

    url = f"sqlite:///{(tmp_path / 'artifacts.db').as_posix()}"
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

    url = f"sqlite:///{(tmp_path / 'artifact-recovery.db').as_posix()}"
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
    url = f"sqlite:///{(tmp_path / 'requirements.db').as_posix()}"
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
    url = f"sqlite:///{(tmp_path / 'pending-discovery.db').as_posix()}"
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


def test_identical_raw_gets_distinct_durable_run_ids_readable_after_restart(tmp_path):
    database = tmp_path / "runtime-runs.db"
    url = f"sqlite:///{database.as_posix()}"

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
    url = f"sqlite:///{(tmp_path / 'evidence.db').as_posix()}"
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
    url = f"sqlite:///{(tmp_path / 'failed-run.db').as_posix()}"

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
