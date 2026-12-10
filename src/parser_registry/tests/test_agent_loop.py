import json
import time

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel, ValidationError, model_validator

from parser_registry.agent.loop import _RunState, _handle_message, validation_error_details, validation_error_response
from parser_registry.agent.metrics import make_model_metrics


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


def run_state() -> _RunState:
    return _RunState(
        limits={"max_model_calls": 40, "max_tool_calls": 80, "deadline_seconds": 600},
        started=time.monotonic(),
        budget=make_model_metrics(),
    )


def exchange(state: _RunState, name: str, identifier: str, content: str, **args) -> None:
    call = AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": identifier}])
    _handle_message("model", call, state, None, False, False, None)
    _handle_message("tools", ToolMessage(content=content, tool_call_id=identifier, name=name), state, None, False, False, None)


def test_repeated_failure_asks_for_correction_then_stops():
    state = run_state()
    exchange(state, "inspect", "c1", '{"ok": false, "error": "boom"}', raw="x")
    exchange(state, "inspect", "c1", '{"ok": false, "error": "boom"}', raw="x")
    assert state.pending_correction is not None
    assert "inspect" in state.pending_correction
    with pytest.raises(RuntimeError, match="repeated_failed_tool_operation"):
        exchange(state, "inspect", "c1", '{"ok": false, "error": "boom"}', raw="x")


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
