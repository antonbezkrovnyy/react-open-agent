import time

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from parser_registry.agent import loop, metrics, observation


class InvalidResponseAgent:
    def stream(self, *args, **kwargs):
        message = AIMessage(
            content="not-json",
            usage_metadata={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
        )
        yield {"type": "updates", "data": {"model": {"messages": [message]}}}
        yield {"type": "values", "data": {"messages": [message]}}


class TwoToolsAgent:
    def stream(self, *args, **kwargs):
        message = AIMessage(content="", tool_calls=[
            {"name": "execute", "args": {"raw": "a"}, "id": "call-1"},
            {"name": "execute", "args": {"raw": "b"}, "id": "call-2"},
        ])
        yield {"type": "updates", "data": {"model": {"messages": [message]}}}
        yield {"type": "values", "data": {"messages": [message]}}


class RepeatedFailedToolAgent:
    def stream(self, *args, **kwargs):
        call = {"name": "execute", "args": {"raw": "same"}, "id": "call-1"}
        model = AIMessage(content="not-json", tool_calls=[call])
        tool = ToolMessage(
            content='{"ok":false,"error":"no_match"}',
            tool_call_id="call-1",
            name="execute",
            status="error",
        )
        yield {"type": "updates", "data": {"model": {"messages": [model]}}}
        yield {"type": "updates", "data": {"tools": {"messages": [tool]}}}
        yield {"type": "values", "data": {"messages": [model, tool]}}


class UnknownResponseAgent:
    def __init__(self, response):
        self.response = response

    def stream(self, *args, **kwargs):
        message = AIMessage(
            content=self.response.model_dump_json(),
            usage_metadata={"input_tokens": 15, "output_tokens": 15, "total_tokens": 30},
        )
        yield {"type": "updates", "data": {"model": {"messages": [message]}}}
        yield {"type": "values", "data": {"messages": [message]}}


class SlowAgent:
    def stream(self, *args, **kwargs):
        time.sleep(0.01)
        message = AIMessage(content="not-json")
        yield {"type": "values", "data": {"messages": [message]}}


def test_model_timeout_is_finite(monkeypatch):
    import parser_registry.agent.model as model

    captured = {}

    class FakeModel:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(model, "ChatDeepSeek", FakeModel)
    monkeypatch.setattr(model, "load_dotenv", lambda: None)
    monkeypatch.setenv("PARSER_AI_TIMEOUT_SECONDS", "12.5")
    model.make_model()
    assert captured["timeout"] is not None
    assert captured["max_retries"] == 5


def test_model_call_budget_stops_and_records_feedback(postgres_registry, monkeypatch, tmp_path):
    monkeypatch.setenv("PARSER_AGENT_MAX_MODEL_CALLS", "1")
    with pytest.raises(RuntimeError, match="agent_model_call_limit"):
        observation.run_observation(
            InvalidResponseAgent(),
            "new raw",
            show_response=False,
            show_tools=False,
            trace_path=tmp_path / "trace.jsonl",
        )
    categories = {item["category"] for item in postgres_registry.list_feedback("open")}
    assert "invalid_response" in categories
    assert "research_failed" in categories


def test_tool_call_budget_stops(postgres_registry, monkeypatch, tmp_path):
    monkeypatch.setenv("PARSER_AGENT_MAX_TOOL_CALLS", "1")
    with pytest.raises(RuntimeError, match="agent_tool_call_limit"):
        observation.run_observation(
            TwoToolsAgent(),
            "new raw",
            show_response=False,
            show_tools=False,
            trace_path=tmp_path / "trace.jsonl",
        )


def test_repeated_identical_failed_tool_operation_stops(postgres_registry, monkeypatch, tmp_path):
    with pytest.raises(RuntimeError, match="repeated_failed_tool_operation"):
        observation.run_observation(
            RepeatedFailedToolAgent(),
            "new raw",
            show_response=False,
            show_tools=False,
            trace_path=tmp_path / "trace.jsonl",
        )
    assert any(
        item["category"] == "research_failed"
        for item in postgres_registry.list_feedback("open")
    )


def test_model_budget_is_per_observation_not_corpus_total(postgres_registry, monkeypatch):
    from parser_registry.domain import ParserResponse

    monkeypatch.setenv("PARSER_AGENT_MAX_MODEL_CALLS", "40")
    shared_metrics = metrics.make_model_metrics()
    response = ParserResponse(
        decision="unknown",
        log_description="Observed unknown raw",
        reason="No applicable parser",
    )
    for raw in ["first raw", "second raw"]:
        postgres_registry.report_feedback("test_unknown", "Unknown test raw", [raw], blocking=True)
    for raw in ["first raw", "second raw"]:
        actual = loop.run_step(
            UnknownResponseAgent(response),
            [],
            raw,
            show_response=False,
            show_tools=False,
            model_metrics=shared_metrics,
        )
        assert actual.decision == "unknown"
    assert shared_metrics["model_calls"] == 2
    assert shared_metrics["input_tokens"] == 30
    assert shared_metrics["output_tokens"] == 30
    assert shared_metrics["total_tokens"] == 60


def test_agent_deadline_stops(postgres_registry, monkeypatch, tmp_path):
    monkeypatch.setenv("PARSER_AGENT_DEADLINE_SECONDS", "1")
    times = iter([0.0, 0.0, 2.0])
    monkeypatch.setattr(loop.time, "monotonic", lambda: next(times))
    with pytest.raises(RuntimeError, match="agent_deadline_exceeded"):
        observation.run_observation(
            SlowAgent(),
            "new raw",
            show_response=False,
            show_tools=False,
            trace_path=tmp_path / "trace.jsonl",
        )
