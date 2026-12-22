"""HTTP boundary for deterministic normalization without a live LLM."""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from normalization_agent.config import ApiSettings
from normalization_agent.entrypoints.api import create_app


class FakeNormalizationService:
    def __init__(self):
        self.parser_snapshot = SimpleNamespace(version=7)
        self.snapshot = SimpleNamespace(version=3)
        self.calls = []

    def status(self):
        return {"ok": True, "release": 3, "parser_release": 7}

    def start_case(self, parser_id, raw, context):
        return {"case_id": "case-1", "parser_id": parser_id, "raw": raw, "context": context}

    def feedback(self, status="open"):
        return {"ok": True, "items": [], "total": 0}

    def normalize(self, parser_id, raw, context, *, captures=None, trace=None):
        self.calls.append((parser_id, raw, context, captures, trace))
        return {
            "ok": True,
            "parser_id": parser_id,
            "raw": raw,
            "context": context,
            "captures": captures or {},
            "normalized": {"event_message": raw},
            "lineage": [],
            "unused_captures": {},
            "errors": [],
            "parser_trace": trace or [],
        }


def test_normalize_accepts_parser_output_and_pins_both_releases():
    service = FakeNormalizationService()
    with TestClient(create_app(ApiSettings(), normalization_service=service)) as client:
        response = client.post("/v1/normalize", json={
            "raw": "known",
            "parser_id": "custom.event",
            "context": {"timezone": "UTC"},
            "parser_release": 7,
            "captures": {"message": "known"},
            "trace": [],
        })
    assert response.status_code == 200
    body = response.json()
    assert body["normalized"] == {"event_message": "known"}
    assert body["parser_release"] == 7
    assert body["normalization_release"] == 3
    assert service.calls == [(
        "custom.event",
        "known",
        {"timezone": "UTC"},
        {"message": "known"},
        [],
    )]


def test_normalize_rejects_stale_parser_release_before_execution():
    service = FakeNormalizationService()
    with TestClient(create_app(ApiSettings(), normalization_service=service)) as client:
        response = client.post("/v1/normalize", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 6,
        })
    assert response.status_code == 200
    assert response.json()["errors"] == ["parser_release_mismatch:expected=7:actual=6"]
    assert service.calls == []


def test_research_uses_gated_save_publish_and_replays_result(monkeypatch):
    service = FakeNormalizationService()
    calls = []
    monkeypatch.setattr("normalization_agent.entrypoints.api.normalization_work", lambda snapshot, parser_id: {})

    def runner(message, raw, parser_id, work, **kwargs):
        calls.append(kwargs)
        return {
            "ok": True,
            "research_id": 21,
            "response": {"decision": "new_profile"},
            "publish": {"ok": True, "version": 4},
        }

    with TestClient(create_app(
        ApiSettings(),
        normalization_service=service,
        research_runner=runner,
    )) as client:
        response = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "context": {"timezone": "UTC"},
            "parser_release": 7,
        })
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["normalization"]["normalized"] == {"event_message": "known"}
    assert response.json()["decision"] == "new_profile"
    assert calls[0]["allow_save"] is True
    assert calls[0]["allow_publish"] is True
    assert calls[0]["case_id"] == "case-1"


def test_research_failure_and_replay_failure_are_explicit(monkeypatch):
    monkeypatch.setattr("normalization_agent.entrypoints.api.normalization_work", lambda snapshot, parser_id: {})
    service = FakeNormalizationService()
    with TestClient(create_app(
        ApiSettings(),
        normalization_service=service,
        research_runner=lambda *args, **kwargs: {"ok": False, "error": "research_blocked"},
    )) as client:
        blocked = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 7,
        })
    assert blocked.json()["error"] == "research_blocked"

    class FailedReplay(FakeNormalizationService):
        def normalize(self, *args, **kwargs):
            return {"ok": False, "errors": ["normalization_profile_not_found"]}

    with TestClient(create_app(
        ApiSettings(),
        normalization_service=FailedReplay(),
        research_runner=lambda *args, **kwargs: {"ok": True, "research_id": 22},
    )) as client:
        failed = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 7,
        })
    assert failed.json()["error"] == "normalization_authoring_replay_failed"


def test_research_exception_is_a_typed_failure(monkeypatch):
    monkeypatch.setattr("normalization_agent.entrypoints.api.normalization_work", lambda snapshot, parser_id: {})

    def failed(*args, **kwargs):
        raise RuntimeError("provider secret")

    with TestClient(create_app(
        ApiSettings(),
        normalization_service=FakeNormalizationService(),
        research_runner=failed,
    )) as client:
        response = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 7,
        })
    assert response.json()["error"] == "normalization_authoring_failed"
    assert "provider secret" not in response.text


def test_ready_reports_database_failure():
    class FailAfterStartup(FakeNormalizationService):
        def __init__(self):
            super().__init__()
            self.status_calls = 0

        def status(self):
            self.status_calls += 1
            if self.status_calls > 1:
                raise RuntimeError("offline")
            return super().status()

    service = FailAfterStartup()
    with TestClient(create_app(ApiSettings(), normalization_service=service)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "database_not_ready"


def test_api_requires_configured_bearer_token():
    service = FakeNormalizationService()
    settings = ApiSettings(bearer_token="expected")
    with TestClient(create_app(settings, normalization_service=service)) as client:
        denied = client.post("/v1/normalize", json={"raw": "known", "parser_id": "custom.event"})
        allowed = client.get("/v1/config", headers={"Authorization": "Bearer expected"})
    assert denied.status_code == 401
    assert denied.json()["detail"]["error"] == "api_unauthorized"
    assert allowed.status_code == 200
    assert allowed.json()["settings"]["bearer_token"] is True
