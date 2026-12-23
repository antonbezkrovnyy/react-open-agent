import json

from langchain_core.messages import AIMessage
import pytest

from parser_agent.domain import TypedFinding
from parser_agent.entrypoints import trace_analysis
from parser_agent.services.runtime import runtime
from parser_agent.storage import observation_traces
from tests.characterization_support import characterization_snapshot


def snapshot_with_parsers(count: int):
    snapshot = characterization_snapshot()
    template = next(item for item in snapshot.parsers if item.parser_id == "test.literal")
    return snapshot.model_copy(update={
        "version": 1,
        "parsers": [
            template.model_copy(update={"parser_id": f"test.literal.branch_{index}"})
            for index in range(count)
        ],
    })


def put_trace(trace_id: str, status: str = "succeeded", error: str = "tool_execution_failed") -> None:
    rows = [
        {"trace_id": trace_id, "event": "trace_start", "case_id": f"case-{trace_id}"},
        {"trace_id": trace_id, "event": "observation_start", "raw": f"raw-{trace_id}"},
        {
            "trace_id": trace_id,
            "event": "message",
            "message_type": "tool",
            "name": "inspect",
            "status": "error",
            "content": json.dumps({"ok": False, "error": error}),
        },
    ]
    raw = ("\n".join(json.dumps(row) for row in rows) + "\n").encode("utf-8")
    with runtime.session_scope() as session:
        observation_traces.put_trace(
            session,
            trace_id=trace_id,
            case_id=f"case-{trace_id}",
            status=status,
            path=f"unused/{trace_id}.jsonl",
            raw=raw,
        )
        observation_traces.prune_traces(session)


def finding_payload(trace_id: str, feedback_id: int) -> dict:
    return {
        "category": "error_contract",
        "evidence": {
            "trace_ids": [trace_id],
            "feedback_ids": [feedback_id],
            "error": "tool_execution_failed",
            "event": "tool failure stored in the trace",
        },
        "problem": "The observed inspect tool failure is visible in both evidence sources.",
        "minimal_change": "Route the existing evidence to the external engineering review.",
        "required_tests": ["Reproduce the stored tool failure before any code change."],
        "affected_packages": ["parser_agent"],
        "confidence": "confirmed",
    }


class FakeAnalysisModel:
    def __init__(self, *, unknown_evidence: bool = False):
        self.unknown_evidence = unknown_evidence
        self.calls = 0
        self.payloads = []

    def invoke(self, messages):
        self.calls += 1
        payload = json.loads(messages[-1].content)
        self.payloads.append(payload)
        trace_id = "invented-trace" if self.unknown_evidence else payload["traces"][0]["trace_id"]
        feedback_id = payload["open_feedback"][0]["id"]
        return AIMessage(
            content=json.dumps({"findings": [finding_payload(trace_id, feedback_id)]}),
            usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        )


def test_finding_requires_explicit_trace_or_feedback_evidence():
    with pytest.raises(ValueError, match="analysis_finding_evidence_required"):
        TypedFinding(
            category="tests",
            evidence={},
            problem="Unsupported assertion",
            minimal_change="Review the evidence",
            required_tests=["Add a behavioral regression"],
            affected_packages=["parser_agent"],
            confidence="suspected",
        )


def test_trace_segment_persistence_is_isolated_in_append_only_file(postgres_registry, tmp_path):
    path = tmp_path / "shared.jsonl"
    first = json.dumps({"trace_id": "first", "event": "trace_start", "runtime_run_id": "external-1"}).encode() + b"\n"
    second = json.dumps({"trace_id": "second", "event": "trace_start"}).encode() + b"\n"
    path.write_bytes(first + second)

    runtime.persist_observation_trace(
        trace_id="first", case_id="case-1", status="succeeded", path=path, start_offset=0,
    )
    runtime.persist_observation_trace(
        trace_id="second", case_id="case-2", status="failed", path=path, start_offset=len(first),
    )
    path.unlink()

    assert runtime.get_observation_trace("first")["content"] == first.decode()
    assert runtime.get_observation_trace("second")["content"] == second.decode()
    assert runtime.get_observation_trace("first")["status"] == "succeeded"
    assert runtime.get_observation_trace("first")["runtime_run_id"] == "external-1"
    assert runtime.get_observation_trace("second")["status"] == "failed"
    assert runtime.get_observation_trace("second")["runtime_run_id"] is None
    assert [item["trace_id"] for item in runtime.list_observation_traces(runtime_run_id="external-1")] == ["first"]


def test_trace_retention_keeps_five_succeeded_and_five_failed(postgres_registry):
    for index in range(6):
        put_trace(f"success-{index}", "succeeded")
        put_trace(f"failure-{index}", "failed")

    retained = runtime.list_observation_traces()
    assert len(retained) == 10
    assert sum(item["status"] == "succeeded" for item in retained) == 5
    assert sum(item["status"] == "failed" for item in retained) == 5
    assert "success-5" in {item["trace_id"] for item in retained}
    assert "failure-5" in {item["trace_id"] for item in retained}
    assert "success-0" not in {item["trace_id"] for item in retained}
    assert "failure-0" not in {item["trace_id"] for item in retained}


