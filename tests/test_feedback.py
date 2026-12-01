import json

from langchain_core.messages import AIMessage, ToolMessage
import pytest

import agent as agent_module
import prompts
import storage
import tools
from schemas import (
    GrokLayer,
    ParserDefinition,
    RecordField,
    Response,
    StructureLayer,
)


@pytest.fixture(autouse=True)
def research_database(tmp_path, monkeypatch):
    monkeypatch.setenv("RESEARCH_DB", str(tmp_path / "feedback.db"))


class FakeAgent:
    def __init__(self, *contents):
        self.contents = contents
        self.calls = 0

    def stream(self, *args, **kwargs):
        content = self.contents[min(self.calls, len(self.contents) - 1)]
        self.calls += 1
        yield {
            "type": "values",
            "data": {"messages": [AIMessage(content=content)]},
        }


def parser_response() -> Response:
    return Response(
        essence="raw observation",
        structure=[StructureLayer(
            path="$",
            format="raw",
            role="value",
            transform=None,
            confidence="observed",
        )],
        strategy=[],
        record_schema=[RecordField(
            name="raw",
            category="dynamic",
            type="string",
            required=True,
            source="$",
        )],
        format_features=[],
        pitfalls=[],
        parser=ParserDefinition(
            kind="grok",
            layers=[GrokLayer(name="raw", source="raw", pattern="alpha")],
        ),
    )


def test_model_tool_reports_deduplicates_and_resolves_feedback():
    arguments = {
        "agent": "parser",
        "category": "ambiguous_semantics",
        "summary": "Не подтверждён смысл поля protocol.",
        "family_id": "example_family",
        "parser_revision": 2,
        "field": "protocol",
        "evidence": ["raw one"],
        "details": {"observed_values": ["IP", "UDP"]},
        "needed": "Нужны документация и дополнительные RAW.",
    }

    first = tools.report_feedback.invoke(arguments)
    second = tools.report_feedback.invoke({
        **arguments,
        "evidence": ["raw two"],
        "blocking": True,
    })

    assert first["deduplicated"] is False
    assert second["deduplicated"] is True
    assert second["id"] == first["id"]
    entry = second["feedback"]
    assert entry["source"] == "model"
    assert entry["status"] == "open"
    assert entry["blocking"] is True
    assert entry["occurrences"] == 2
    assert entry["evidence"] == ["raw one", "raw two"]
    assert entry["details"] == {"observed_values": ["IP", "UDP"]}
    assert storage.list_feedback(family_id="example_family")["count"] == 1

    resolved = storage.resolve_feedback(first["id"], "Смысл подтверждён документацией и regression.")

    assert resolved["feedback"]["status"] == "resolved"
    assert resolved["feedback"]["resolved_at"] is not None
    assert storage.list_feedback()["count"] == 0
    assert storage.list_feedback(status="resolved")["count"] == 1

    reopened = tools.report_feedback.invoke(arguments)

    assert reopened["id"] != first["id"]
    assert reopened["feedback"]["occurrences"] == 1
    assert reopened["feedback"]["status"] == "open"


def test_feedback_can_remain_accepted_uncertainty():
    reported = storage.report_feedback(
        source="model",
        agent="parser",
        category="missing_configuration",
        summary="В timestamp отсутствует год.",
        evidence=["Feb 12 13:00:00 host message"],
    )

    resolved = storage.resolve_feedback(
        reported["id"],
        "Год не выдумывается; исходное значение сохранено без ISO-преобразования.",
        status="accepted_uncertainty",
    )

    assert resolved["feedback"]["status"] == "accepted_uncertainty"
    assert storage.list_feedback()["count"] == 0
    assert storage.list_feedback(status="accepted_uncertainty")["count"] == 1


def test_parser_runner_closes_invalid_response_after_successful_retry(monkeypatch):
    expected = parser_response()
    fake_agent = FakeAgent("not json", expected.model_dump_json())
    monkeypatch.setattr(agent_module, "check_response", lambda response, raw: None)

    actual = agent_module.run_step(fake_agent, [], "alpha", show_response=False, show_tools=False)

    assert actual == expected
    assert fake_agent.calls == 2
    assert storage.list_feedback()["count"] == 0
    resolved = storage.list_feedback(status="resolved")
    assert resolved["count"] == 1
    assert resolved["feedback"][0]["category"] == "invalid_response"
    assert resolved["feedback"][0]["source"] == "runner"
    assert resolved["feedback"][0]["evidence"] == ["alpha"]


def test_parser_runner_closes_validation_problem_after_successful_retry(monkeypatch):
    expected = parser_response()
    problems = iter([
        {
            "error": "parser_validation_failed",
            "message": "Candidate не прошёл RAW.",
            "recovery": "Исправь parser.",
            "details": {"failed_layer": "raw"},
        },
        None,
    ])
    monkeypatch.setattr(agent_module, "check_response", lambda response, raw: next(problems))

    actual = agent_module.run_step(
        FakeAgent(expected.model_dump_json()),
        [],
        "alpha",
        show_response=False,
        show_tools=False,
    )

    assert actual == expected
    resolved = storage.list_feedback(status="resolved")
    assert resolved["count"] == 1
    assert resolved["feedback"][0]["category"] == "parser_validation_failed"
    assert resolved["feedback"][0]["details"] == {"failed_layer": "raw"}


