"""HTTP boundary for deterministic taxonomy mapping without provider I/O."""

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from taxonomy_agent.config import ApiSettings
from taxonomy_agent.domain.models.mapping import MappingResult
from taxonomy_agent.entrypoints.api import create_app


@pytest.fixture(autouse=True)
def fake_trace_writes(monkeypatch):
    monkeypatch.setattr(
        "taxonomy_agent.entrypoints.api.trace_service.save_from_file",
        lambda **kwargs: {"trace_id": kwargs["trace_id"]},
    )


class FakeTaxonomyService:
    taxonomy = "mp_siem_28.0"

    def __init__(self):
        self.calls = []
        self.status_calls = 0

    def status(self):
        self.status_calls += 1
        return {"ok": True, "release": 4, "taxonomy": self.taxonomy}

    def load_active(self):
        return SimpleNamespace(version=4)

    def feedback(self, status="open"):
        return {"ok": True, "items": [], "total": 0}

    def map_normalized(self, normalization, *, parser_release, normalization_release):
        self.calls.append((normalization, parser_release, normalization_release))
        return MappingResult(
            ok=True,
            event={"msgid": "603"},
            lineage=[],
            errors=[],
            unmapped_normalized=[],
        )


def normalization():
    return {
        "ok": True,
        "parser_id": "rubackup.603.pool_group_deleted",
        "raw": "raw",
        "context": {},
        "captures": {},
        "normalized": {"event_message_id": "603"},
        "lineage": [],
        "unused_captures": {},
        "errors": [],
        "parser_trace": [],
    }


def test_map_accepts_existing_normalization_result():
    service = FakeTaxonomyService()
    settings = ApiSettings(taxonomy="mp_siem_28.0")
    with TestClient(create_app(settings, taxonomy_service=service)) as client:
        response = client.post("/v1/map", json={
            "normalization": normalization(),
            "parser_release": 2,
            "normalization_release": 3,
        })
    assert response.status_code == 200
    assert response.json()["event"] == {"msgid": "603"}
    assert response.json()["taxonomy_release"] == 4
    assert service.calls[0][0].parser_id == "rubackup.603.pool_group_deleted"
    assert service.calls[0][0].normalized == {"event_message_id": "603"}
    assert service.calls[0][1:] == (2, 3)


def test_research_uses_gated_save_publish_and_replays_mapping(tmp_path):
    service = FakeTaxonomyService()
    calls = []

    def runner(runtime, parser_id, raw, **kwargs):
        calls.append(kwargs)
        return {
            "ok": True,
            "case": {"case_id": "case-1"},
            "research_id": 31,
            "response": {"decision": "new_mapping"},
            "publish": {"ok": True, "version": 4},
        }

    settings = ApiSettings(taxonomy="mp_siem_28.0", trace_dir=str(tmp_path))
    runtime_run_id = "c" * 32
    with TestClient(create_app(settings, taxonomy_service=service, research_runner=runner)) as client:
        response = client.post(
            "/v1/research",
            json={
                "normalization": normalization(),
                "parser_release": 2,
                "normalization_release": 3,
                "context": {"timezone": "UTC"},
            },
            headers={"X-Runtime-Run-Id": runtime_run_id},
        )
    assert response.status_code == 200
    assert response.json()["runtime_run_id"] == runtime_run_id
    assert response.headers["x-runtime-run-id"] == runtime_run_id
    trace_file = next(tmp_path.glob("*.jsonl"))
    trace_start = json.loads(trace_file.read_text(encoding="utf-8").splitlines()[0])
    assert trace_start["runtime_run_id"] == runtime_run_id
    assert response.json()["mapping"]["event"] == {"msgid": "603"}
    assert response.json()["decision"] == "new_mapping"
    assert calls[0]["create_case"] is True
    assert calls[0]["allow_save"] is True
    assert calls[0]["allow_publish"] is True


def test_stale_mapping_requires_successful_maintenance_before_research(tmp_path):
    class StaleService(FakeTaxonomyService):
        def load_active(self):
            return SimpleNamespace(version=4, mappings=[SimpleNamespace(
                parser_id="custom.old",
                normalization_release=1,
            )])

        def refresh_normalization_release(self):
            return {"ok": False, "error": "taxonomy_maintenance_failed"}

    settings = ApiSettings(taxonomy="mp_siem_28.0", trace_dir=str(tmp_path))
    with TestClient(create_app(
        settings,
        taxonomy_service=StaleService(),
        research_runner=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("research must not run")),
    )) as client:
        response = client.post("/v1/research", json={
            "normalization": normalization(),
            "parser_release": 2,
            "normalization_release": 3,
        })
    assert response.json()["error"] == "taxonomy_maintenance_failed"


