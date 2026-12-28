"""HTTP boundary for deterministic normalization without a live LLM."""

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from uuid import uuid4

from normalization_agent.config import Settings
from normalization_agent.domain.models.registry import FieldDefinition, NormalizationDefinition, NormalizationSnapshot, Rule
from normalization_agent.entrypoints import api
from normalization_agent.entrypoints.api import create_app
from normalization_agent.storage import research as research_storage


@pytest.fixture(autouse=True)
def fake_trace_writes(monkeypatch):
    monkeypatch.setattr(
        "normalization_agent.entrypoints.api.trace_service.save_from_file",
        lambda **kwargs: {"trace_id": kwargs["trace_id"]},
    )


class FakeNormalizationService:
    def __init__(self):
        self.parser_snapshot = SimpleNamespace(version=7)
        self.snapshot = NormalizationSnapshot(version=3)
        self.calls = []

    def status(self):
        return {"ok": True, "release": 3, "parser_release": 7}

    def start_case(self, parser_id, raw, context):
        return {"case_id": "case-1", "parser_id": parser_id, "raw": raw, "context": context}

    def ingest(self, parser_id, raw, context):
        self.last_evidence = {
            "ok": True,
            "evidence": {
                "evidence_id": "evidence-1",
                "parser_id": parser_id,
                "raw": raw,
                "context": context,
                "expected": {},
                "parser_release": self.parser_snapshot.version,
            },
        }
        return self.last_evidence

    def evidence(self, evidence_id):
        return self.last_evidence["evidence"]

    def refresh(self):
        pass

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
    with TestClient(create_app(Settings(), normalization_service=service)) as client:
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
    with TestClient(create_app(Settings(), normalization_service=service)) as client:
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
            "draft": {"ok": True, "draft_id": "draft-1"},
        }

    runtime_run_id = "b" * 32
    with TestClient(create_app(
        Settings(),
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
    assert response.json().get("ok") is True, response.json()
    assert response.json()["runtime_run_id"] == runtime_run_id, response.json()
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
            self.snapshot = NormalizationSnapshot(
                version=1,
                normalization_profiles=[NormalizationDefinition(
                    parser_id="custom.old",
                    parser_release=1,
                    rules=[Rule(name="old_rule", field="old_field", source="const:value")],
                    evidence=[{"raw": "old observation"}],
                )],
            )
            self.maintenance_ok = maintenance_ok
            self.dream_calls = []

        def dream(self, apply, runner):
            self.dream_calls.append((apply, runner))
            if self.maintenance_ok:
                self.snapshot.version = 2
            return {"application": {"ok": self.maintenance_ok}}

    monkeypatch.setattr("normalization_agent.entrypoints.api.normalization_work", lambda snapshot, parser_id: {})
    service = StaleService(maintenance_ok=True)
    with TestClient(create_app(
        Settings(),
        normalization_service=service,
        research_runner=lambda *args, **kwargs: {
            "ok": True,
            "draft": {"ok": True, "draft_id": "draft-1"},
            "publish": {"ok": True, "version": 2},
        },
    )) as client:
        response = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 2,
        })
    assert response.status_code == 200
    assert response.json()["ok"] is True, response.json()
    assert response.json()["normalization"]["normalization_release"] == 2
    assert len(service.dream_calls) == 1
    assert service.dream_calls[0][0] is True

    failed = StaleService(maintenance_ok=False)
    with TestClient(create_app(
        Settings(),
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
            self.snapshot = NormalizationSnapshot(
                version=1,
                normalization_profiles=[NormalizationDefinition(
                    parser_id="custom.old",
                    parser_release=1,
                    rules=[Rule(name="old_rule", field="old_field", source="const:value")],
                    evidence=[{"raw": "old observation"}],
                )],
            )
            self.maintenance_ok = maintenance_ok
            self.dream_calls = []

        def dream(self, apply, runner):
            self.dream_calls.append((apply, runner))
            if self.maintenance_ok:
                self.snapshot.version = 2
            return {"application": {"ok": self.maintenance_ok}}

    runtime_run_id = "f" * 32
    refreshed = StaleService(maintenance_ok=True)
    with TestClient(create_app(Settings(), normalization_service=refreshed)) as client:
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
    assert refreshed.dream_calls[0][0] is True

    failed = StaleService(maintenance_ok=False)
    with TestClient(create_app(Settings(), normalization_service=failed)) as client:
        rejected = client.post("/v1/maintenance/refresh-parser-pins")
    assert rejected.json()["error"] == "normalization_maintenance_failed"

    with TestClient(create_app(Settings(), normalization_service=FakeNormalizationService())) as client:
        unchanged = client.post("/v1/maintenance/refresh-parser-pins")
    assert unchanged.json()["ok"] is True
    assert unchanged.json()["status"] == "unchanged"
    assert unchanged.json()["refreshed_profiles"] == []


@pytest.mark.mp
def test_mp_normalize_requires_matching_profile_before_snapshot_completion():
    service = FakeNormalizationService()
    with TestClient(create_app(Settings(mode="mp"), normalization_service=service)) as client:
        response = client.post("/v1/normalize", json={
            "raw": "<132>Feb 12 2023 13:00:30 host : %ASA-4-106100: denied",
            "parser_id": "cisco.asa.106100",
            "parser_family": "cisco.asa",
            "parser_formula_sha256": "a" * 64,
            "captures": {"msgid": "cisco.asa.106100", "time": "2023-02-12T13:00:30.000Z"},
        })
    assert response.status_code == 200
    assert response.json()["error"] == "normalization_profile_not_found"
    assert response.json()["parser_id"] == "cisco.asa.106100"
    assert service.calls == []


@pytest.mark.mp
def test_mp_normalize_reports_stale_formula_profile_explicitly(monkeypatch):
    service = FakeNormalizationService()
    service.snapshot = NormalizationSnapshot(
        version=3,
        normalization_profiles=[NormalizationDefinition(
            parser_id="custom.event",
            parser_release=0,
            parser_schema_version="b" * 64,
            rules=[Rule(name="direct", field="event_message", source="capture:$.msgid")],
            evidence=[{"raw": "old raw", "expected": {"event_message": "custom"}}],
        )],
    )
    monkeypatch.setattr(api, "parse_observation", lambda **kwargs: (
        None,
        {"ok": False, "error": "mp_parser_formula_not_found", "parser_id": kwargs["parser_id"]},
    ))
    with TestClient(create_app(Settings(mode="mp"), normalization_service=service)) as client:
        response = client.post("/v1/normalize", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_family": "custom",
            "parser_formula_sha256": "a" * 64,
            "captures": {"msgid": "custom.event", "time": "2023-01-01T00:00:00.000Z"},
        })
    assert response.status_code == 200
    body = response.json()
    assert body["error"] == "normalization_mp_profile_stale"
    assert body["parser_id"] == "custom.event"
    assert body["formula_sha256"] == "b" * 64
    assert service.calls == []


@pytest.mark.mp
def test_process_mode_is_propagated_to_research(monkeypatch):
    service = FakeNormalizationService()
    calls = []
    monkeypatch.setattr("normalization_agent.entrypoints.api.normalization_work", lambda snapshot, parser_id: {})
    with TestClient(create_app(
        Settings(mode="mp"),
        normalization_service=service,
        research_runner=lambda *args, **kwargs: calls.append(kwargs) or {"ok": True, "draft": {"ok": True, "draft_id": "draft-1"}},
    )) as client:
        response = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 7,
            "parser_family": "custom",
            "parser_formula_sha256": "a" * 64,
            "captures": {"msgid": "custom.event.1", "time": "2023-01-01T00:00:00.000Z"},
        })
    assert response.status_code == 200
    assert calls[0]["target_mode"] == "mp"


