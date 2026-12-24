"""Deterministic taxonomy trace/feedback analysis and baseline behavior."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from taxonomy_agent.config import ApiSettings

from taxonomy_agent.domain.models.analysis import AnalysisEvidence, AnalysisFinding
from taxonomy_agent.entrypoints.api import create_app
from taxonomy_agent.services import analysis as analysis_service
from taxonomy_agent.services import traces as trace_service
from taxonomy_agent.storage.db import session_scope
from taxonomy_agent.storage.feedback import list_feedback, report_feedback


def configure(monkeypatch, tmp_path, parser_ids):
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{(tmp_path / 'analysis.db').as_posix()}")

    class Service:
        def __init__(self, taxonomy="mp_siem_8.0"):
            self.taxonomy = taxonomy

        def load_active(self):
            return SimpleNamespace(
                version=3,
                mappings=[SimpleNamespace(parser_id=item) for item in parser_ids],
            )

        def feedback(self, status="open"):
            with session_scope() as session:
                items = list_feedback(session, status=status)
            return {"ok": True, "items": items, "total": len(items)}

    monkeypatch.setattr(analysis_service, "RuntimeMpTaxonomy", Service)


def put_trace(trace_id, *, status="failed", runtime_run_id="a" * 32):
    path = Path(os.environ["TAXONOMY_DATABASE_URL"].removeprefix("sqlite:///") + f"-{trace_id}.jsonl")
    path.write_text(
        json.dumps({"trace_id": trace_id, "event": "trace_start", "runtime_run_id": runtime_run_id}) + "\n"
        + json.dumps({"trace_id": trace_id, "event": "tool_call", "duplicate": True}) + "\n"
        + json.dumps({"trace_id": trace_id, "event": "message", "status": "error"}) + "\n",
        encoding="utf-8",
    )
    trace_service.save_from_file(
        trace_id=trace_id,
        path=path,
        runtime_run_id=runtime_run_id,
        case_id="case-1",
        research_id="1",
        parser_id="custom.event",
        status=status,
        parser_release=1,
        normalization_release=2,
        taxonomy_release=3,
        retention=5,
    )
    path.unlink()


@pytest.mark.baseline
def test_forced_analysis_stores_typed_findings_and_advances_baseline(monkeypatch, tmp_path):
    parser_ids = [f"custom.event.{index}" for index in range(5)]
    configure(monkeypatch, tmp_path, parser_ids)
    put_trace("trace-failure")
    with session_scope() as session:
        feedback = report_feedback(
            session,
            category="missing_context",
            summary="Required mapping context is absent",
            run_id="run-1",
            case_id="case-1",
            evidence=["raw"],
            blocking=True,
        )

    result = analysis_service.maybe_run(force=True, runtime_run_id="runtime-1", taxonomy="mp_siem_8.0")
    assert result["ok"] is True
    assert result["run"]["status"] == "succeeded"
    assert result["run"]["runtime_run_id"] == "runtime-1"
    assert len(analysis_service.list_analysis_runs(runtime_run_id="runtime-1")) == 1
    assert analysis_service.list_analysis_runs(runtime_run_id="other") == []
    categories = {item["category"] for item in result["run"]["report"]["findings"]}
    assert categories == {"trace_failure", "duplicate_tool_call", "open_feedback"}
    stored = analysis_service.list_analysis_findings(result["run"]["analysis_id"])
    assert len(stored) == 3
    assert all(item["evidence"] for item in stored)
    assert any(item["evidence"]["feedback_ids"] == [feedback["id"]] for item in stored)
    assert all(item["finding_id"] for item in stored)
    assert analysis_service.get_analysis_run(result["run"]["analysis_id"])["status"] == "succeeded"

    repeated = analysis_service.maybe_run(force=True, runtime_run_id="runtime-2", taxonomy="mp_siem_8.0")
    assert repeated["ok"] is True, repeated
    assert len(analysis_service.list_analysis_findings(repeated["run"]["analysis_id"])) == 3

    second = analysis_service.maybe_run(taxonomy="mp_siem_8.0")
    assert second["due"] is False
    assert second["new_parser_ids"] == []


def test_failed_analysis_does_not_advance_baseline(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path, ["custom.event.new"])
    put_trace("trace-failure")
    monkeypatch.setattr(
        analysis_service.analysis_repository,
        "put_findings",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("injected")),
    )
    result = analysis_service.maybe_run(force=True, taxonomy="mp_siem_8.0")
    assert result["ok"] is False
    assert result["run"]["status"] == "failed"
    assert analysis_service._read_baseline()["parser_ids"] == []


def test_analysis_finding_requires_real_evidence():
    with pytest.raises(ValueError, match="analysis_finding_evidence_required"):
        AnalysisFinding(
            category="trace_failure",
            problem="Unsupported assertion",
            minimal_change="Review actual evidence",
            required_tests=["Add a regression"],
            affected_packages=["taxonomy_agent"],
            confidence="suspected",
            evidence=AnalysisEvidence(),
        )
    with pytest.raises(ValueError, match="taxonomy_analysis_threshold_positive"):
        analysis_service.maybe_run(threshold=0)


def test_factory_analysis_uses_empty_release_and_owning_feedback(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path, [])
    with session_scope() as session:
        feedback = report_feedback(
            session,
            category="factory_mapping_incomplete",
            summary="Factory evidence is incomplete",
            run_id="factory-run",
            case_id="factory-case",
            evidence=["raw"],
            blocking=True,
        )

    class Factory:
        def status(self):
            return {"ok": True, "release": None}

        def load_active(self):
            return None

    with TestClient(create_app(ApiSettings(mode="factory"), taxonomy_service=Factory())) as client:
        response = client.post("/v1/analysis/run?force=true")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is True
        assert body["run"]["status"] == "succeeded"
        assert body["run"]["base_release"] == 0
        analysis_id = body["run"]["analysis_id"]
        runs = client.get("/v1/analysis/runs")
        findings = client.get(f"/v1/analysis/findings?analysis_id={analysis_id}")

    assert runs.status_code == 200
    assert runs.json()["total"] == 1
    assert findings.status_code == 200
    assert findings.json()["items"][0]["category"] == "open_feedback"
    assert findings.json()["items"][0]["evidence"]["feedback_ids"] == [feedback["id"]]