def test_trace_retention_preserves_running_traces(postgres_registry):
    # D7: retention prunes only completed work; active running traces are never
    # deleted, even when far beyond the per-status retention limit.
    for index in range(6):
        put_trace(f"success-{index}", "succeeded")
        put_trace(f"failure-{index}", "failed")
    put_trace("active-running", "running")

    with runtime.session_scope() as session:
        running_ids = {item["trace_id"] for item in observation_traces.list_traces(session, status="running")}
        assert "active-running" in running_ids
        succeeded_ids = {item["trace_id"] for item in observation_traces.list_traces(session, status="succeeded")}
        failed_ids = {item["trace_id"] for item in observation_traces.list_traces(session, status="failed")}
        # Completed traces beyond retention are still pruned.
        assert "success-0" not in succeeded_ids
        assert "failure-0" not in failed_ids
        assert "success-5" in succeeded_ids
        assert "failure-5" in failed_ids


def test_invalid_or_missing_trace_segments_are_honest_failures(tmp_path):
    path = tmp_path / "invalid.jsonl"
    path.write_text("not-json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="observation_trace_invalid"):
        runtime.persist_observation_trace(
            trace_id="x", case_id="case", status="failed", path=path, start_offset=0,
        )

    path.write_text('{"trace_id":"other","event":"trace_start"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="observation_trace_missing"):
        runtime.persist_observation_trace(
            trace_id="x", case_id="case", status="failed", path=path, start_offset=0,
        )


@pytest.mark.baseline
def test_analysis_runs_after_five_new_parsers_and_stores_findings(postgres_registry, monkeypatch):
    current = {"snapshot": snapshot_with_parsers(4)}
    monkeypatch.setattr(runtime, "load_active", lambda: current["snapshot"])
    put_trace("trace-evidence", "failed")
    feedback = runtime.report_feedback(
        "tool_contract",
        "Observed inspect failure needs review",
        ["raw-evidence"],
        blocking=True,
    )
    model = FakeAnalysisModel()

    idle = trace_analysis.maybe_run(model=model)
    assert idle["due"] is False and model.calls == 0

    current["snapshot"] = snapshot_with_parsers(5)
    result = trace_analysis.maybe_run(model=model, runtime_run_id="external-1")
    assert result["ok"] is True and result["due"] is True
    assert result["run"]["status"] == "succeeded"
    assert result["run"]["runtime_run_id"] == "external-1"
    assert len(runtime.list_analysis_runs(runtime_run_id="external-1")) == 1
    assert runtime.list_analysis_runs(runtime_run_id="other") == []
    assert len(result["new_parser_ids"]) == 5
    assert model.calls == 1
    assert model.payloads[0]["trace_scope"] == "latest_5_succeeded_plus_5_failed"
    assert model.payloads[0]["traces"][0]["errors"][0]["kind"] == "tool_failure"
    assert model.payloads[0]["open_feedback"][0]["summary"] == "Observed inspect failure needs review"

    analysis_id = result["run"]["analysis_id"]
    stored = runtime.get_analysis_run(analysis_id)
    assert stored["status"] == "succeeded"
    assert stored["report"]["read_only"] is True
    assert stored["metrics"]["total_tokens"] == 15
    findings = runtime.list_analysis_findings(analysis_id)
    assert len(findings) == 1
    assert findings[0]["finding_id"]
    assert findings[0]["evidence"]["trace_ids"] == ["trace-evidence"]
    assert findings[0]["evidence"]["feedback_ids"] == [feedback["id"]]
    assert runtime.list_feedback("open", agent="parser", inbox=True)[0]["status"] == "open"

    unchanged = trace_analysis.maybe_run(model=model)
    assert unchanged["due"] is False and model.calls == 1


def test_unknown_evidence_fails_without_findings_or_baseline_advance(postgres_registry, monkeypatch):
    monkeypatch.setattr(runtime, "load_active", lambda: snapshot_with_parsers(5))
    put_trace("actual-trace", "failed")
    runtime.report_feedback("tool_contract", "Actual feedback", ["raw"], blocking=True)
    model = FakeAnalysisModel(unknown_evidence=True)

    result = trace_analysis.maybe_run(model=model)
    assert result["ok"] is False
    assert result["run"]["status"] == "failed"
    assert result["run"]["error"] == "trace_analysis_unknown_evidence"
    assert runtime.list_analysis_findings(result["run"]["analysis_id"]) == []

    # Baseline did not advance: the same five IDs remain actionable.
    retry = trace_analysis.maybe_run(model=FakeAnalysisModel(unknown_evidence=True))
    assert retry["due"] is True and retry["ok"] is False
    assert len(runtime.list_analysis_runs(status="failed")) == 2


def test_cli_research_invokes_independent_analysis_scheduler(monkeypatch):
    from parser_agent.agent import cli
    from parser_agent.domain import ParserResponse

    response = ParserResponse(decision="unknown", log_description="Observed", reason="No parser")
    monkeypatch.setattr(cli.runtime, "load_active", lambda: object())
    monkeypatch.setattr(cli, "execute_observation", lambda snapshot, raw: {"ok": False})
    monkeypatch.setattr(cli, "run_observation", lambda agent, raw, target_mode: (response, 1))
    calls = []
    monkeypatch.setattr(trace_analysis, "maybe_run", lambda trigger: calls.append(trigger) or {"due": False})

    actual = cli.run_raw(object(), "raw")
    assert actual == (response, 1)
    assert calls == ["cli"]


def test_invalid_model_response_and_threshold_are_typed_failures():
    with pytest.raises(ValueError, match="trace_analysis_invalid_response"):
        trace_analysis.parse_findings("not-json", trace_ids=set(), feedback_ids=set())
    with pytest.raises(ValueError, match="trace_analysis_threshold_positive"):
        trace_analysis.maybe_run(threshold=0)
