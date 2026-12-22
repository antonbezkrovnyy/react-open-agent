"""HTTP boundary for deterministic taxonomy mapping without provider I/O."""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from taxonomy_agent.config import ApiSettings
from taxonomy_agent.domain.models.mapping import MappingResult
from taxonomy_agent.entrypoints.api import create_app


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
    with TestClient(create_app(settings, taxonomy_service=service, research_runner=runner)) as client:
        response = client.post("/v1/research", json={
            "normalization": normalization(),
            "parser_release": 2,
            "normalization_release": 3,
            "context": {"timezone": "UTC"},
        })
    assert response.status_code == 200
    assert response.json()["mapping"]["event"] == {"msgid": "603"}
    assert response.json()["decision"] == "new_mapping"
    assert calls[0]["create_case"] is True
    assert calls[0]["allow_save"] is True
    assert calls[0]["allow_publish"] is True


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
