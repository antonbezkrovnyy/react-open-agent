"""Standalone HTTP API contracts without invoking a live LLM."""

from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from parser_agent.config import Settings
from parser_agent.domain.models import ParserResponse
from parser_agent.domain.mp.response import MpParserResponse
from parser_agent.entrypoints import api
from parser_agent.services.mp import cases as mp_cases
from parser_agent.services.mp import runtime as mp_runtime


def settings(**overrides) -> Settings:
    values = {
        "database_url": "postgresql+psycopg://parser:secret@postgres:5432/parser",
        "target_mode": "native",
        "api_worker_enabled": False,
        "api_bearer_token": None,
    }
    return Settings(**(values | overrides))


def record(**overrides) -> dict:
    values = {
        "ingestion_id": "observation-1",
        "raw": "secret raw payload",
        "target_mode": "native",
        "status": "pending",
        "attempts": 0,
        "next_retry_at": None,
        "response": None,
        "error": None,
        "trace_path": "private/path.jsonl",
        "created_at": "2026-12-21T00:00:00+00:00",
        "updated_at": "2026-12-21T00:00:00+00:00",
        "finished_at": None,
    }
    return values | overrides


def client_for(monkeypatch, configured: Settings) -> TestClient:
    monkeypatch.setattr(api.runtime, "ensure_schema", lambda: None)
    return TestClient(api.create_app(configured, worker_enabled=False))


def test_api_requires_explicit_target_mode():
    with pytest.raises(ValueError, match="PARSER_TARGET_MODE is required; choose native or mp"):
        api.create_app(settings(target_mode=None), worker_enabled=False)


def test_submit_and_read_observation_without_exposing_raw_or_trace_path(monkeypatch):
    client = client_for(monkeypatch, settings())
    submitted = []

    def enqueue(raw, *, target_mode):
        submitted.append((raw, target_mode))
        return record()

    monkeypatch.setattr(api.ingest, "enqueue_raw", enqueue)
    monkeypatch.setattr(api.runtime, "get_ingestion", lambda _: record())
    monkeypatch.setattr(api.runtime, "counts", lambda: {"release": 0, "parsers": 0})

    with client:
        response = client.post("/v1/observations", json={"raw": "new raw"})
        assert response.status_code == 200
        body = response.json()
        assert body["target_mode"] == "native"
        assert body["observation"]["ingestion_id"] == "observation-1"
        assert "raw" not in body["observation"]
        assert "trace_path" not in body["observation"]
        assert submitted == [("new raw", "native")]

        fetched = client.get("/v1/observations/observation-1")
        assert fetched.status_code == 200
        assert "raw" not in fetched.json()["observation"]
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json()["target_mode"] == "native"


def test_synchronous_parse_uses_active_release_without_enqueue(monkeypatch):
    client = client_for(monkeypatch, settings())
    monkeypatch.setattr(
        api.runtime,
        "parse",
        lambda raw, parser_id: {
            "ok": True,
            "status": "parsed",
            "dispatch_status": "covered",
            "raw": raw,
            "parser_id": parser_id,
            "parser_release": 7,
            "captures": {"message": raw},
            "residual": "",
            "trace": [],
            "error": None,
        },
    )
    monkeypatch.setattr(
        api.ingest,
        "enqueue_raw",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("parse must not enqueue authoring")),
    )
    with client:
        response = client.post("/v1/parse", json={"raw": "known raw", "parser_id": "custom.event"})
    assert response.status_code == 200
    assert response.json()["parser_release"] == 7
    assert response.json()["captures"] == {"message": "known raw"}


def test_synchronous_parse_enforces_raw_budget(monkeypatch):
    client = client_for(monkeypatch, settings(max_raw_chars=4))
    monkeypatch.setattr(
        api.runtime,
        "parse",
        lambda *args: (_ for _ in ()).throw(AssertionError("parse must not run")),
    )
    with client:
        response = client.post("/v1/parse", json={"raw": "12345"})
    assert response.status_code == 413
    assert response.json()["detail"]["error"] == "resource_limit:max_raw_chars"


