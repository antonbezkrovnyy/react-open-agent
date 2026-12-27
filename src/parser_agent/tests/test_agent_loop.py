import json
import time

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel, ValidationError, model_validator

from parser_agent.agent.loop import _RunState, _handle_message, validation_error_details, validation_error_response
from parser_agent.agent.metrics import make_model_metrics


class FailingModel(BaseModel):
    value: int

    @model_validator(mode="after")
    def check(self):
        raise ValueError("value is not acceptable")


def test_validation_error_details_are_json_safe():
    with pytest.raises(ValidationError) as captured:
        FailingModel(value=1)
    assert isinstance(captured.value.errors()[0]["ctx"]["error"], ValueError)

    details = validation_error_details(captured.value)
    assert json.loads(json.dumps(details)) == details
    assert "value is not acceptable" in json.dumps(details)

    response = json.loads(validation_error_response(captured.value))
    assert response["ok"] is False
    assert response["error"] == "invalid_response"
    assert response["invalid_parameters"][0]["parameter"] == "arguments"
    assert "value is not acceptable" in response["invalid_parameters"][0]["problem"]


@pytest.mark.mp
def test_parser_id_family_error_includes_valid_example():
    from parser_agent.domain.mp.response import MpParserResponse

    with pytest.raises(ValidationError) as captured:
        MpParserResponse(
            decision="new_formula",
            parser_id="cisco_asa.syslog",
            family="other",
            reason="test",
            formula_sha256="a" * 64,
        )
    response = json.loads(validation_error_response(captured.value, code="invalid_tool_arguments"))
    assert response["invalid_parameters"][0]["valid_example"] == {
        "parser_id": "vendor.product.message.variant",
        "family": "vendor.product.message",
    }


def run_state() -> _RunState:
    return _RunState(
        limits={"max_model_calls": 40, "max_tool_calls": 80, "deadline_seconds": 600},
        started=time.monotonic(),
        budget=make_model_metrics(),
        case_id="c1",
    )


def exchange(state: _RunState, name: str, identifier: str, content: str, **args) -> None:
    call = AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": identifier}])
    _handle_message("model", call, state, None, False, False, None)
    _handle_message("tools", ToolMessage(content=content, tool_call_id=identifier, name=name), state, None, False, False, None)


def test_repeated_readonly_failure_asks_correction_without_stopping():
    # Провал read-only инструмента — диагностические данные: коррекция, но не отказ.
    state = run_state()
    exchange(state, "inspect", "c1", '{"ok": false, "error": "boom"}', raw="x")
    exchange(state, "inspect", "c1", '{"ok": false, "error": "boom"}', raw="x")
    assert state.pending_correction is not None
    assert "inspect" in state.pending_correction
    exchange(state, "inspect", "c1", '{"ok": false, "error": "boom"}', raw="x")
    assert state.pending_correction is not None


def test_repeated_mutation_failure_stops_run():
    state = run_state()
    exchange(state, "save_draft", "d1", '{"ok": false, "error": "invalid_draft"}')
    exchange(state, "save_draft", "d1", '{"ok": false, "error": "invalid_draft"}')
    assert state.pending_correction is not None
    with pytest.raises(RuntimeError, match="repeated_failed_tool_operation"):
        exchange(state, "save_draft", "d1", '{"ok": false, "error": "invalid_draft"}')


def test_repeated_validation_of_unchanged_draft_requires_a_content_change():
    state = run_state()
    failed = json.dumps({
        "ok": False,
        "draft_id": "draft-stalled",
        "issues": [{"kind": "positive_evidence", "error": "missing_required_fields:hit_cnt"}],
    })
    exchange(state, "validate_draft", "v1", failed, case_id="c1", scope="release")
    assert state.failed_validation_count == 1
    exchange(state, "validate_draft", "v2", failed, case_id="c1", scope="release")
    correction = json.loads(state.pending_correction)
    assert correction["error"] == "draft_validation_no_progress"
    assert correction["draft_id"] == "draft-stalled"

    state.pending_correction = None
    exchange(state, "save_draft", "s1", '{"ok": true, "draft_id": "draft-stalled"}', case_id="c1")
    exchange(state, "validate_draft", "v3", failed, case_id="c1", scope="release")
    assert state.failed_validation_count == 3
    assert json.loads(state.pending_correction)["error"] == "draft_validation_no_progress"

    state.pending_correction = None
    exchange(state, "save_draft", "s2", '{"ok": true, "draft_id": "draft-changed"}', case_id="c1")
    changed_failed = json.dumps({**json.loads(failed), "draft_id": "draft-changed"})
    exchange(state, "validate_draft", "v4", changed_failed, case_id="c1", scope="release")
    assert state.failed_validation == ("draft-changed", "release")
    assert state.failed_validation_count == 1
    assert state.pending_correction is None


def test_parallel_tool_results_are_all_processed():
    from parser_agent.agent.loop import _consume_stream

    calls = [
        {"name": "inspect", "args": {"raw": "a"}, "id": "c1"},
        {"name": "inspect", "args": {"raw": "b"}, "id": "c2"},
    ]

    class FakeAgent:
        def stream(self, state, **kwargs):
            yield {"type": "updates", "data": {"model": {"messages": [AIMessage(content="", tool_calls=calls)]}}}
            yield {"type": "updates", "data": {"tools": {"messages": [
                ToolMessage(content='{"ok": true}', tool_call_id="c1", name="inspect"),
                ToolMessage(content='{"ok": false, "error": "boom"}', tool_call_id="c2", name="inspect"),
            ]}}}
            yield {"type": "values", "data": {"messages": []}}

    state = run_state()
    _consume_stream(FakeAgent(), [], state, None, False, False, None)
    assert state.tool_calls == 2
    # ни одна pending-операция не утекла: учтены оба параллельных результата
    assert state.pending_tool_operations == {}


