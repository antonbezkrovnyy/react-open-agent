"""HTTP boundary for deterministic normalization without a live LLM."""

from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from normalization_agent.config import ApiSettings
from normalization_agent.entrypoints.api import create_app


@pytest.fixture(autouse=True)
def fake_trace_writes(monkeypatch):
    monkeypatch.setattr(
        "normalization_agent.entrypoints.api.trace_service.save_from_file",
        lambda **kwargs: {"trace_id": kwargs["trace_id"]},
    )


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

    runtime_run_id = "b" * 32
    with TestClient(create_app(
        ApiSettings(),
        normalization_service=service,
        research_runner=runner,
    )) as client:
        response = client.post(
            "/v1/research",
            json={
                "raw": "known",
                "parser_id": "custom.event",
                "context": {"timezone": "UTC"},
                "parser_release": 7,
            },
            headers={"X-Runtime-Run-Id": runtime_run_id},
        )
    assert response.status_code == 200
    assert response.json()["runtime_run_id"] == runtime_run_id
    assert response.headers["x-runtime-run-id"] == runtime_run_id
    assert calls[0]["trajectory"].context["runtime_run_id"] == runtime_run_id
    assert response.json()["ok"] is True
    assert response.json()["normalization"]["normalized"] == {"event_message": "known"}
    assert response.json()["decision"] == "new_profile"
    assert calls[0]["allow_save"] is True
    assert calls[0]["allow_publish"] is True
    assert calls[0]["case_id"] == "case-1"


def test_stale_profiles_require_successful_dream_before_research(monkeypatch):
    class StaleService(FakeNormalizationService):
        def __init__(self, maintenance_ok):
            super().__init__()
            self.parser_snapshot = SimpleNamespace(version=2)
            self.snapshot = SimpleNamespace(
                version=1,
                normalization_profiles=[SimpleNamespace(parser_id="custom.old", parser_release=1)],
            )
            self.maintenance_ok = maintenance_ok
            self.dream_calls = []

        def dream(self, apply, force, runner):
            self.dream_calls.append((apply, force, runner))
            if self.maintenance_ok:
                self.snapshot.version = 2
            return {"application": {"ok": self.maintenance_ok}}

    monkeypatch.setattr("normalization_agent.entrypoints.api.normalization_work", lambda snapshot, parser_id: {})
    service = StaleService(maintenance_ok=True)
    with TestClient(create_app(
        ApiSettings(),
        normalization_service=service,
        research_runner=lambda *args, **kwargs: {"ok": True},
    )) as client:
        response = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 2,
        })
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["normalization"]["normalization_release"] == 2
    assert len(service.dream_calls) == 1
    assert service.dream_calls[0][0:2] == (True, True)

    failed = StaleService(maintenance_ok=False)
    with TestClient(create_app(
        ApiSettings(),
        normalization_service=failed,
        research_runner=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("research must not run")),
    )) as client:
        response = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 2,
        })
    assert response.json()["error"] == "normalization_maintenance_failed"


def test_refresh_parser_pins_maintenance_is_explicit():
    class StaleService(FakeNormalizationService):
        def __init__(self, maintenance_ok):
            super().__init__()
            self.parser_snapshot = SimpleNamespace(version=2)
            self.snapshot = SimpleNamespace(
                version=1,
                normalization_profiles=[SimpleNamespace(parser_id="custom.old", parser_release=1)],
            )
            self.maintenance_ok = maintenance_ok
            self.dream_calls = []

        def dream(self, apply, force, runner):
            self.dream_calls.append((apply, force, runner))
            if self.maintenance_ok:
                self.snapshot.version = 2
            return {"application": {"ok": self.maintenance_ok}}

    runtime_run_id = "f" * 32
    refreshed = StaleService(maintenance_ok=True)
    with TestClient(create_app(ApiSettings(), normalization_service=refreshed)) as client:
        response = client.post(
            "/v1/maintenance/refresh-parser-pins",
            headers={"X-Runtime-Run-Id": runtime_run_id},
        )
    assert response.json()["ok"] is True
    assert response.json()["status"] == "refreshed"
    assert response.json()["active_release"] == 2
    assert response.json()["refreshed_profiles"] == ["custom.old"]
    assert response.json()["runtime_run_id"] == runtime_run_id
    assert len(refreshed.dream_calls) == 1
    assert refreshed.dream_calls[0][0:2] == (True, True)

    failed = StaleService(maintenance_ok=False)
    with TestClient(create_app(ApiSettings(), normalization_service=failed)) as client:
        rejected = client.post("/v1/maintenance/refresh-parser-pins")
    assert rejected.json()["error"] == "normalization_maintenance_failed"

    with TestClient(create_app(ApiSettings(), normalization_service=FakeNormalizationService())) as client:
        unchanged = client.post("/v1/maintenance/refresh-parser-pins")
    assert unchanged.json()["ok"] is True
    assert unchanged.json()["status"] == "unchanged"
    assert unchanged.json()["refreshed_profiles"] == []


