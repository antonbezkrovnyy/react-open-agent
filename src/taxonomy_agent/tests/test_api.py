"""HTTP boundary for deterministic taxonomy mapping without provider I/O."""

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from taxonomy_agent.config import ApiSettings
from taxonomy_agent.domain.models.mapping import MappingResult
from taxonomy_agent.domain.models.requirements import SemanticRequirement
from taxonomy_agent.entrypoints.api import create_app


pytestmark = [pytest.mark.mp, pytest.mark.reference_mp_siem_28_0]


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
    settings = ApiSettings(mode="mp", target_mode="native", taxonomy="mp_siem_28.0")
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


def test_mp_map_requires_formula_revision_and_builds_mp_runtime(monkeypatch):
    service = FakeTaxonomyService()
    calls = []
    monkeypatch.setattr("taxonomy_agent.entrypoints.api.RuntimeMpTaxonomy", lambda **kwargs: service)

    def build(**kwargs):
        calls.append(kwargs)
        return service, None

    monkeypatch.setattr("taxonomy_agent.entrypoints.api.build_mp_taxonomy_service", build)
    monkeypatch.setattr(
        "taxonomy_agent.entrypoints.api.mp_artifact_service.list_mp_artifacts",
        lambda **kwargs: [{"taxonomy_release": 4}],
    )
    settings = ApiSettings(mode="mp", target_mode="mp", taxonomy="mp_siem_28.0")
    with TestClient(create_app(settings)) as client:
        missing = client.post("/v1/map", json={
            "normalization": normalization(),
            "parser_release": 2,
            "normalization_release": 3,
        })
        mapped = client.post("/v1/map", json={
            "normalization": normalization(),
            "parser_release": 2,
            "normalization_release": 3,
            "parser_formula_sha256": "a" * 64,
        })
    assert missing.json()["error"] == "invalid_tool_arguments"
    assert mapped.status_code == 200
    assert mapped.json()["ok"] is True
    assert calls[0]["formula_sha256"] == "a" * 64
    assert calls[0]["current_observation"] is None


def test_ready_reports_mode_and_explicit_controller_target():
    with TestClient(create_app(
        ApiSettings(mode="mp", target_mode="native"),
        taxonomy_service=FakeTaxonomyService(),
    )) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["mode"] == "mp"
    assert response.json()["target_mode"] == "native"


def test_semantic_discovery_endpoint_is_read_only_and_correlated():
    class DiscoveryService(FakeTaxonomyService):
        def __init__(self):
            super().__init__()
            self.discovery_calls = []

        def discover_semantic_input(self, normalization, *, parser_release, normalization_release):
            self.discovery_calls.append((normalization, parser_release, normalization_release))
            return {"ok": False, "error": "taxonomy_semantic_input_not_proven", "capabilities": []}

    service = DiscoveryService()
    runtime_run_id = "a" * 32
    with TestClient(create_app(ApiSettings(mode="mp", target_mode="native"), taxonomy_service=service)) as client:
        response = client.post(
            "/v1/requirements/discover",
            json={
                "normalization": normalization(),
                "parser_release": 2,
                "normalization_release": 3,
            },
            headers={"X-Runtime-Run-Id": runtime_run_id},
        )
    assert response.status_code == 200
    assert response.json()["error"] == "taxonomy_semantic_input_not_proven"
    assert response.json()["runtime_run_id"] == runtime_run_id
    assert service.calls == []
    assert len(service.discovery_calls) == 1