def test_unexpected_research_failure_remains_open_and_blocking(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(agent_module, "run_step", fail)

    with pytest.raises(RuntimeError, match="model unavailable"):
        agent_module.run_observation(None, "raw evidence")

    opened = storage.list_feedback()
    assert opened["count"] == 1
    entry = opened["feedback"][0]
    assert entry["category"] == "research_failed"
    assert entry["blocking"] is True
    assert entry["status"] == "open"
    assert entry["evidence"] == ["raw evidence"]


def test_feedback_tools_and_instructions_are_available_to_parser_agent():
    names = {item.name for item in tools.TOOLS}

    assert {"report_feedback", "list_open_feedback", "get_feedback", "resolve_feedback"} <= names
    assert "agent=parser" in prompts.SYSTEM_PROMPT


def test_parser_runner_collects_model_usage(monkeypatch):
    expected = parser_response()
    message = AIMessage(
        content=expected.model_dump_json(),
        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
    )

    class UsageAgent:
        def stream(self, *args, **kwargs):
            yield {"type": "updates", "data": {"model": {"messages": [message]}}}
            yield {"type": "values", "data": {"messages": [message]}}

    monkeypatch.setattr(agent_module, "check_response", lambda response, raw: None)
    metrics = agent_module.make_model_metrics()

    actual = agent_module.run_step(
        UsageAgent(),
        [],
        "alpha",
        show_response=False,
        show_tools=False,
        model_metrics=metrics,
    )

    assert actual == expected
    assert metrics == {
        "model_calls": 1,
        "input_tokens": 10,
        "output_tokens": 5,
        "total_tokens": 15,
        "token_usage_status": "available",
    }


def test_observation_includes_diagnosis_in_same_human_message(monkeypatch):
    expected = parser_response()
    captured = []

    class CaptureAgent:
        def stream(self, *args, **kwargs):
            captured.append(args[0]["messages"][0].content)
            yield {
                "type": "values",
                "data": {"messages": [AIMessage(content=expected.model_dump_json())]},
            }

    monkeypatch.setattr(agent_module, "check_response", lambda response, raw: None)
    monkeypatch.setattr(agent_module, "sibling_evidence_diff", lambda raw, diagnosis: {
        "family_id": "login_result",
        "revision": 1,
        "siblings": [{"evidence": "<34>alpha", "raw_change": " via TLS"}],
    })

    actual, _ = agent_module.run_observation(
        CaptureAgent(),
        "alpha",
        show_response=False,
        show_tools=False,
        diagnosis={"depth": 1, "input_value": "payload"},
    )

    assert actual == expected
    assert len(captured) == 1
    assert "NodeDiagnosis" in captured[0]
    assert '"input_value": "payload"' in captured[0]
    assert "Компактный diff" in captured[0]
    assert '"raw_change": " via TLS"' in captured[0]


def test_parser_runner_accepts_fenced_json_response(monkeypatch):
    expected = parser_response()
    fake_agent = FakeAgent(f"```json\n{expected.model_dump_json(indent=2)}\n```")
    monkeypatch.setattr(agent_module, "check_response", lambda response, raw: None)

    actual = agent_module.run_step(fake_agent, [], "alpha", show_response=False, show_tools=False)

    assert actual == expected
    assert fake_agent.calls == 1


def test_observation_trace_records_full_tool_arguments_results_and_duplicates(monkeypatch, tmp_path):
    expected = parser_response()
    calls = [{
        "name": "execute_grok",
        "args": {"pattern": "alpha", "input": "alpha"},
        "id": "call-1",
        "type": "tool_call",
    }, {
        "name": "execute_grok",
        "args": {"pattern": "alpha", "input": "alpha"},
        "id": "call-2",
        "type": "tool_call",
    }]

    class ToolAgent:
        def stream(self, *args, **kwargs):
            yield {
                "type": "updates",
                "data": {"model": {"messages": [AIMessage(content="", tool_calls=calls)]}},
            }
            for call in calls:
                yield {
                    "type": "updates",
                    "data": {"tools": {"messages": [ToolMessage(
                        content='{"ok": false, "residual": "alpha"}',
                        name="execute_grok",
                        tool_call_id=call["id"],
                    )]}},
                }
            final = AIMessage(content=expected.model_dump_json())
            yield {"type": "updates", "data": {"model": {"messages": [final]}}}
            yield {"type": "values", "data": {"messages": [final]}}

    monkeypatch.setattr(agent_module, "check_response", lambda response, raw: None)
    trace_metrics = {}

    actual, research_id = agent_module.run_observation(
        ToolAgent(),
        "alpha",
        show_response=False,
        show_tools=False,
        trace_context={"line": 13},
        trace_metrics=trace_metrics,
    )

    assert actual == expected
    assert research_id == 1
    assert trace_metrics["tools"]["execute_grok"]["calls"] == 2
    assert trace_metrics["tools"]["execute_grok"]["duplicate_calls"] == 1
    assert trace_metrics["duplicate_tool_calls"] == 1
    events = [
        json.loads(line)
        for line in tmp_path.joinpath("feedback.traces.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    tool_calls = [event for event in events if event["event"] == "tool_call"]
    messages = [event for event in events if event["event"] == "message"]
    assert tool_calls[0]["arguments"] == {"pattern": "alpha", "input": "alpha"}
    assert tool_calls[1]["duplicate"] is True
    assert any(event["source"] == "tools" and "residual" in event["content"] for event in messages)
    assert events[0]["event"] == "trace_start"
    assert events[0]["line"] == 13
    assert events[-1]["event"] == "research_saved"
    assert any(event["event"] == "response_accepted" for event in events)


def test_model_uses_sdk_retries(monkeypatch):
    captured = {}

    class FakeModel:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(agent_module, "ChatDeepSeek", FakeModel)
    monkeypatch.setattr(agent_module, "load_dotenv", lambda: None)

    agent_module.make_model()

    assert captured["max_retries"] == 5