def test_research_replays_new_parser_before_returning_success(monkeypatch):
    calls = []

    def runner(agent, raw, **kwargs):
        calls.append((raw, kwargs))
        kwargs["case_started"]({"case_id": "case-1"})
        return ParserResponse(decision="reuse", parser_id="custom.event", reason="covered"), 11

    monkeypatch.setattr(api.runtime, "ensure_schema", lambda: None)
    monkeypatch.setattr(api.runtime, "load_active", lambda: SimpleNamespace(version=1))
    monkeypatch.setattr(api.runtime, "parse", lambda raw, parser_id: {
        "ok": True,
        "raw": raw,
        "parser_id": parser_id,
        "parser_release": 1,
        "captures": {"message": raw},
    })
    monkeypatch.setattr(api.runtime, "list_feedback", lambda *args, **kwargs: [])
    client = TestClient(api.create_app(
        settings(),
        worker_enabled=False,
        research_runner=runner,
        agent_factory=lambda mode: object(),
    ))
    runtime_run_id = "a" * 32
    with client:
        response = client.post(
            "/v1/research",
            json={"raw": "new raw", "diagnosis": {"error": "no_parser_matched"}},
            headers={"X-Runtime-Run-Id": runtime_run_id},
        )
    assert response.status_code == 200
    assert response.json()["runtime_run_id"] == runtime_run_id
    assert response.headers["x-runtime-run-id"] == runtime_run_id
    assert calls[0][1]["trace_context"]["runtime_run_id"] == runtime_run_id
    assert response.json()["ok"] is True
    assert response.json()["parser"]["parser_release"] == 1
    assert response.json()["case_id"] == "case-1"
    assert calls[0][1]["diagnosis"] == {"error": "no_parser_matched"}
    assert calls[0][1]["target_mode"] == "native"


def test_research_rejects_incomplete_or_failed_replay(monkeypatch):
    monkeypatch.setattr(api.runtime, "ensure_schema", lambda: None)
    monkeypatch.setattr(api.runtime, "load_active", lambda: SimpleNamespace(version=0))
    monkeypatch.setattr(api.runtime, "list_feedback", lambda *args, **kwargs: [])
    incomplete = TestClient(api.create_app(
        settings(),
        worker_enabled=False,
        research_runner=lambda *args, **kwargs: (ParserResponse(decision="unknown", reason="insufficient evidence"), 12),
        agent_factory=lambda mode: object(),
    ))
    with incomplete:
        response = incomplete.post("/v1/research", json={"raw": "new raw"})
    assert response.json()["error"] == "authoring_incomplete"

    monkeypatch.setattr(api.runtime, "parse", lambda raw, parser_id: {"ok": False, "error": "no_parser_matched"})
    failed_replay = TestClient(api.create_app(
        settings(),
        worker_enabled=False,
        research_runner=lambda *args, **kwargs: (
            ParserResponse(decision="reuse", parser_id="custom.event", reason="candidate"),
            13,
        ),
        agent_factory=lambda mode: object(),
    ))
    with failed_replay:
        response = failed_replay.post("/v1/research", json={"raw": "new raw"})
    assert response.json()["error"] == "authoring_replay_failed"


def test_research_exception_is_a_typed_failure(monkeypatch):
    monkeypatch.setattr(api.runtime, "ensure_schema", lambda: None)
    monkeypatch.setattr(api.runtime, "load_active", lambda: SimpleNamespace(version=0))

    def failed(*args, **kwargs):
        raise RuntimeError("provider secret must not be exposed")

    client = TestClient(api.create_app(
        settings(),
        worker_enabled=False,
        research_runner=failed,
        agent_factory=lambda mode: object(),
    ))
    with client:
        response = client.post("/v1/research", json={"raw": "new raw"})
    assert response.json()["error"] == "authoring_failed"
    assert response.json()["exception_type"] == "RuntimeError"
    assert "provider secret" not in response.text


@pytest.mark.mp
def test_mp_parse_and_research_use_only_xp_runtime(monkeypatch):
    replay = {
        "ok": True,
        "status": "covered",
        "dispatch_status": "covered",
        "parser_id": "example.raw",
        "family": "example",
        "case_id": "case-xp",
        "observation": {"msgid": "106100", "time": "2023-01-01T00:00:00Z"},
        "formula_sha256": "a" * 64,
    }
    calls = []

    def runner(agent, raw, **kwargs):
        calls.append((raw, kwargs))
        kwargs["case_started"]({"case_id": "case-xp"})
        return MpParserResponse(
            decision="new_formula",
            parser_id="example.raw",
            family="example",
            reason="Official replay passed",
            formula_sha256="a" * 64,
        ), "case-xp"

    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    monkeypatch.setattr(api.runtime, "ensure_schema", lambda: None)
    monkeypatch.setattr(mp_runtime, "execute_observation", lambda raw, formula_sha256=None: replay)
    monkeypatch.setattr(mp_runtime, "execute_observations", lambda raws: [replay for _raw in raws])
    monkeypatch.setattr(mp_cases, "validated_candidates", lambda: [replay])
    monkeypatch.setattr(api.runtime, "list_feedback", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        api.runtime,
        "load_active",
        lambda: (_ for _ in ()).throw(AssertionError("Native Registry must not be read")),
    )
    client = TestClient(api.create_app(
        settings(target_mode="mp"),
        worker_enabled=False,
        research_runner=runner,
        agent_factory=lambda mode: object(),
    ))
    with client:
        parsed = client.post("/v1/parse", json={"raw": "raw"})
        batched = client.post("/v1/parse/batch", json={"raws": ["raw", "raw-two"]})
        researched = client.post("/v1/research", json={"raw": "raw"})
        ready = client.get("/health/ready")
    assert parsed.json()["observation"] == {"msgid": "106100", "time": "2023-01-01T00:00:00Z"}
    assert batched.json()["ok"] is True and len(batched.json()["items"]) == 2
    assert researched.json()["ok"] is True
    assert researched.json()["formula_sha256"] == "a" * 64
    assert researched.json()["case_id"] == "case-xp"
    assert calls[0][1]["target_mode"] == "mp"
    assert "diagnosis" not in calls[0][1]
    assert ready.json()["registry"]["validated_formulas"] == 1