def test_research_uses_gated_save_publish_and_replays_mapping(tmp_path):
    service = FakeTaxonomyService()
    calls = []

    def runner(parser_id, raw, **kwargs):
        calls.append(kwargs)
        return {
            "ok": True,
            "case": {"case_id": "case-1"},
            "research_id": 31,
            "response": {"decision": "new_mapping"},
            "publish": {"ok": True, "version": 4},
        }

    settings = ApiSettings(mode="mp", target_mode="native", taxonomy="mp_siem_28.0", trace_dir=str(tmp_path))
    runtime_run_id = "c" * 32
    with TestClient(create_app(settings, taxonomy_service=service, research_runner=runner)) as client:
        response = client.post(
            "/v1/research",
            json={
                "normalization": {**normalization(), "context": {"timezone": "UTC"}},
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
    assert calls[0]["context"]["timezone"] == "UTC"


def test_research_rejects_conflicting_normalization_context(tmp_path):
    with TestClient(create_app(
        ApiSettings(mode="mp", target_mode="native", trace_dir=str(tmp_path)),
        taxonomy_service=FakeTaxonomyService(),
        research_runner=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("research must not run")),
    )) as client:
        response = client.post("/v1/research", json={
            "normalization": normalization(),
            "parser_release": 2,
            "normalization_release": 3,
            "context": {"timezone": "UTC"},
        })
    assert response.json()["ok"] is False
    assert response.json()["error"] == "normalization_context_mismatch"


def test_stale_mapping_requires_successful_maintenance_before_research(tmp_path):
    class StaleService(FakeTaxonomyService):
        def load_active(self):
            return SimpleNamespace(version=4, mappings=[SimpleNamespace(
                parser_id="custom.old",
                normalization_release=1,
            )])

        def refresh_normalization_release(self):
            return {"ok": False, "error": "taxonomy_maintenance_failed"}

    settings = ApiSettings(mode="mp", target_mode="native", taxonomy="mp_siem_28.0", trace_dir=str(tmp_path))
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
    settings = ApiSettings(mode="mp", target_mode="native", taxonomy="mp_siem_28.0", trace_dir=str(tmp_path))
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

    settings = ApiSettings(mode="mp", target_mode="native", taxonomy="mp_siem_28.0", trace_dir=str(tmp_path))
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
    service = FakeTaxonomyService()
    settings = ApiSettings(mode="mp", target_mode="native", taxonomy="mp_siem_28.0")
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
    settings = ApiSettings(mode="mp", target_mode="native", taxonomy="mp_siem_28.0")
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
    settings = ApiSettings(mode="mp", target_mode="native", taxonomy="mp_siem_28.0")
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
    settings = ApiSettings(mode="mp", target_mode="native", taxonomy="mp_siem_28.0")
    with TestClient(create_app(settings, taxonomy_service=service)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "database_not_ready"


def test_api_requires_configured_bearer_token():
    service = FakeTaxonomyService()
    settings = ApiSettings(mode="mp", target_mode="native", taxonomy="mp_siem_28.0", bearer_token="expected")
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


def test_semantic_requirement_api_uses_owned_models_and_revision_guard(monkeypatch):
    captured = {}

    def create(requirement):
        captured["create"] = requirement
        return {"ok": True, "requirement": requirement.model_dump(mode="json")}

    def execute(requirement_id, **kwargs):
        captured["execute"] = {"requirement_id": requirement_id, **kwargs}
        return {"ok": True, "requirement": captured["create"].model_dump(mode="json")}

    monkeypatch.setattr("taxonomy_agent.entrypoints.api.requirement_service.create_requirement", create)
    monkeypatch.setattr("taxonomy_agent.entrypoints.api.requirement_service.execute_requirement", execute)
    monkeypatch.setattr("taxonomy_agent.entrypoints.api.requirement_service.get_requirement", lambda requirement_id: None)
    payload = {
        "causation_ids": [],
        "parser_id": "custom.event",
        "semantic_capability": "source.ip",
        "expected_contract": {"type": "ip"},
        "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
        "base_parser_release": 0,
        "base_normalization_release": 0,
        "base_taxonomy_release": 0,
    }
    runtime_run_id = "e" * 32
    with TestClient(create_app(ApiSettings(mode="mp", target_mode="native"), taxonomy_service=FakeTaxonomyService())) as client:
        created = client.post("/v1/requirements", json=payload, headers={"X-Runtime-Run-Id": runtime_run_id})
        executed = client.post("/v1/requirements/abc/execute", json={"expected_revision": 5})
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
    assert captured["execute"]["expected_revision"] == 5
    assert missing.status_code == 404
    assert missing.json()["detail"]["error"] == "requirement_not_found"
    assert invalid.status_code == 422


def test_semantic_research_requires_normalization_maintenance(monkeypatch, tmp_path):
    current = SemanticRequirement(
        runtime_run_id="f" * 32,
        parser_id="custom.event",
        semantic_capability="source.ip",
        expected_contract={"type": "ip"},
        evidence=[{"raw": "raw message", "value": "192.0.2.10"}],
        base_parser_release=1,
        base_normalization_release=1,
        base_taxonomy_release=1,
    )

    def execute(requirement_id, **kwargs):
        return kwargs["research_runner"](current, lambda checkpoint: None)

    monkeypatch.setattr("taxonomy_agent.entrypoints.api.requirement_service.execute_requirement", execute)
    maintenance_calls = []

    def maintenance(runtime_run_id):
        maintenance_calls.append(runtime_run_id)
        return {"ok": False, "error": "normalization_maintenance_failed"}

    with TestClient(create_app(
        ApiSettings(mode="mp", target_mode="native", trace_dir=str(tmp_path)),
        taxonomy_service=FakeTaxonomyService(),
        normalization_maintenance_runner=maintenance,
        research_runner=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("research must not run")),
    )) as client:
        response = client.post("/v1/requirements/abc/execute", json={})
    assert response.json()["error"] == "normalization_maintenance_failed"
    assert response.json()["maintenance"]["ok"] is False
    assert maintenance_calls == ["f" * 32]


def test_semantic_research_runs_after_normalization_maintenance(monkeypatch, tmp_path):
    class Service(FakeTaxonomyService):
        def __init__(self):
            super().__init__()
            self.normalization_service = SimpleNamespace(
                parser_snapshot=SimpleNamespace(version=7),
                snapshot=SimpleNamespace(version=7),
            )

        def load_active(self):
            return SimpleNamespace(
                version=4,
                mappings=[SimpleNamespace(parser_id="custom.old", normalization_release=3)],
            )

        def refresh_normalization_release(self):
            calls.append(("taxonomy_maintenance", 7))
            return {"ok": True}

        def start_case(self, parser_id, raw, context):
            case_contexts.append(context)
            return {"case_id": "case-1"}

    case_contexts = []
    research_contexts = []
    current = SemanticRequirement(
        runtime_run_id="f" * 32,
        parser_id="custom.event",
        semantic_capability="source.ip",
        expected_contract={"type": "ip"},
        evidence=[{
            "raw": "raw message",
            "value": "192.0.2.10",
            "context": {"reference_time": "2026-12-18T12:35:00+03:00"},
        }],
        base_parser_release=1,
        base_normalization_release=1,
        base_taxonomy_release=1,
    )

    def execute(requirement_id, **kwargs):
        return kwargs["research_runner"](current, lambda checkpoint: None)

    monkeypatch.setattr("taxonomy_agent.entrypoints.api.requirement_service.execute_requirement", execute)
    calls = []

    def maintenance(runtime_run_id):
        calls.append(("maintenance", runtime_run_id))
        return {"ok": True, "status": "refreshed"}

    def research(parser_id, raw, **kwargs):
        research_contexts.append(kwargs["context"])
        calls.append(("research", kwargs["runtime_run_id"]))
        return {"ok": True, "research_id": 8, "draft": {"draft_id": "draft-1"}}

    with TestClient(create_app(
        ApiSettings(mode="mp", target_mode="native", trace_dir=str(tmp_path)),
        taxonomy_service=Service(),
        normalization_maintenance_runner=maintenance,
        research_runner=research,
    )) as client:
        response = client.post("/v1/requirements/abc/execute", json={})
    assert response.json()["ok"] is True
    assert response.json()["taxonomy_release"] == 4
    assert response.json()["research_id"] == 8
    assert calls == [
        ("maintenance", "f" * 32),
        ("taxonomy_maintenance", 7),
        ("research", "f" * 32),
    ]
    assert case_contexts[0]["reference_time"] == "2026-12-18T12:35:00+03:00"
    assert research_contexts[0]["reference_time"] == "2026-12-18T12:35:00+03:00"


def test_semantic_replay_uses_each_upstream_capability_field(monkeypatch):
    class Service(FakeTaxonomyService):
        def __init__(self):
            super().__init__()
            self.normalization_service = SimpleNamespace(normalize=self.normalize)

        def normalize(self, parser_id, raw, context):
            return {
                **normalization(),
                "parser_id": parser_id,
                "raw": raw,
                "normalized": {"source_ip": "192.0.2.10", "timestamp": "2026-12-18T12:34:56+03:00"},
            }

    current = SemanticRequirement.model_validate({
        "runtime_run_id": "f" * 32,
        "parser_id": "custom.event",
        "semantic_capability": "source.ip",
        "expected_contract": {"type": "ip"},
        "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
        "capabilities": [
            {
                "semantic_capability": "source.ip",
                "expected_contract": {"type": "ip"},
                "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
            },
            {
                "semantic_capability": "event.time",
                "expected_contract": {"type": "timestamp"},
                "evidence": [{"raw": "raw message", "value": "2026-12-18T12:34:56+03:00"}],
            },
        ],
        "base_parser_release": 1,
        "base_normalization_release": 1,
        "base_taxonomy_release": 1,
        "parser_release": 7,
        "normalization_release": 7,
        "normalization_field": "source_ip",
        "checkpoint": {
            "upstream_readback": {
                "capabilities": [
                    {"capability": "source.ip", "field": "source_ip"},
                    {"capability": "event.time", "field": "timestamp"},
                ],
            },
        },
    })

    def execute(requirement_id, **kwargs):
        return kwargs["replay_runner"](current, 4)

    monkeypatch.setattr("taxonomy_agent.entrypoints.api.requirement_service.execute_requirement", execute)
    with TestClient(create_app(ApiSettings(mode="mp", target_mode="native"), taxonomy_service=Service())) as client:
        response = client.post("/v1/requirements/abc/execute", json={})
    assert response.json()["ok"] is True, response.text
    assert [item["field"] for item in response.json()["readback"]["cases"]] == ["source_ip", "timestamp"]

    class StaleService(Service):
        def load_active(self):
            return SimpleNamespace(version=5)

    with TestClient(create_app(ApiSettings(mode="mp", target_mode="native"), taxonomy_service=StaleService())) as client:
        stale = client.post("/v1/requirements/abc/execute", json={})
    assert stale.json()["ok"] is False
    assert stale.json()["error"] == "requirement_release_mismatch"
    assert stale.json()["expected"] == 4
    assert stale.json()["actual"] == 5

    bool_current = SemanticRequirement(
        parser_id="custom.event",
        semantic_capability="source.port",
        expected_contract={"type": "integer"},
        evidence=[{"raw": "raw message", "value": 1}],
        base_parser_release=1,
        base_normalization_release=1,
        base_taxonomy_release=1,
        parser_release=7,
        normalization_release=7,
        normalization_field="source_port",
    )

    class BoolService(Service):
        def normalize(self, parser_id, raw, context):
            return {**normalization(), "normalized": {"source_port": True}}

    monkeypatch.setattr(
        "taxonomy_agent.entrypoints.api.requirement_service.execute_requirement",
        lambda requirement_id, **kwargs: kwargs["replay_runner"](bool_current, 4),
    )
    with TestClient(create_app(ApiSettings(mode="mp", target_mode="native"), taxonomy_service=BoolService())) as client:
        rejected = client.post("/v1/requirements/abc/execute", json={})
    assert rejected.json()["ok"] is False
    assert rejected.json()["error"] == "requirement_replay_failed"
    assert rejected.json()["expected"] == 1
    assert rejected.json()["actual"] is True