def test_research_failure_and_replay_failure_are_explicit(monkeypatch):
    monkeypatch.setattr("normalization_agent.entrypoints.api.normalization_work", lambda snapshot, parser_id: {})
    service = FakeNormalizationService()
    with TestClient(create_app(
        Settings(),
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
        Settings(),
        normalization_service=FailedReplay(),
        research_runner=lambda *args, **kwargs: {
            "ok": True,
            "research_id": 22,
            "draft": {"ok": True, "draft_id": "draft-1"},
            "publish": {"ok": True, "version": 4},
        },
    )) as client:
        failed = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 7,
        })
    assert failed.json()["error"] == "normalization_authoring_replay_failed"


def test_research_ingest_failure_is_a_typed_error():
    service = FakeNormalizationService()

    def failed_ingest(parser_id, raw, context):
        return {"ok": False, "error": "parser_not_covered", "parser_id": parser_id}

    service.ingest = failed_ingest
    with TestClient(create_app(Settings(), normalization_service=service)) as client:
        response = client.post("/v1/research", json={
            "raw": "known",
            "parser_id": "custom.event",
            "parser_release": 7,
        })
    assert response.json()["error"] == "normalization_evidence_capture_failed"
    assert response.json()["details"]["error"] == "parser_not_covered"


def test_research_exception_is_a_typed_failure(monkeypatch):
    monkeypatch.setattr("normalization_agent.entrypoints.api.normalization_work", lambda snapshot, parser_id: {})

    def failed(*args, **kwargs):
        raise RuntimeError("provider secret")

    with TestClient(create_app(
        Settings(),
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
    service = FakeNormalizationService()
    with TestClient(create_app(Settings(), normalization_service=service)) as client:
        response = client.get("/v1/traces/missing")
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "normalization_trace_not_found"


def test_missing_analysis_run_is_a_typed_404(monkeypatch):
    service = FakeNormalizationService()
    monkeypatch.setattr("normalization_agent.entrypoints.api.analysis_service.get_analysis_run", lambda _: None)
    with TestClient(create_app(Settings(), normalization_service=service)) as client:
        response = client.get("/v1/analysis/runs/missing")
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "normalization_analysis_run_not_found"


def test_ready_reports_selected_target_mode():
    with TestClient(create_app(Settings(), normalization_service=FakeNormalizationService())) as client:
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
    with TestClient(create_app(Settings(), normalization_service=service)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "database_not_ready"


def test_api_requires_configured_bearer_token():
    service = FakeNormalizationService()
    settings = Settings(bearer_token="expected")
    with TestClient(create_app(settings, normalization_service=service)) as client:
        denied = client.post("/v1/normalize", json={"raw": "known", "parser_id": "custom.event"})
        allowed = client.get("/v1/config", headers={"Authorization": "Bearer expected"})
    assert denied.status_code == 401
    assert denied.json()["detail"]["error"] == "api_unauthorized"
    assert allowed.status_code == 200
    assert allowed.json()["settings"]["bearer_token"] is True


def test_runtime_http_log_is_structured_and_raw_free(caplog):
    caplog.set_level("INFO", logger="normalization_agent.api")
    runtime_run_id = "d" * 32
    with TestClient(create_app(Settings(), normalization_service=FakeNormalizationService())) as client:
        response = client.post(
            "/v1/normalize",
            json={"raw": "sensitive raw", "parser_id": "custom.event", "context": {}},
            headers={"X-Runtime-Run-Id": runtime_run_id},
        )
        client.post(
            "/v1/normalize",
            json={"raw": "not correlated", "parser_id": "custom.event", "context": {}},
            headers={"X-Runtime-Run-Id": "invalid"},
        )

    assert response.status_code == 200
    events = [json.loads(record.message) for record in caplog.records if record.name == "normalization_agent.api"]
    assert events == [{
        "event": "normalization_http_request",
        "runtime_run_id": runtime_run_id,
        "method": "POST",
        "path": "/v1/normalize",
        "outcome": "response",
        "status_code": 200,
    }]
    assert all("sensitive raw" not in record.message for record in caplog.records)


def test_requirement_api_rejects_runtime_run_conflict():
    payload = {
        "parser_id": "custom.event",
        "semantic_capability": "cef.format.version",
        "expected_contract": {"type": "string"},
        "evidence": [{"raw": "raw message", "value": "0"}],
        "base_parser_release": 7,
        "base_normalization_release": 3,
        "runtime_run_id": "a" * 32,
    }
    with TestClient(create_app(Settings(), normalization_service=FakeNormalizationService())) as client:
        response = client.post(
            "/v1/requirements",
            json=payload,
            headers={"X-Runtime-Run-Id": "b" * 32},
        )

    assert response.status_code == 200
    assert response.json()["error"] == "requirement_conflict"


def test_default_requirement_resolver_proves_only_exact_existing_capture(monkeypatch):
    class ExistingCaptureService(FakeNormalizationService):
        def __init__(self):
            super().__init__()
            self.snapshot = SimpleNamespace(version=3, normalization_fields=[])
            self.capture_value = "0"

        def normalize(self, parser_id, raw, context, *, captures=None, trace=None):
            result = super().normalize(parser_id, raw, context, captures=captures, trace=trace)
            return {**result, "captures": {"cef_format_version": self.capture_value}, "normalized": {}}

    service = ExistingCaptureService()
    captured = {}

    def create(requirement):
        captured["create"] = requirement
        return {"ok": True, "requirement": requirement.model_dump(mode="json")}

    def execute(requirement_id, **kwargs):
        captured["resolver"] = kwargs["capability_resolver"]
        captured["resolution"] = captured["resolver"](captured["create"])
        return {"ok": True, "requirement": captured["create"].model_dump(mode="json")}

    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.create_requirement", create)
    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.execute_requirement", execute)
    payload = {
        "parser_id": "custom.event",
        "semantic_capability": "cef.format.version",
        "expected_contract": {
            "type": "string",
            "source_capture": "$.cef_format_version",
            "keep_raw": True,
        },
        "evidence": [{"raw": "raw message", "value": "0"}],
        "base_parser_release": 7,
        "base_normalization_release": 3,
    }
    with TestClient(create_app(Settings(), normalization_service=service)) as client:
        created = client.post("/v1/requirements", json=payload)
        executed = client.post("/v1/requirements/abc/execute", json={"expected_revision": 0})

    assert created.status_code == 200, created.text
    assert executed.status_code == 200, executed.text
    resolution = captured["resolution"]
    assert resolution["satisfied"] is False
    assert resolution["field"] == "cef_format_version"
    assert resolution["expected_contract"]["source_capture"] == "$.cef_format_version"
    assert resolution["expected_contract"]["keep_raw"] is True
    assert resolution["capture_proven"] is True
    assert resolution["parser_release"] == 7
    service.capture_value = "different"
    assert captured["resolver"](captured["create"])["capture_proven"] is False


def test_canonical_requirement_resolver_uses_source_value_for_capture_proof(monkeypatch):
    class ExistingCaptureService(FakeNormalizationService):
        def __init__(self):
            super().__init__()
            self.snapshot = SimpleNamespace(version=3, normalization_fields=[])

        def normalize(self, parser_id, raw, context, *, captures=None, trace=None):
            result = super().normalize(parser_id, raw, context, captures=captures, trace=trace)
            return {**result, "captures": {"severity": "6"}, "normalized": {}}

    service = ExistingCaptureService()
    captured = {}

    def create(requirement):
        captured["create"] = requirement
        return {"ok": True, "requirement": requirement.model_dump(mode="json")}

    def execute(requirement_id, **kwargs):
        captured["resolution"] = kwargs["capability_resolver"](captured["create"])
        return {"ok": True, "requirement": captured["create"].model_dump(mode="json")}

    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.create_requirement", create)
    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.execute_requirement", execute)
    payload = {
        "parser_id": "custom.event",
        "semantic_capability": "severity.canonical_label",
        "expected_contract": {"type": "string", "source_capture": "$.severity"},
        "evidence": [{"raw": "raw message", "value": "info", "source_value": "6"}],
        "base_parser_release": 7,
        "base_normalization_release": 3,
    }
    with TestClient(create_app(Settings(), normalization_service=service)) as client:
        created = client.post("/v1/requirements", json=payload)
        executed = client.post("/v1/requirements/abc/execute", json={"expected_revision": 0})

    assert created.status_code == 200, created.text
    assert executed.status_code == 200, executed.text
    assert captured["resolution"]["capture_proven"] is True, captured["resolution"]
    assert captured["create"].evidence[0].source_value == "6"
    assert captured["create"].evidence[0].value == "info"


def test_transformation_replay_rejects_parser_release_mismatch(monkeypatch):
    service = FakeNormalizationService()
    captured = {}

    def create(requirement):
        captured["create"] = requirement
        return {"ok": True, "requirement": requirement.model_dump(mode="json")}

    def execute(requirement_id, **kwargs):
        captured["replay"] = kwargs["replay_runner"]
        return {"ok": True, "requirement": captured["create"].model_dump(mode="json")}

    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.create_requirement", create)
    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.execute_requirement", execute)
    payload = {
        "parser_id": "custom.event",
        "semantic_capability": "severity.label",
        "expected_contract": {"type": "string", "source_capture": "$.severity"},
        "evidence": [{"raw": "raw message", "value": "info", "source_value": "6"}],
        "base_parser_release": 7,
        "base_normalization_release": 3,
    }
    with TestClient(create_app(Settings(), normalization_service=service)) as client:
        client.post("/v1/requirements", json=payload)
        client.post("/v1/requirements/abc/execute", json={"expected_revision": 0})

    current = captured["create"].model_copy(update={
        "parser_release": service.parser_snapshot.version + 1,
        "normalization_release": service.snapshot.version,
        "normalization_field": "severity_label",
    })
    replayed = captured["replay"](current, service.snapshot.version)

    assert replayed["ok"] is False
    assert replayed["error"] == "requirement_release_mismatch"
    assert replayed["expected"] == current.parser_release
    assert replayed["actual"] == service.parser_snapshot.version


def test_existing_profile_resolver_requires_strict_value_and_exact_lineage(monkeypatch):
    class WrongProofService(FakeNormalizationService):
        def __init__(self, normalized_value, source_capture):
            super().__init__()
            self.snapshot = NormalizationSnapshot(
                version=3,
                normalization_fields=[FieldDefinition(name="severity_label", type="integer", description="Severity")],
            )
            self.normalized_value = normalized_value
            self.source_capture = source_capture

        def normalize(self, parser_id, raw, context, *, captures=None, trace=None):
            return {
                "ok": True,
                "captures": {"severity": "1"},
                "normalized": {"severity_label": self.normalized_value},
                "lineage": [{
                    "field": "severity_label",
                    "value": self.normalized_value,
                    "source_values": {self.source_capture: "1"},
                }],
                "errors": [],
            }

    captured = {}

    def create(requirement):
        captured["create"] = requirement
        return {"ok": True, "requirement": requirement.model_dump(mode="json")}

    def execute(requirement_id, **kwargs):
        captured["resolution"] = kwargs["capability_resolver"](captured["create"])
        return {"ok": True, "requirement": captured["create"].model_dump(mode="json")}

    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.create_requirement", create)
    monkeypatch.setattr("normalization_agent.entrypoints.api.requirement_service.execute_requirement", execute)
    payload = {
        "parser_id": "custom.event",
        "semantic_capability": "severity.label",
        "expected_contract": {"type": "integer", "source_capture": "$.severity"},
        "evidence": [{"raw": "raw message", "value": 1, "source_value": "1"}],
        "base_parser_release": 7,
        "base_normalization_release": 3,
    }
    for service in (
        WrongProofService(True, "$.severity"),
        WrongProofService(1, "$.other"),
    ):
        with TestClient(create_app(Settings(), normalization_service=service)) as client:
            created = client.post("/v1/requirements", json=payload)
            executed = client.post("/v1/requirements/abc/execute", json={"expected_revision": 0})
        assert created.status_code == 200, created.text
        assert executed.status_code == 200, executed.text
        assert captured["resolution"]["satisfied"] is False, captured["resolution"]


def test_finalizer_rejects_non_winning_result_and_draft_work_mismatch(monkeypatch):
    definitions = [FieldDefinition(name="device_vendor", type="string", description="Device vendor")]

    class GuardService(FakeNormalizationService):
        def __init__(self, draft_snapshot, active_version=4, *, published):
            super().__init__()
            self.snapshot = NormalizationSnapshot(version=3, normalization_fields=definitions)
            self.draft_snapshot = draft_snapshot
            self.active_version = active_version
            self.publish_calls = []
            self.published = published

        def normalize(self, parser_id, raw, context, *, captures=None, trace=None):
            normalized = {"device_vendor": "RuBackup"} if self.published else {}
            return {
                "ok": True,
                "captures": {"device_vendor": "RuBackup"},
                "normalized": normalized,
                "lineage": [{
                    "field": "device_vendor",
                    "value": "RuBackup",
                    "source_values": {"$.device_vendor": "RuBackup"},
                }] if normalized else [],
                "errors": [],
            }

        def get_draft(self, draft_id):
            return {"snapshot": self.draft_snapshot}

        def publish_draft(self, draft_id):
            self.publish_calls.append(draft_id)
            self.published = True
            self.snapshot = NormalizationSnapshot(version=self.active_version, normalization_fields=definitions)
            return {"ok": True, "version": 4}

    payload = {
        "parser_id": "custom.event",
        "semantic_capability": "device.vendor",
        "expected_contract": {"type": "string", "source_capture": "$.device_vendor"},
        "evidence": [{"raw": "raw message", "value": "RuBackup"}],
        "base_parser_release": 7,
        "base_normalization_release": 3,
        "runtime_run_id": uuid4().hex,
    }
    valid_work = NormalizationSnapshot(version=0, normalization_fields=definitions).identified().model_dump(mode="json")
    for ok, draft_snapshot, active_version, expected_calls, expected_note in (
        (False, NormalizationSnapshot(version=0, normalization_fields=definitions), 4, [], "research_blocked"),
        (True, NormalizationSnapshot(), 4, [], "case_draft_changed"),
        (
            True,
            NormalizationSnapshot(version=0, normalization_fields=definitions).identified(),
            3,
            ["draft-guard"],
            "requirement_release_mismatch",
        ),
    ):
        active = GuardService(draft_snapshot, active_version, published=False)
        candidate = GuardService(draft_snapshot, active_version, published=True)

        def runtime_factory(*args):
            if len(args) >= 2 and isinstance(args[1], NormalizationSnapshot):
                return candidate
            return active

        payload["runtime_run_id"] = uuid4().hex

        def runner(*args, **kwargs):
            return {
                "ok": ok,
                "error": "research_blocked" if not ok else None,
                "work": valid_work,
                "draft": {"ok": True, "draft_id": "draft-guard"},
            }

        monkeypatch.setattr("normalization_agent.entrypoints.api.runtime_class_for_mode", lambda *a, **k: runtime_factory)
        with TestClient(create_app(Settings(), normalization_service=active, research_runner=runner)) as client:
            created = client.post("/v1/requirements", json=payload)
            requirement_id = created.json()["requirement"]["requirement_id"]
            executed = client.post(f"/v1/requirements/{requirement_id}/execute", json={"expected_revision": 0})

        body = executed.json()
        assert "requirement" in body, body
        assert body["requirement"]["status"] == "failed", body
        assert body["requirement"]["history"][-1]["note"] == expected_note, body
        assert active.publish_calls == expected_calls, body


def test_finalizer_accepts_exact_active_reuse_without_draft(monkeypatch):
    class ReuseService(FakeNormalizationService):
        def __init__(self):
            super().__init__()
            self.snapshot = NormalizationSnapshot(
                version=3,
                normalization_fields=[FieldDefinition(
                    name="event_severity",
                    type="integer",
                    description="CEF severity on the closed 0-10 scale",
                    allowed_values=list(range(11)),
                )],
            ).identified()
            self.publish_calls = []

        def normalize(self, parser_id, raw, context, *, captures=None, trace=None):
            return {
                "ok": True,
                "captures": {"severity": "6"},
                "normalized": {"event_severity": 6},
                "lineage": [{
                    "field": "event_severity",
                    "value": 6,
                    "source_values": {"$.severity": "6"},
                }],
                "errors": [],
            }

        def publish_draft(self, draft_id):
            self.publish_calls.append(draft_id)
            return {"ok": True, "version": 4}

    service = ReuseService()

    def runner(*args, **kwargs):
        return {
            "ok": True,
            "response": {"decision": "reuse"},
            "changes": [],
        }

    payload = {
        "parser_id": "custom.event",
        "semantic_capability": "cef.severity.level",
        "expected_contract": {
            "type": "integer",
            "source_capture": "$.severity",
            "allowed_values": list(range(11)),
        },
        "evidence": [{"raw": "raw message", "value": 6, "source_value": "6"}],
        "base_parser_release": 7,
        "base_normalization_release": 3,
    }
    monkeypatch.setattr("normalization_agent.entrypoints.api.runtime_class_for_mode", lambda *a, **k: lambda *args: service)
    with TestClient(create_app(Settings(), normalization_service=service, research_runner=runner)) as client:
        created = client.post("/v1/requirements", json=payload)
        requirement_id = created.json()["requirement"]["requirement_id"]
        executed = client.post(f"/v1/requirements/{requirement_id}/execute", json={"expected_revision": 0})

    assert executed.status_code == 200, executed.text
    body = executed.json()
    assert body["ok"] is True, body
    assert body["requirement"]["status"] == "succeeded", body
    assert body["requirement"]["normalization_release"] == 3
    assert body["requirement"]["normalization_field"] == "event_severity"
    assert body["readback"]["capabilities"][0]["field"] == "event_severity"
    assert service.publish_calls == []


def test_requirement_replay_rejects_missing_capability_before_publication(monkeypatch):
    class MissingCapabilityService(FakeNormalizationService):
        def __init__(self):
            super().__init__()
            self.snapshot = NormalizationSnapshot(version=3)
            self.publish_calls = []

        def normalize(self, parser_id, raw, context, *, captures=None, trace=None):
            return {
                "ok": True,
                "parser_id": parser_id,
                "raw": raw,
                "context": context,
                "captures": {"cef_version": "0"},
                "normalized": {},
                "lineage": [],
                "unused_captures": {"cef_version": "0"},
                "errors": ["normalization_profile_not_found"],
                "parser_trace": [],
            }

        def publish_draft(self, draft_id):
            self.publish_calls.append(draft_id)
            return {"ok": True, "version": 4}

    service = MissingCapabilityService()
    research_calls = []

    def runner(*args, **kwargs):
        research_calls.append(kwargs)
        return {
            "ok": True,
            "research_id": 1,
            "work": NormalizationSnapshot(version=3).model_dump(mode="json"),
            "draft": {"draft_id": "draft-missing-capability"},
        }

    payload = {
        "parser_id": "custom.event",
        "semantic_capability": "cef.format.version",
        "expected_contract": {"type": "string", "source_capture": "$.cef_version"},
        "evidence": [{"raw": "raw message", "value": "0"}],
        "base_parser_release": 7,
        "base_normalization_release": 3,
    }
    monkeypatch.setattr("normalization_agent.entrypoints.api.runtime_class_for_mode", lambda *a, **k: lambda *args: service)
    with TestClient(create_app(Settings(), normalization_service=service, research_runner=runner)) as client:
        created = client.post("/v1/requirements", json=payload)
        requirement_id = created.json()["requirement"]["requirement_id"]
        executed = client.post(f"/v1/requirements/{requirement_id}/execute", json={"expected_revision": 0})

    assert executed.status_code == 200, executed.text
    body = executed.json()
    assert body["requirement"]["status"] == "failed"
    assert body["requirement"]["history"][-1]["note"] == "requirement_readback_required", body
    assert body["requirement"]["checkpoint"]["result"]["error"] == "requirement_readback_required"
    assert research_calls[0]["allow_save"] is True
    assert research_calls[0]["allow_publish"] is False
    assert service.publish_calls == []
    research_id = body["requirement"]["checkpoint"]["result"]["research_id"]
    assert research_storage.get_research(research_id)["status"] == "failed"


def test_transformation_publish_preserves_result_and_disambiguates_duplicate_values(monkeypatch):
    definitions = [
        FieldDefinition(name="device_vendor", type="string", description="Device vendor"),
        FieldDefinition(name="device_product", type="string", description="Device product"),
    ]

    class DuplicateValueService(FakeNormalizationService):
        def __init__(self, published):
            super().__init__()
            self.published = published
            self.publish_calls = []
            self.snapshot = NormalizationSnapshot(
                version=3,
                normalization_fields=definitions if published else [],
            )

        def normalize(self, parser_id, raw, context, *, captures=None, trace=None):
            normalized = {
                "device_vendor": "RuBackup",
                "device_product": "RuBackup",
            } if self.published else {}
            lineage = [
                {
                    "field": name,
                    "value": "RuBackup",
                    "source_kind": "capture",
                    "source_values": {f"$.{name}": "RuBackup"},
                }
                for name in sorted(normalized)
            ]
            return {
                "ok": True,
                "parser_id": parser_id,
                "raw": raw,
                "context": context,
                "captures": {"device_vendor": "RuBackup", "device_product": "RuBackup"},
                "normalized": normalized,
                "lineage": lineage,
                "unused_captures": {},
                "errors": [],
                "parser_trace": [],
            }

        def publish_draft(self, draft_id):
            self.publish_calls.append(draft_id)
            self.published = True
            self.snapshot = NormalizationSnapshot(version=4, normalization_fields=definitions)
            return {"ok": True, "version": 4}

        def get_draft(self, draft_id):
            return {"snapshot": self.draft_snapshot.identified()}

    active = DuplicateValueService(published=False)
    candidate = DuplicateValueService(published=True)
    active.draft_snapshot = candidate.snapshot
    captured = {}

    def runtime_factory(*args):
        if len(args) >= 2 and isinstance(args[1], NormalizationSnapshot):
            return candidate
        return active

    def runner(*args, **kwargs):
        captured.update(kwargs)
        return {
            "ok": True,
            "research_id": 1,
            "case": {"case_id": "case-1", "status": "submitted"},
            "work": candidate.snapshot.model_dump(mode="json"),
            "draft": {"ok": True, "draft_id": "draft-duplicate-values"},
        }

    payload = {
        "parser_id": "custom.event",
        "semantic_capability": "device.vendor",
        "expected_contract": {"type": "string", "source_capture": "$.device_vendor"},
        "evidence": [{"raw": "raw message", "value": "RuBackup"}],
        "capabilities": [
            {
                "semantic_capability": "device.vendor",
                "expected_contract": {"type": "string", "source_capture": "$.device_vendor"},
                "evidence": [{"raw": "raw message", "value": "RuBackup"}],
            },
            {
                "semantic_capability": "device.product",
                "expected_contract": {"type": "string", "source_capture": "$.device_product"},
                "evidence": [{"raw": "raw message", "value": "RuBackup"}],
            },
        ],
        "base_parser_release": 7,
        "base_normalization_release": 3,
    }
    monkeypatch.setattr("normalization_agent.entrypoints.api.runtime_class_for_mode", lambda *a, **k: runtime_factory)
    with TestClient(create_app(Settings(), normalization_service=active, research_runner=runner)) as client:
        created = client.post("/v1/requirements", json=payload)
        requirement_id = created.json()["requirement"]["requirement_id"]
        executed = client.post(f"/v1/requirements/{requirement_id}/execute", json={"expected_revision": 0})

    assert executed.status_code == 200, executed.text
    body = executed.json()
    assert body["ok"] is True, body
    assert body["requirement"]["status"] == "succeeded", body["requirement"]["checkpoint"]["result"].get("error")
    assert body["requirement"]["checkpoint"]["capabilities"]["device.product"]["field"] == "device_product"
    assert body["requirement"]["checkpoint"]["capabilities"]["device.vendor"]["field"] == "device_vendor"
    assert active.publish_calls == ["draft-duplicate-values"]
    assert [item.semantic_capability for item in captured["required_capabilities"]] == ["device.vendor", "device.product"]
    durable = research_storage.get_research(body["requirement"]["checkpoint"]["research_id"])
    assert durable["status"] == "completed", durable
    assert durable["response"]["draft"]["draft_id"] == "draft-duplicate-values"
    assert durable["response"]["case"]["status"] == "submitted"
    assert durable["response"]["normalization_fields"]["device.product"] == "device_product"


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
    with TestClient(create_app(Settings(), normalization_service=FakeNormalizationService())) as client:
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