def test_successful_submit_stops_before_another_model_call():
    from parser_agent.agent.loop import _consume_stream

    submit_call = AIMessage(content="", tool_calls=[{"name": "submit", "args": {"case_id": "c1"}, "id": "s1"}])
    submit_result = ToolMessage(
        content=json.dumps({
            "ok": True,
            "submitted": True,
            "case_id": "c1",
            "response": {"decision": "reuse", "parser_id": "test.auth", "log_description": "x", "reason": "done"},
        }),
        tool_call_id="s1",
        name="submit",
    )
    unexpected_model = AIMessage(
        content="must not be consumed",
        usage_metadata={"input_tokens": 999, "output_tokens": 0, "total_tokens": 999},
    )

    class FakeAgent:
        def stream(self, state, **kwargs):
            yield {"type": "updates", "data": {"model": {"messages": [submit_call]}}}
            yield {"type": "updates", "data": {"tools": {"messages": [submit_result]}}}
            yield {"type": "updates", "data": {"model": {"messages": [unexpected_model]}}}

    state = run_state()
    _consume_stream(FakeAgent(), [], state, None, False, False, None)
    assert state.submitted_response is not None
    assert state.budget["model_calls"] == 1
    assert state.tool_calls == 1


def test_case_feedback_resolves_only_after_non_unknown_submit(monkeypatch):
    from parser_agent.agent.loop import _resolve_model_feedback
    from parser_agent.domain.models import ParserResponse
    from parser_agent.services import feedback

    state = run_state()
    exchange(
        state,
        "feedback",
        "f1",
        '{"ok": true, "id": 7, "blocking": true}',
        action="report",
        category="contract_sync",
        summary="temporary",
        blocking=True,
    )
    assert state.model_feedback_ids == [7]
    resolved = []
    monkeypatch.setattr(feedback, "resolve_recovered", lambda ids, resolution: resolved.append((ids, resolution)))
    response = ParserResponse(decision="reuse", parser_id="test.auth", log_description="x", reason="done")
    _resolve_model_feedback(response, state)
    assert resolved == [([7], "Submit текущего case прошёл все Registry checks.")]

    unknown = ParserResponse(decision="unknown", parser_id=None, log_description="x", reason="uncertain")
    _resolve_model_feedback(unknown, state)
    assert len(resolved) == 1


def test_submit_from_another_case_is_not_accepted():
    state = run_state()
    exchange(state, "submit", "s1", json.dumps({
        "ok": True,
        "submitted": True,
        "case_id": "other-case",
        "response": {"decision": "reuse", "parser_id": "test.auth", "log_description": "x", "reason": "done"},
    }), case_id="other-case")
    assert state.submitted_response is None
    assert state.pending_correction is not None
    assert json.loads(state.pending_correction)["error"] == "case_scope_mismatch"


def test_custom_stream_chunks_route_by_kind(tmp_path):
    """compaction-фолды (kind=compaction) и checkpoint-лидеры — один custom-канал;
    трасса обязана различать их, иначе свёртка станет невидимой в бою."""
    from agent_core.trajectory import TrajectoryRecorder
    from parser_agent.agent.loop import _consume_stream

    class FakeAgent:
        def stream(self, state, **kwargs):
            yield {"type": "custom", "data": {"kind": "compaction", "folded": 3}}
            yield {"type": "custom", "data": {"tool_calls": 10, "marker": "TRAJECTORY_CHECKPOINT:10", "attempts": []}}
            yield {"type": "values", "data": {"messages": []}}

    trace = tmp_path / "custom.traces.jsonl"
    recorder = TrajectoryRecorder(trace)
    state = run_state()
    _consume_stream(FakeAgent(), [], state, recorder, False, False, None)
    recorder.close()
    rows = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    compaction = next(row for row in rows if row["event"] == "compaction")
    assert compaction["folded"] == 3
    checkpoint = next(row for row in rows if row["event"] == "trajectory_checkpoint")
    assert checkpoint["tool_calls"] == 10


def test_compaction_settings_defaults(monkeypatch):
    from parser_agent.agent.limits import compaction_settings

    monkeypatch.delenv("PARSER_AGENT_COMPACT_KEEP_ROUNDS", raising=False)
    monkeypatch.delenv("PARSER_AGENT_COMPACT_PREVIEW", raising=False)
    assert compaction_settings() == {"keep_rounds": 6, "preview_chars": 160}


def test_repeated_failure_is_allowed_after_a_registry_mutation():
    state = run_state()
    exchange(state, "inspect", "c1", '{"ok": false, "error": "boom"}', raw="x")
    exchange(state, "publish_draft", "p1", '{"ok": true}', draft_id="d")
    exchange(state, "inspect", "c1", '{"ok": false, "error": "boom"}', raw="x")
    assert state.pending_correction is None


def test_different_arguments_are_not_the_same_operation():
    state = run_state()
    exchange(state, "inspect", "c1", '{"ok": false, "error": "boom"}', raw="x")
    exchange(state, "inspect", "c2", '{"ok": false, "error": "boom"}', raw="y")
    assert state.pending_correction is None
