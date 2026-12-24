"""Бюджет цикла и compaction: лимиты — кодами домена, kill — не слепой."""
import pytest
from langchain_core.messages import AIMessage

from normalization_agent import agent as normalization_agent
from normalization_agent.agent.limits import agent_limits, check_agent_limits
from normalization_agent.services.workbench import normalization_work
from tests.agent_support import blocked, fake_model
from tests.test_normalization import RAW, runtime_snapshot


def test_agent_limits_raise_domain_codes():
    import time

    limits = agent_limits()
    assert set(limits) == {"max_model_calls", "max_tool_calls", "deadline_seconds"}
    with pytest.raises(RuntimeError, match="agent_model_call_limit"):
        check_agent_limits({"model_calls": limits["max_model_calls"] + 1}, 0, time.monotonic(), limits)
    with pytest.raises(RuntimeError, match="agent_tool_call_limit"):
        check_agent_limits({"model_calls": 1}, limits["max_tool_calls"] + 1, time.monotonic(), limits)
    with pytest.raises(RuntimeError, match="agent_deadline_exceeded"):
        check_agent_limits({"model_calls": 1}, 0, time.monotonic() - limits["deadline_seconds"] - 1, limits)


def test_recursion_budget_returns_structured_stop_and_feedback(monkeypatch, postgres_registry):
    from langgraph.errors import GraphRecursionError

    parser_snapshot, normalization_snapshot = runtime_snapshot()

    class FakeAgent:
        def invoke(self, payload, config=None):
            assert config == {"recursion_limit": 200}
            message = AIMessage(content="work", usage_metadata={"input_tokens": 8, "output_tokens": 4, "total_tokens": 12})
            captured["middleware"][1].after_model({"messages": [message]}, None)
            raise GraphRecursionError("limit")

    captured = {}
    fake_model(monkeypatch)
    def create(model, tools, system_prompt, middleware=None, **_):
        captured["middleware"] = middleware
        return FakeAgent()
    monkeypatch.setattr(normalization_agent, "create_agent", create)
    result = normalization_agent.suggest(
        "Имитируй validation loop",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
    )
    assert result["ok"] is False
    assert result["error"] == "agent_recursion_limit"
    assert result["budget"] == {
        "recursion_limit": 200, "exceeded": True, "limits": result["budget"]["limits"],
    }
    assert result["budget"]["limits"] == agent_limits()
    assert result["model_metrics"]["model_calls"] == 1
    assert result["model_metrics"]["total_tokens"] == 12
    from normalization_agent.storage.feedback import list_feedback
    feedback = list_feedback("open", category="validation_loop")
    assert len(feedback) == 1
    assert feedback[0]["details"]["error"] == "agent_recursion_limit"


def test_recursion_kill_recovers_partial_trace(monkeypatch, postgres_registry, tmp_path):
    """GraphRecursionError не привозит сообщения с исключением (усл. кросс-агент
    smoke 2026-12: слепой kill). Partial-история обязана попадать в трассу."""
    import json

    from langgraph.errors import GraphRecursionError
    from langchain_core.messages import ToolMessage

    parser_snapshot, normalization_snapshot = runtime_snapshot()

    class FakeSnapshot:
        values = {"messages": [
            AIMessage(content="работаю", usage_metadata={"input_tokens": 9, "output_tokens": 3, "total_tokens": 12}),
            ToolMessage(content="{}", tool_call_id="call-1", name="inspect_normalization"),
        ]}

    class FakeAgent:
        checkpointer = object()  # прод-агент собирается с InMemorySaver

        def invoke(self, payload, config=None):
            assert "configurable" in config, "для recovery нужен thread на attempt"
            raise GraphRecursionError("limit")

        def get_state(self, config):
            return FakeSnapshot()

    fake_model(monkeypatch)
    monkeypatch.setattr(
        normalization_agent, "create_agent",
        lambda model, tools, system_prompt, middleware=None, **_: FakeAgent(),
    )
    trace = tmp_path / "kill.traces.jsonl"
    result = normalization_agent.suggest(
        "Имитируй слепой kill",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
        trajectory_path=trace,
    )
    assert result["error"] == "agent_recursion_limit"
    rows = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert any(row["event"] == "recursion_partial_recovered" and row["messages"] == 2 for row in rows)
    assert any(row["event"] == "recursion_stop" and row["recovered_messages"] == 2 for row in rows)
    assert sum(1 for row in rows if row["event"] == "message") == 2
    from normalization_agent.storage.feedback import list_feedback
    assert any(item["details"]["error"] == "agent_recursion_limit" for item in list_feedback("open", category="validation_loop"))


