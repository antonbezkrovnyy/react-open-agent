"""Incremental database persistence for Taxonomy trajectories."""

from factory_projection_fixtures import normalization_for
from fastapi.testclient import TestClient
from taxonomy_agent.config import ApiSettings
from taxonomy_agent.entrypoints.api import create_app
from taxonomy_agent.services.durable_traces import durable_trajectory
from taxonomy_agent.services import traces as trace_service

from test_factory import make_record, make_snapshot, normalized_rule, origin_fields


def test_durable_trajectory_is_queryable_before_final_status(tmp_path, monkeypatch):
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{tmp_path / 'traces.db'}")
    path = tmp_path / "trace.jsonl"
    recorder = durable_trajectory(path, {"parser_id": "custom.event"}, {
        "runtime_run_id": "f" * 32,
        "case_id": "case-1",
        "research_id": "1",
        "parser_id": "custom.event",
        "parser_release": 1,
        "normalization_release": 2,
        "taxonomy_release": 3,
    })

    recorder.record("custom_checkpoint", value=42)
    during = trace_service.get(recorder.trace_id)
    assert during is not None
    assert during["status"] == "running"
    assert "custom_checkpoint" in during["content"]
    assert during["case_id"] == "case-1"
    recorder.close()

    finalized = trace_service.save_from_file(
        trace_id=recorder.trace_id,
        path=path,
        runtime_run_id="f" * 32,
        case_id="case-1",
        research_id="1",
        parser_id="custom.event",
        status="failed",
        parser_release=1,
        normalization_release=2,
        taxonomy_release=3,
        retention=5,
    )
    assert finalized["trace_id"] == recorder.trace_id
    assert trace_service.get(recorder.trace_id)["status"] == "failed"


def test_factory_api_trace_is_visible_during_research(tmp_path, monkeypatch):
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{tmp_path / 'api-traces.db'}")
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    seen = {}

    class Factory:
        def status(self):
            return {"ok": True, "release": snapshot.version}

        def load_active(self):
            return snapshot

    def runner(normalization, **kwargs):
        trajectory = kwargs["trajectory"]
        trajectory.record("in_progress_checkpoint")
        seen.update(trace_service.get(trajectory.trace_id))
        return {"ok": False, "error": "research_blocked", "research_id": 1, "case": {"case_id": "case-1"}}

    payload = {
        "normalization": normalization_for(record).model_dump(mode="json"),
        "record_id": str(record.record_id),
        "tenant_id": str(record.tenant_id),
        "received_timestamp": record.received_timestamp.isoformat(),
        "raw_reference": record.raw_reference,
        "parser_release": record.observation.parser.parser_release,
        "normalization_release": record.observation.parser.normalization_release,
    }
    with TestClient(create_app(
        ApiSettings(mode="factory", trace_dir=str(tmp_path)),
        taxonomy_service=Factory(),
        factory_research_runner=runner,
    )) as client:
        response = client.post("/v1/research", json=payload)

    assert response.json()["error"] == "research_blocked"
    assert seen["status"] == "running"
    assert "in_progress_checkpoint" in seen["content"]
    finished = trace_service.get(response.json()["trace_id"])
    assert finished["status"] == "failed"
    assert "in_progress_checkpoint" in finished["content"]