@pytest.mark.mp
def test_mp_formula_read_returns_exact_scoped_revision(monkeypatch):
    formula = "TEXT = 'example'\nmsgid = 'example.raw.1'\n"
    candidate = {
        "parser_id": "example.raw",
        "family": "example",
        "case_id": "case-xp",
        "formula_sha256": "a" * 64,
        "formula": formula,
    }
    monkeypatch.setattr(api.runtime, "ensure_schema", lambda: None)
    monkeypatch.setattr(
        mp_cases,
        "validated_formula",
        lambda formula_sha256, parser_id: candidate if (formula_sha256, parser_id) == ("a" * 64, "example.raw") else None,
    )
    client = TestClient(api.create_app(settings(target_mode="mp"), worker_enabled=False))
    with client:
        found = client.get(f"/v1/formulas/{'a' * 64}", params={"parser_id": "example.raw"})
        missing = client.get(f"/v1/formulas/{'b' * 64}", params={"parser_id": "example.raw"})
    assert found.status_code == 200
    assert found.json()["formula"] == formula
    assert found.json()["parser_id"] == "example.raw"
    assert missing.status_code == 404
    assert missing.json()["detail"]["error"] == "case_not_found"


def test_formula_read_is_rejected_for_native_target(monkeypatch):
    client = client_for(monkeypatch, settings())
    with client:
        response = client.get(f"/v1/formulas/{'a' * 64}", params={"parser_id": "example.raw"})
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "mp_only_operation"


def test_trace_and_feedback_read_models_hide_host_paths(monkeypatch):
    client = client_for(monkeypatch, settings())
    monkeypatch.setattr(api.runtime, "list_observation_traces", lambda **kwargs: [{
        "trace_id": "trace-1",
        "status": "succeeded",
        "path": "private/path.jsonl",
    }])
    monkeypatch.setattr(api.runtime, "get_observation_trace", lambda _: {
        "trace_id": "trace-1",
        "status": "succeeded",
        "path": "private/path.jsonl",
        "content": "{}\n",
    })
    monkeypatch.setattr(api.runtime, "list_feedback", lambda **kwargs: [])
    with client:
        listed = client.get("/v1/traces")
        detail = client.get("/v1/traces/trace-1")
        feedback = client.get("/v1/feedback")
    assert listed.json()["items"] == [{"trace_id": "trace-1", "status": "succeeded"}]
    assert detail.json()["trace"] == {"trace_id": "trace-1", "status": "succeeded", "content": "{}\n"}
    assert "private/path" not in listed.text + detail.text
    assert feedback.json()["total"] == 0


def test_missing_trace_and_analysis_are_typed_404(monkeypatch):
    client = client_for(monkeypatch, settings())
    monkeypatch.setattr(api.runtime, "get_observation_trace", lambda _: None)
    monkeypatch.setattr(api.runtime, "get_analysis_run", lambda _: None)
    with client:
        trace = client.get("/v1/traces/missing")
        analysis = client.get("/v1/analysis/runs/missing")
    assert trace.status_code == 404
    assert trace.json()["detail"]["error"] == "observation_trace_not_found"
    assert analysis.status_code == 404
    assert analysis.json()["detail"]["error"] == "analysis_run_not_found"


@pytest.mark.mp
def test_api_token_and_sanitized_config(monkeypatch):
    configured = settings(api_bearer_token="expected", target_mode="mp")
    client = client_for(monkeypatch, configured)
    with client:
        assert client.post("/v1/observations", json={"raw": "x"}).status_code == 401
        response = client.get("/v1/config", headers={"Authorization": "Bearer expected"})
    assert response.status_code == 200
    public = response.json()["settings"]
    assert public["target_mode"] == "mp"
    assert public["database_url"] == "<redacted>"
    assert public["api_bearer_token"] is True


