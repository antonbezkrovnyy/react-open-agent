import json
import time

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from parser_agent.agent import loop, metrics, observation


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


def repeated_failure_agent(name: str, error: str):
    """Модель, упорно зовущая один тул с теми же аргументами и получающая отказ."""

    class RepeatedFailedToolAgent:
        def stream(self, *args, **kwargs):
            call = {"name": name, "args": {"raw": "same"}, "id": "call-1"}
            model = AIMessage(content="not-json", tool_calls=[call])
            tool = ToolMessage(
                content=f'{{"ok":false,"error":"{error}"}}',
                tool_call_id="call-1",
                name=name,
                status="error",
            )
            yield {"type": "updates", "data": {"model": {"messages": [model]}}}
            yield {"type": "updates", "data": {"tools": {"messages": [tool]}}}
            yield {"type": "values", "data": {"messages": [model, tool]}}

    return RepeatedFailedToolAgent()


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


class SubmittedResponseAgent:
    def __init__(self, response, case_id):
        self.response = response
        self.case_id = case_id

    def stream(self, *args, **kwargs):
        call = {"name": "submit", "args": {"case_id": self.case_id}, "id": "submit-1"}
        model = AIMessage(content="", tool_calls=[call], usage_metadata={
            "input_tokens": 15, "output_tokens": 15, "total_tokens": 30,
        })
        result = ToolMessage(content=json.dumps({
            "ok": True,
            "submitted": True,
            "case_id": self.case_id,
            "response": self.response.model_dump(mode="json"),
        }), tool_call_id="submit-1", name="submit")
        yield {"type": "updates", "data": {"model": {"messages": [model]}}}
        yield {"type": "updates", "data": {"tools": {"messages": [result]}}}


class SlowAgent:
    def stream(self, *args, **kwargs):
        time.sleep(0.01)
        message = AIMessage(content="not-json")
        yield {"type": "values", "data": {"messages": [message]}}


def test_model_timeout_is_finite(monkeypatch):
    import agent_core.llm as core_llm
    import parser_agent.agent.model as model

    captured = {}

    class FakeModel:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    # сборка модели переехала в agent_core.llm; обвязка (env/dotenv) осталась у парсера
    monkeypatch.setattr(core_llm, "ChatDeepSeek", FakeModel)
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
    assert "case_submit_required" in categories
    assert "research_failed" in categories


def test_valid_final_json_without_current_case_submit_is_not_accepted(postgres_registry, monkeypatch, tmp_path):
    from parser_agent.domain import ParserResponse

    monkeypatch.setenv("PARSER_AGENT_MAX_MODEL_CALLS", "1")
    response = ParserResponse(decision="unknown", log_description="Observed raw", reason="No parser")
    with pytest.raises(RuntimeError, match="agent_model_call_limit"):
        observation.run_observation(
            UnknownResponseAgent(response),
            "valid json without submit",
            show_response=False,
            show_tools=False,
            trace_path=tmp_path / "trace.jsonl",
        )
    categories = {item["category"] for item in postgres_registry.list_feedback("open")}
    assert "case_submit_required" in categories
    assert postgres_registry.list_research_records() == []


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


def test_repeated_identical_failed_mutation_stops(postgres_registry, monkeypatch, tmp_path):
    # Убивает прогон только повтор мутирующей операции (loop._guard_repeated_failure).
    with pytest.raises(RuntimeError, match="repeated_failed_tool_operation"):
        observation.run_observation(
            repeated_failure_agent("save_draft", "invalid_draft"),
            "new raw",
            show_response=False,
            show_tools=False,
            trace_path=tmp_path / "trace.jsonl",
        )
    assert any(
        item["category"] == "research_failed"
        for item in postgres_registry.list_feedback("open")
    )


def test_repeated_identical_failed_readonly_never_stops_run(postgres_registry, monkeypatch, tmp_path):
    # Провал read-only — диагностика, не отказ: цикл шлёт коррекцию, пока не кончится бюджет.
    monkeypatch.setenv("PARSER_AGENT_MAX_MODEL_CALLS", "4")
    with pytest.raises(RuntimeError, match="agent_model_call_limit"):
        observation.run_observation(
            repeated_failure_agent("execute", "no_match"),
            "new raw",
            show_response=False,
            show_tools=False,
            trace_path=tmp_path / "trace.jsonl",
        )


def test_model_budget_is_per_observation_not_corpus_total(postgres_registry, monkeypatch):
    from parser_agent.domain import ParserResponse

    monkeypatch.setenv("PARSER_AGENT_MAX_MODEL_CALLS", "40")
    shared_metrics = metrics.make_model_metrics()
    response = ParserResponse(
        decision="unknown",
        log_description="Observed unknown raw",
        reason="No applicable parser",
    )
    for raw in ["first raw", "second raw"]:
        actual = loop.run_step(
            SubmittedResponseAgent(response, "budget-case"),
            [],
            raw,
            "budget-case",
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