def test_research_failure_and_replay_failure_are_explicit(tmp_path):
    settings = ApiSettings(taxonomy="mp_siem_28.0", trace_dir=str(tmp_path))
    with TestClient(create_app(
        settings,
        taxonomy_service=FakeTaxonomyService(),
        research_runner=lambda *args, **kwargs: {"ok": False, "error": "research_blocked"},
    )) as client:
        blocked = client.post("/v1/research", json={
            "normalization": normalization(),
            "parser_release": 2,
            "normalization_release": 3,
        })
    assert blocked.json()["error"] == "research_blocked"

    class FailedReplay(FakeTaxonomyService):
        def map_normalized(self, *args, **kwargs):
            return MappingResult(
                ok=False,
                event={},
                lineage=[],
                errors=["taxonomy_mapping_not_found:rubackup.603.pool_group_deleted:3"],
                unmapped_normalized=[],
            )

    with TestClient(create_app(
        settings,
        taxonomy_service=FailedReplay(),
        research_runner=lambda *args, **kwargs: {"ok": True, "case": {"case_id": "case-2"}},
    )) as client:
        failed = client.post("/v1/research", json={
            "normalization": normalization(),
            "parser_release": 2,
            "normalization_release": 3,
        })
    assert failed.json()["error"] == "taxonomy_authoring_replay_failed"


def test_research_exception_is_a_typed_failure(tmp_path):
    def failed(*args, **kwargs):
        raise RuntimeError("provider secret")

    settings = ApiSettings(taxonomy="mp_siem_28.0", trace_dir=str(tmp_path))
    with TestClient(create_app(
        settings,
        taxonomy_service=FakeTaxonomyService(),
        research_runner=failed,
    )) as client:
        response = client.post("/v1/research", json={
            "normalization": normalization(),
            "parser_release": 2,
            "normalization_release": 3,
        })
    assert response.json()["error"] == "taxonomy_authoring_failed"
    assert "provider secret" not in response.text


def test_missing_trace_is_a_typed_404(monkeypatch, tmp_path):
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{(tmp_path / 'traces.db').as_posix()}")
    service = FakeTaxonomyService()
    settings = ApiSettings(taxonomy="mp_siem_28.0")
    with TestClient(create_app(settings, taxonomy_service=service)) as client:
        response = client.get("/v1/traces/missing")
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "taxonomy_trace_not_found"


def test_analysis_uses_selected_taxonomy_reference(monkeypatch):
    service = FakeTaxonomyService()
    captured = {}
    monkeypatch.setattr(
        "taxonomy_agent.entrypoints.api.analysis_service.maybe_run",
        lambda **kwargs: captured.update(kwargs) or {"ok": True},
    )
    settings = ApiSettings(taxonomy="mp_siem_28.0")
    runtime_run_id = "d" * 32
    with TestClient(create_app(settings, taxonomy_service=service)) as client:
        response = client.post("/v1/analysis/run?force=true", headers={"X-Runtime-Run-Id": runtime_run_id})
    assert response.status_code == 200
    assert captured["taxonomy"] == "mp_siem_28.0"
    assert captured["runtime_run_id"] == runtime_run_id
    assert captured["force"] is True


def test_missing_analysis_run_is_a_typed_404(monkeypatch):
    service = FakeTaxonomyService()
    monkeypatch.setattr("taxonomy_agent.entrypoints.api.analysis_service.get_analysis_run", lambda _: None)
    settings = ApiSettings(taxonomy="mp_siem_28.0")
    with TestClient(create_app(settings, taxonomy_service=service)) as client:
        response = client.get("/v1/analysis/runs/missing")
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "taxonomy_analysis_run_not_found"


def test_ready_reports_database_failure():
    class FailAfterStartup(FakeTaxonomyService):
        def status(self):
            self.status_calls += 1
            if self.status_calls > 1:
                raise RuntimeError("offline")
            return super().status()

    service = FailAfterStartup()
    settings = ApiSettings(taxonomy="mp_siem_28.0")
    with TestClient(create_app(settings, taxonomy_service=service)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "database_not_ready"


def test_api_requires_configured_bearer_token():
    service = FakeTaxonomyService()
    settings = ApiSettings(taxonomy="mp_siem_28.0", bearer_token="expected")
    with TestClient(create_app(settings, taxonomy_service=service)) as client:
        denied = client.post("/v1/map", json={
            "normalization": normalization(),
            "parser_release": 2,
            "normalization_release": 3,
        })
        allowed = client.get("/v1/config", headers={"Authorization": "Bearer expected"})
    assert denied.status_code == 401
    assert denied.json()["detail"]["error"] == "api_unauthorized"
    assert allowed.status_code == 200
    assert allowed.json()["settings"]["bearer_token"] is True