def test_raw_budget_is_enforced_before_enqueue(monkeypatch):
    client = client_for(monkeypatch, settings(max_raw_chars=4))
    monkeypatch.setattr(
        api.ingest,
        "enqueue_raw",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("enqueue must not run")),
    )
    with client:
        response = client.post("/v1/observations", json={"raw": "12345"})
    assert response.status_code == 413
    assert response.json()["detail"]["error"] == "resource_limit:max_raw_chars"


def test_real_persistent_roundtrip_without_worker(postgres_registry):
    configured = Settings.from_env().model_copy(update={"api_worker_enabled": False})
    with TestClient(api.create_app(configured, worker_enabled=False)) as client:
        response = client.post("/v1/observations", json={"raw": "real API database roundtrip"})
        assert response.status_code == 200
        identifier = response.json()["observation"]["ingestion_id"]
        fetched = client.get(f"/v1/observations/{identifier}")
    assert fetched.status_code == 200
    assert fetched.json()["observation"]["status"] == "pending"
    assert fetched.json()["observation"]["target_mode"] == "native"


def test_config_redacts_all_urls_and_query_credentials():
    configured = settings(
        ai_base_url="https://user:ai-secret@example.test/v1?api_key=query-secret",
        embedding_base_url="https://embed-secret@example.test/v1",
        searxng_base_url="http://search-secret@example.test/search",
    )
    public = configured.public_dict()
    assert public["database_url"] == "<redacted>"
    assert public["ai_base_url"] == "<redacted>"
    assert public["embedding_base_url"] == "<redacted>"
    assert public["searxng_base_url"] == "<redacted>"
    for secret in ("secret", "ai-secret", "query-secret", "embed-secret", "search-secret"):
        assert secret not in str(public)


def test_missing_observation_is_a_typed_404(monkeypatch):
    client = client_for(monkeypatch, settings())
    monkeypatch.setattr(api.runtime, "get_ingestion", lambda _: None)
    with client:
        response = client.get("/v1/observations/missing")
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "ingestion_not_found"


def test_requirement_api_uses_owned_models_and_revision_guard(monkeypatch):
    monkeypatch.setattr(api.runtime, "ensure_schema", lambda: None)
    captured = {}

    def create(requirement):
        captured["create"] = requirement
        return {"ok": True, "requirement": requirement.model_dump(mode="json")}

    def execute(requirement_id, **kwargs):
        captured["execute"] = {"requirement_id": requirement_id, **kwargs}
        return {"ok": True, "requirement": captured["create"].model_dump(mode="json")}

    monkeypatch.setattr(api.requirement_service, "create_requirement", create)
    monkeypatch.setattr(api.requirement_service, "execute_requirement", execute)
    monkeypatch.setattr(api.requirement_service, "get_requirement", lambda requirement_id: None)
    app = api.create_app(settings(), worker_enabled=False)
    payload = {
        "parent_requirement_id": "parent-1",
        "causation_ids": ["root-1", "parent-1"],
        "parser_id": "custom.event",
        "field": "message",
        "expected_contract": {"type": "string"},
        "evidence": ["raw message"],
        "golden_tests": [{"raw": "raw message", "expected": {"message": "raw message"}}],
        "base_parser_release": 0,
    }
    runtime_run_id = "b" * 32
    with TestClient(app) as client:
        created = client.post("/v1/requirements", json=payload, headers={"X-Runtime-Run-Id": runtime_run_id})
        executed = client.post("/v1/requirements/abc/execute", json={"expected_revision": 3})
        missing = client.get("/v1/requirements/missing")
        invalid = client.post("/v1/requirements", json={**payload, "status": "succeeded"})
        conflict = client.post(
            "/v1/requirements",
            json={**payload, "runtime_run_id": "a" * 32},
            headers={"X-Runtime-Run-Id": runtime_run_id},
        )
    assert created.status_code == 200, created.text
    assert executed.status_code == 200, executed.text
    assert captured["create"].sender == "normalization"
    assert captured["create"].recipient == "parser"
    assert captured["create"].runtime_run_id == runtime_run_id
    assert captured["create"].status == "pending"
    assert captured["create"].readback_evidence is None
    assert captured["execute"]["requirement_id"] == "abc"
    assert captured["execute"]["expected_revision"] == 3
    assert missing.status_code == 404
    assert missing.json()["detail"]["error"] == "requirement_not_found"
    assert invalid.status_code == 422
    assert conflict.status_code == 200
    assert conflict.json()["error"] == "requirement_conflict"