def test_process_mode_is_propagated_to_research(monkeypatch):
    service = FakeNormalizationService()
    calls = []
    monkeypatch.setattr("normalization_agent.entrypoints.api.normalization_work", lambda snapshot, parser_id: {})
    with TestClient(create_app(
        ApiSettings(mode="mp"),
        normalization_service=service,
        research_runner=lambda *args, **kwargs: calls.append(kwargs) or {"ok": True},
    )) as client:
        response = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 7,
        })
    assert response.status_code == 200
    assert calls[0]["target_mode"] == "mp"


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


def test_missing_trace_is_a_typed_404(monkeypatch, tmp_path):
    monkeypatch.setenv("NORMALIZATION_DATABASE_URL", f"sqlite:///{(tmp_path / 'traces.db').as_posix()}")
    service = FakeNormalizationService()
    with TestClient(create_app(ApiSettings(), normalization_service=service)) as client:
        response = client.get("/v1/traces/missing")
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "normalization_trace_not_found"


def test_missing_analysis_run_is_a_typed_404(monkeypatch):
    service = FakeNormalizationService()
    monkeypatch.setattr("normalization_agent.entrypoints.api.analysis_service.get_analysis_run", lambda _: None)
    with TestClient(create_app(ApiSettings(), normalization_service=service)) as client:
        response = client.get("/v1/analysis/runs/missing")
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "normalization_analysis_run_not_found"


def test_ready_reports_selected_target_mode():
    with TestClient(create_app(ApiSettings(), normalization_service=FakeNormalizationService())) as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["target_mode"] == "native"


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


def test_transformation_api_uses_owned_models_and_revision_guard(monkeypatch):
    captured = {}

    def create(requirement):
        captured["create"] = requirement
        return {"ok": True, "requirement": requirement.model_dump(mode="json")}

    def execute(requirement_id, **kwargs):
        captured["execute"] = {"requirement_id": requirement_id, **kwargs}
        return {"ok": True, "requirement": captured["create"].model_dump(mode="json")}

    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.create_requirement", create)
    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.execute_requirement", execute)
    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.get_requirement", lambda requirement_id: None)
    payload = {
        "parent_requirement_id": "taxonomy-root",
        "causation_ids": ["taxonomy-root"],
        "parser_id": "custom.event",
        "semantic_capability": "source.ip",
        "expected_contract": {"type": "ip"},
        "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
        "base_parser_release": 0,
        "base_normalization_release": 0,
    }
    runtime_run_id = "c" * 32
    with TestClient(create_app(ApiSettings(), normalization_service=FakeNormalizationService())) as client:
        created = client.post("/v1/requirements", json=payload, headers={"X-Runtime-Run-Id": runtime_run_id})
        executed = client.post("/v1/requirements/abc/execute", json={"expected_revision": 4})
        missing = client.get("/v1/requirements/missing")
        invalid = client.post("/v1/requirements", json={**payload, "status": "succeeded"})
    assert created.status_code == 200, created.text
    assert executed.status_code == 200, executed.text
    assert captured["create"].sender == "taxonomy"
    assert captured["create"].recipient == "normalization"
    assert captured["create"].runtime_run_id == runtime_run_id
    assert captured["create"].status == "pending"
    assert captured["create"].readback_evidence is None
    assert captured["execute"]["requirement_id"] == "abc"
    assert captured["execute"]["expected_revision"] == 4
    assert missing.status_code == 404
    assert missing.json()["detail"]["error"] == "requirement_not_found"
    assert invalid.status_code == 422