def test_compaction_settings_defaults(monkeypatch):
    from normalization_agent.agent.limits import compaction_settings

    monkeypatch.delenv("NORMALIZATION_AGENT_COMPACT_KEEP_ROUNDS", raising=False)
    monkeypatch.delenv("NORMALIZATION_AGENT_COMPACT_PREVIEW", raising=False)
    assert compaction_settings() == {"keep_rounds": 6, "preview_chars": 160}


def test_compaction_middleware_is_wired_with_env_config(monkeypatch, postgres_registry):
    """Прогон нормализатора собирается с kernel-compaction: старые tool-результаты
    сворачиваются в дайджест на уровне model-запроса (история и трасса — полные)."""
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langgraph.errors import GraphRecursionError

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            raise GraphRecursionError("limit")

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("middleware", middleware) and FakeAgent())
    monkeypatch.setenv("NORMALIZATION_AGENT_COMPACT_KEEP_ROUNDS", "1")
    normalization_agent.suggest(
        "Проверь compaction-wiring",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
    )
    assert sum(1 for mw in captured["middleware"] if getattr(mw, "name", "") == "compact_before_model") == 1
    compact = captured["middleware"][-1]

    def round_messages():
        messages = [HumanMessage(content="start")]
        for index in range(3):
            messages.append(AIMessage(content="", tool_calls=[{"name": "inspect_parser", "args": {}, "id": f"c{index}", "type": "tool_call"}]))
            messages.append(ToolMessage(content="y" * 500, tool_call_id=f"c{index}", name="inspect_parser"))
        return messages

    seen = {}

    def handler(request):
        seen["messages"] = request.messages
        return "resp"

    class FakeRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, **overrides):
            return FakeRequest(overrides["messages"])

    compact.wrap_model_call(FakeRequest(round_messages()), handler)
    # keep_rounds=1: два старых tool-результата — дайджест, последний — дословно
    tool_messages = [m for m in seen["messages"] if isinstance(m, ToolMessage)]
    assert all(str(m.content).startswith("[compacted]") for m in tool_messages[:2])
    assert str(tool_messages[2].content) == "y" * 500


@pytest.mark.db
def test_compaction_wiring_folds_old_large_ai_args_without_history_mutation(monkeypatch):
    from langchain_core.messages import HumanMessage, ToolMessage

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            return {"messages": [blocked("test.auth", "Compaction wiring only.")]}

    def create(model, tools, system_prompt, middleware=None, **_):
        captured["middleware"] = middleware
        return FakeAgent()

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", create)
    monkeypatch.setenv("NORMALIZATION_AGENT_COMPACT_KEEP_ROUNDS", "1")
    normalization_agent.suggest(
        "Проверь fold_calls wiring",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
    )
    compact = captured["middleware"][-1]
    large_args = {"definitions": {"normalization_fields": [{"description": "x" * 1000}]}}
    recent_args = {"query": "event_host"}
    messages = [
        HumanMessage(content="start"),
        AIMessage(content="", tool_calls=[{
            "name": "upsert_definitions", "args": large_args, "id": "old", "type": "tool_call",
        }]),
        ToolMessage(content='{"ok": true}', tool_call_id="old", name="upsert_definitions"),
        AIMessage(content="", tool_calls=[{
            "name": "search_fields", "args": recent_args, "id": "recent", "type": "tool_call",
        }]),
        ToolMessage(content='{"ok": true}', tool_call_id="recent", name="search_fields"),
    ]

    class FakeRequest:
        def __init__(self, request_messages):
            self.messages = request_messages

        def override(self, **overrides):
            return FakeRequest(overrides["messages"])

    compact.wrap_model_call(FakeRequest(messages), lambda request: captured.setdefault("request", request))
    folded = captured["request"].messages
    old_call = folded[1].tool_calls[0]
    recent_call = folded[3].tool_calls[0]
    assert old_call["args"]["_compacted"] is True
    assert old_call["args"]["argument_bytes"] > 1000
    assert recent_call["args"] == recent_args
    assert messages[1].tool_calls[0]["args"] == large_args
    assert "_compacted" not in messages[1].tool_calls[0]["args"]
    assert large_args["definitions"]["normalization_fields"][0]["description"] == "x" * 1000
