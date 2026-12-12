from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from normalization_agent import agent as normalization_agent
from normalization_agent.agent.limits import agent_limits, check_agent_limits
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.domain.models.response import NormalizationResponse
from normalization_agent.services.workbench import normalization_work
from tests.test_normalization import RAW, runtime_snapshot


def fake_model(monkeypatch):
    monkeypatch.setattr(normalization_agent, "make_model", lambda: object())


def accepted(tools, parser_id, reason, usage=None):
    validation = tools["validate_draft"].invoke({})
    assert validation["ok"] is True, validation
    response = NormalizationResponse(
        decision="extend",
        parser_id=parser_id,
        reason=reason,
        state_hash=validation["state_hash"],
    )
    return AIMessage(content=response.model_dump_json(), **({} if usage is None else {"usage_metadata": usage}))


def blocked(parser_id, reason):
    response = NormalizationResponse(
        decision="blocked",
        parser_id=parser_id,
        reason=reason,
        limitations=[reason],
    )
    return AIMessage(content=response.model_dump_json())


def test_agent_is_separate_scoped_and_returns_local_verified_work(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            captured["config"] = config
            tools = {item.name: item for item in captured["tools"]}
            inspection = tools["inspect_parser"].invoke({"parser_id": "test.auth"})
            assert inspection["ok"] is True
            assert inspection["parser"]["parser_id"] == "test.auth"
            assert len(inspection["parser"]["evidence"]) == 1
            assert all("sources" not in field for field in inspection["parser"]["record_schema"])
            assert tools["inspect_parser"].invoke({"parser_id": "other.parser"})["error"] == "parser_scope_forbidden"
            executed = tools["execute_parser"].invoke({"parser_id": "test.auth", "raw": RAW})
            assert executed["captures"]["event"] == "Accepted"
            found = tools["search_fields"].invoke({"query": "source_port", "mode": "exact"})
            assert found["items"][0]["name"] == "source_port"
            updated = tools["upsert_field"].invoke({"field": {
                "name": "source_port",
                "type": "integer",
                "description": "Reused peer source port",
                "aliases": ["src_port"],
            }})
            assert updated["reused"] is True
            batch = tools["upsert_profile"].invoke({"profile": work["normalization_profiles"][0]})
            assert batch["ok"] is True
            assert batch["rules"] == 5
            point = tools["upsert_mapping"].invoke({
                "rule": work["normalization_profiles"][0]["rules"][0],
                "negative_evidence": ["Failed 22 host1"],
            })
            assert point["ok"] is True
            preview = tools["preview_normalization"].invoke({"raw": RAW})
            assert preview["ok"] is True
            validation = tools["validate_draft"].invoke({})
            assert validation["ok"] is True
            return {"messages": [accepted(
                tools,
                "test.auth",
                "FieldDefinition reused; Evidence and lineage pass.",
                usage={"input_tokens": 8, "output_tokens": 4, "total_tokens": 12},
            )]}

    def create(model, tools, system_prompt, middleware=None, **_):
        captured["tools"] = tools
        captured["prompt"] = system_prompt
        captured["middleware"] = middleware
        return FakeAgent()

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", create)
    work = normalization_work(normalization_snapshot, "test.auth")
    result = normalization_agent.suggest("Уточни описание source_port", RAW, "test.auth", work, parser_snapshot=parser_snapshot, normalization_snapshot=normalization_snapshot)
    assert result["ok"] is True
    assert result["preview"]["normalized"]["source_port"] == 22
    assert result["work"]["normalization_profiles"][0]["negative_evidence"] == ["Failed 22 host1"]
    assert result["work"]["normalization_fields"] != work["normalization_fields"]
    assert work["normalization_fields"] == normalization_work(normalization_snapshot, "test.auth")["normalization_fields"]
    assert result["model_metrics"]["model_calls"] == 1
    assert result["model_metrics"]["total_tokens"] == 12
    assert captured["config"] == {"recursion_limit": 100}
    assert result["budget"] == {
        "recursion_limit": 100, "exceeded": False, "limits": result["budget"]["limits"],
    }
    assert result["budget"]["limits"] == agent_limits()
    names = [item.name for item in captured["tools"]]
    assert names == [
        "inspect_parser",
        "execute_parser",
        "search_fields",
        "search_components",
        "inspect_definition",
        "search_value_sets",
        "search_lookups",
        "search_transforms",
        "search_profiles",
        "search_research",
        "web_search",
        "upsert_definitions",
        "upsert_component",
        "upsert_field",
        "upsert_value_set",
        "upsert_lookup",
        "upsert_transform",
        "upsert_profile",
        "upsert_mapping",
        "preview_normalization",
        "validate_draft",
        "request_extraction",
        "report_capability_feedback",
        "set_case",
        "case_status",
        "submit",
    ]
    assert "save_draft" not in names
    assert "publish_draft" not in names
    assert captured["middleware"][0] == normalization_agent.handle_normalization_tool_errors
    assert isinstance(captured["middleware"][1], normalization_agent.NormalizationMetricsMiddleware)
    assert "save_draft" not in captured["prompt"] or "Сохранение" in captured["prompt"]


def test_agent_does_not_execute_arbitrary_transform_and_reports_capability(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()

    class FakeAgent:
        def invoke(self, payload, config=None):
            transform = next(item for item in captured["tools"] if item.name == "upsert_transform")
            result = transform.invoke({"transform": {
                "name": "custom",
                "description": "Arbitrary model code",
                "input_type": "string",
                "output_type": "string",
                "implementation": "exec_model_python",
                "positive_examples": [{"input": "x", "expected": "x"}],
                "negative_examples": [{"input": "y", "error": "no"}],
            }})
            assert result["ok"] is False
            assert result["stop_required"] is True
            return {"messages": [blocked("test.auth", "A registered pure transform implementation is required.")]}

    captured = {}
    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest(
        "Добавь произвольный Transform",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot, normalization_snapshot=normalization_snapshot,
    )
    assert "work" not in result
    from normalization_agent.storage.feedback import list_feedback
    feedback = list_feedback("open")
    assert any(item["category"] == "unsupported_transform" for item in feedback)
    assert all("exec_model_python" not in str(transform) for transform in result["preview"]["fields"].values())


def test_agent_can_create_search_and_bind_reusable_component(monkeypatch, postgres_registry):
    from normalization_agent.domain.models.registry import NormalizationComponent

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            component = NormalizationComponent(
                name="generic_event_context",
                description="Текст события и порт источника",
                inputs=[
                    {"name": "event", "description": "Текст события", "type": "string"},
                    {"name": "port", "description": "Порт источника", "type": "integer"},
                ],
                rules=[
                    {"name": "event_value", "field": "event", "kind": "capture", "source": "$.event"},
                    {"name": "source_port_value", "field": "source_port", "kind": "capture", "source": "$.port"},
                ],
            ).identified()
            captured["component"] = component
            created = tools["upsert_component"].invoke({"component": component.model_dump(mode="json")})
            assert created["ok"] is True
            found = tools["search_components"].invoke({"query": "generic_event_context", "mode": "exact"})
            assert found["items"][0]["name"] == "generic_event_context"
            profile = normalization_work(normalization_snapshot, "test.auth")["normalization_profiles"][0]
            profile["rules"] = [rule for rule in profile["rules"] if rule["field"] not in {"event", "source_port"}]
            profile["components"] = [{
                "name": "generic_event_context",
                "component": "generic_event_context",
                "inputs": {"event": "$.event", "port": "$.port"},
            }]
            updated = tools["upsert_profile"].invoke({"profile": profile})
            assert updated["ok"] is True
            preview = tools["preview_normalization"].invoke({"raw": RAW})
            assert preview["ok"] is True, preview["errors"]
            assert preview["normalized"]["source_port"] == 22
            assert all(item["component"] == "generic_event_context" for item in preview["lineage"] if item["field"] in {"event", "source_port"})
            assert tools["validate_draft"].invoke({})["ok"] is True
            return {"messages": [accepted(tools, "test.auth", "NormalizationComponent reused through a binding.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest(
        "Переиспользуй generic_event_context",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
    )
    assert result["ok"] is True
    binding = result["work"]["normalization_profiles"][0]["components"][0]
    assert binding["component_hash"] == captured["component"].component_hash


def test_agent_save_and_publish_use_existing_gates(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            assert "save_draft" not in tools
            assert "publish_draft" not in tools
            return {"messages": [accepted(tools, "test.auth", "Draft passed the release gates.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest(
        "Сохрани и опубликуй проверенную нормализацию",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot, normalization_snapshot=normalization_snapshot,
        allow_save=True,
        allow_publish=True,
    )
    assert result["draft"]["ok"] is True
    assert result["publish"]["ok"] is True
    assert result["publish"]["status"] == "published"
    assert result["publish"]["version"] == 1
    from normalization_agent.storage.releases import load_active
    assert load_active().version == 1
    assert postgres_registry.load_active().version == 0


def test_capability_feedback_supports_all_required_categories(postgres_registry):
    from normalization_agent.storage.feedback import CAPABILITY_CATEGORIES, capability_problem, list_feedback

    assert CAPABILITY_CATEGORIES == {
        "missing_tool",
        "overbroad_tool",
        "unclear_tool_contract",
        "missing_context",
        "missing_evidence",
        "unsupported_transform",
        "validation_loop",
    }
    for category in sorted(CAPABILITY_CATEGORIES):
        saved = capability_problem(category, "Проверка", "Ограничение", proposed_contract="Явный контракт")
        assert saved["ok"] is True
    assert {item["category"] for item in list_feedback("open")} == CAPABILITY_CATEGORIES


def test_recursion_budget_returns_structured_stop_and_feedback(monkeypatch, postgres_registry):
    from langgraph.errors import GraphRecursionError

    parser_snapshot, normalization_snapshot = runtime_snapshot()

    class FakeAgent:
        def invoke(self, payload, config=None):
            assert config == {"recursion_limit": 100}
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
        "recursion_limit": 100, "exceeded": True, "limits": result["budget"]["limits"],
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


def test_failed_upsert_mapping_does_not_mutate_local_work(monkeypatch):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            failed = tools["upsert_mapping"].invoke({
                "rule": normalization_snapshot.normalization_profiles[0].rules[0].model_dump(mode="json"),
                "evidence": [],
            })
            assert failed["ok"] is False
            validation = tools["validate_draft"].invoke({})
            assert validation["ok"] is True
            preview = tools["preview_normalization"].invoke({"raw": RAW})
            assert preview["normalized"]["event"] == "Accepted"
            return {"messages": [accepted(tools, "test.auth", "Invalid upsert rejected without partial mutation.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest(
        "Проверь атомарность mapping",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
    )
    assert result["ok"] is True
    assert result["changes"] == []
    assert "work" not in result


def test_repeated_failed_preview_stops_with_validation_loop_feedback(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    work = normalization_work(normalization_snapshot, "test.auth")
    work["normalization_profiles"][0]["rules"][0]["source"] = "$.missing"
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            preview = next(item for item in captured["tools"] if item.name == "preview_normalization")
            first = preview.invoke({"raw": RAW})
            second = preview.invoke({"raw": RAW})
            assert first["stop_required"] is False
            assert second["stop_required"] is True
            return {"messages": [blocked("test.auth", "Stopped before a third identical preview.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest("Проверь missing source", RAW, "test.auth", work, parser_snapshot=parser_snapshot, normalization_snapshot=normalization_snapshot)
    assert result["ok"] is False
    from normalization_agent.storage.feedback import list_feedback
    assert any(item["category"] == "validation_loop" for item in list_feedback("open"))


def test_tool_exception_becomes_structured_message_and_capability_feedback(postgres_registry):
    import json
    from types import SimpleNamespace

    request = SimpleNamespace(tool_call={
        "id": "call-error",
        "name": "preview_normalization",
        "args": {"raw": RAW},
    })

    def fail(_request):
        raise RuntimeError("boom")

    message = normalization_agent.handle_normalization_tool_errors.wrap_tool_call(request, fail)
    payload = json.loads(message.content)
    assert payload["ok"] is False
    assert payload["error"] == "tool_execution_failed"
    assert message.status == "error"
    assert message.tool_call_id == "call-error"
    from normalization_agent.storage.feedback import list_feedback
    feedback = list_feedback(None, category="tool_execution_failed")
    assert len(feedback) == 1
    assert feedback[0]["details"]["tool_name"] == "preview_normalization"
    assert "boom" in feedback[0]["details"]["error"]


def test_agent_can_register_value_set_and_enforce_it_in_preview(monkeypatch):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            created = tools["upsert_value_set"].invoke({"value_set": {
                "name": "event_verdict",
                "description": "Allowed event words",
                "description_en": "Allowed event words",
                "values": [
                    {"value": "Accepted", "description": "Accepted event", "description_en": "Accepted event"},
                    {"value": "Failed", "description": "Failed event", "description_en": "Failed event"},
                ],
            }})
            assert created["ok"] is True
            field = next(item for item in normalization_snapshot.normalization_fields if item.name == "event")
            updated = tools["upsert_field"].invoke({"field": {
                **field.model_dump(mode="json"),
                "value_set": "event_verdict",
            }})
            assert updated["ok"] is True
            assert tools["preview_normalization"].invoke({"raw": RAW})["ok"] is True
            assert tools["validate_draft"].invoke({})["ok"] is True
            return {"messages": [accepted(tools, "test.auth", "ValueSet registered and enforced.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest(
        "Register the event ValueSet",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
    )
    assert result["ok"] is True
    assert {item["name"] for item in result["work"]["value_sets"]} == {"auth_outcome", "event_verdict"}
    assert result["preview"]["normalized"]["event"] == "Accepted"


def test_agent_upserts_complete_definition_bundle_atomically(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            bundle = normalization_work(normalization_snapshot, "test.auth")
            bundle["normalization_fields"] = [
                {**field, "value_set": "event_verdict"} if field["name"] == "event" else field
                for field in bundle["normalization_fields"]
            ]
            bundle["value_sets"].append({
                "name": "event_verdict",
                "description": "Event words",
                "description_en": "Event words",
                "values": [{"value": "Accepted", "description": "Accepted", "description_en": "Accepted"}],
            })
            updated = tools["upsert_definitions"].invoke({"definitions": bundle})
            assert updated["ok"] is True, updated
            assert updated["counts"]["normalization_fields"] == 5
            assert updated["counts"]["normalization_profiles"] == 1
            assert tools["preview_normalization"].invoke({"raw": RAW})["ok"] is True
            assert tools["validate_draft"].invoke({})["ok"] is True
            return {"messages": [accepted(tools, "test.auth", "Complete bundle verified.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest(
        "Build the full bundle",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
    )
    assert result["ok"] is True
    assert len(result["changes"]) == 1
    assert result["changes"][0]["operation"] == "upsert_definitions"
    assert {item["name"] for item in result["work"]["value_sets"]} == {"auth_outcome", "event_verdict"}


def test_premature_text_response_is_rejected_and_repaired_with_structured_response(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {"calls": 0}

    class FakeAgent:
        def invoke(self, payload, config=None):
            captured["calls"] += 1
            tools = {item.name: item for item in captured["tools"]}
            if captured["calls"] == 1:
                return {"messages": [AIMessage(content="Found the collection names. Resubmitting atomically.")]}
            recovery = payload["messages"][-1]
            assert recovery.type == "human"
            assert "invalid_structured_response" in recovery.content
            return {"messages": [accepted(tools, "test.auth", "Structured response completed after recovery.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest(
        "Complete the profile",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
    )
    assert result["ok"] is True
    assert result["completion_attempts"] == 2
    assert result["response"]["decision"] == "extend"
    assert result["response"]["state_hash"] == result["validation"]["state_hash"]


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


def test_web_search_guards_reject_raw_and_delegate_success(monkeypatch):
    """Гарды обезличивания — те же, что у парсера (общий сервис), сеть не трогается."""
    from normalization_agent.agent import tools as tools_module
    from normalization_agent.agent.tools import TOOL_ERROR_CODES, build_tools

    assert {"empty_query", "unsafe_query", "invalid_limit", "searxng_unavailable"} <= TOOL_ERROR_CODES
    session = SimpleNamespace(
        parser_id="test.auth", message="", raw="", candidate=lambda: NormalizationSnapshot(),
        allow_save=False, saved_drafts=set(),
    )
    web_search = {item.name: item for item in build_tools(session)}["web_search"]
    assert web_search.mutates is False
    assert web_search.invoke({"query": ""})["error"] == "empty_query"
    # гарды: IP и мультистрока/длина >300 (как в parser test_web_search) — до любой сети
    assert web_search.invoke({"query": "solaris sshd 192.0.2.1 denied"})["error"] == "unsafe_query"
    assert web_search.invoke({"query": "Junos denied\n<134>Oct 21 host sshd[1]: Accepted"})["error"] == "unsafe_query"
    assert web_search.invoke({"query": "solaris sshd auth.info message id", "limit": 11})["error"] == "invalid_limit"
    monkeypatch.setattr(
        tools_module, "searxng_search",
        lambda query, limit: {"ok": True, "query": query, "count": 0, "results": []},
    )
    assert web_search.invoke({"query": "solaris sshd auth.info", "limit": 3})["ok"] is True


def test_checkpoint_fires_every_interval_only_once():
    from langchain_core.messages import HumanMessage, ToolMessage

    from normalization_agent.agent.checkpoint import checkpoint_for_messages

    messages = []
    for index in range(10):
        messages.append(AIMessage(content="", tool_calls=[
            {"id": f"c{index}", "name": "search_fields", "args": {"query": f"q{index}"}, "type": "tool_call"},
        ]))
        messages.append(ToolMessage(content='{"ok": true}', tool_call_id=f"c{index}", name="search_fields"))
    checkpoint = checkpoint_for_messages(messages)
    assert checkpoint is not None
    assert checkpoint["tool_calls"] == 10
    assert "Attempt ledger" in checkpoint["prompt"] and "MEMORY" in checkpoint["prompt"]
    # как middleware: вставленный промпт с маркером виден advance'у — повтор не дублируется
    messages.append(HumanMessage(content=checkpoint["prompt"]))
    assert checkpoint_for_messages(messages) is None


def test_trajectory_records_prompt_hash_messages_and_summary(monkeypatch, tmp_path, postgres_registry):
    import json

    from normalization_agent.agent.prompts import PROMPT_VERSION, prompt_hash, system_prompt

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}
    trace_path = tmp_path / "run.trace.jsonl"

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            return {"messages": [*payload["messages"], accepted(tools, "test.auth", "Готово")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(
        normalization_agent, "create_agent",
        lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent(),
    )
    result = normalization_agent.suggest(
        "Собери трассу", RAW, "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot, normalization_snapshot=normalization_snapshot,
        trajectory_path=trace_path,
    )
    assert result["ok"] is True, result
    rows = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["event"] == "trace_start"
    assert rows[0]["prompt_version"] == PROMPT_VERSION
    assert rows[0]["system_prompt_hash"] == prompt_hash(system_prompt())
    assert any(row["event"] == "message" for row in rows)
    assert any(row["event"] == "trace_end" and row["ok"] is True for row in rows)
    assert rows[-1]["event"] == "trace_summary"


def test_kill_guard_stops_repeated_mutating_failure(monkeypatch, postgres_registry):
    import json

    from langchain_core.messages import ToolMessage

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}
    args = {"field": {"name": "broken_field", "description": "x", "type": "string"}}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            assert tools["upsert_field"].mutates is True, "guard бьёт только мутирующие тулы"
            failure = json.dumps({"ok": False, "error": "tool_execution_failed"})
            messages = list(payload["messages"])
            for index in range(3):
                call_id = f"call-{index}"
                messages.append(AIMessage(content="", tool_calls=[
                    {"id": call_id, "name": "upsert_field", "args": args, "type": "tool_call"},
                ]))
                messages.append(ToolMessage(
                    content=failure, tool_call_id=call_id, name="upsert_field", status="error",
                ))
            return {"messages": messages}

    fake_model(monkeypatch)
    monkeypatch.setattr(
        normalization_agent, "create_agent",
        lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent(),
    )
    result = normalization_agent.suggest(
        "Сломай upsert", RAW, "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot, normalization_snapshot=normalization_snapshot,
    )
    assert result["ok"] is False
    assert result["error"] == "repeated_failed_tool_operation"
    from normalization_agent.storage.feedback import list_feedback
    assert any(item["category"] == "repeated_failed_tool_operation" for item in list_feedback("open"))


def test_runner_feedback_closes_after_recovery(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}
    turns = {"n": 0}

    class FakeAgent:
        def invoke(self, payload, config=None):
            turns["n"] += 1
            if turns["n"] == 1:
                return {"messages": [*payload["messages"], AIMessage(content="не JSON")]}
            tools = {item.name: item for item in captured["tools"]}
            return {"messages": [*payload["messages"], accepted(tools, "test.auth", "Готово")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(
        normalization_agent, "create_agent",
        lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent(),
    )
    result = normalization_agent.suggest(
        "Ответь валидно со второй попытки", RAW, "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot, normalization_snapshot=normalization_snapshot,
    )
    assert result["ok"] is True, result
    assert result["completion_attempts"] == 2
    from normalization_agent.storage.feedback import list_feedback
    # провал зафиксирован раннером и замкнут принятым ответом (контуру, а не разовой жалобе)
    rows = list_feedback(None, category="invalid_structured_response")
    assert rows and rows[0]["status"] == "resolved"
    assert list_feedback("open", category="invalid_structured_response") == []


def test_capability_feedback_accepts_custom_categories(postgres_registry):
    from normalization_agent.storage.feedback import capability_problem, list_feedback
    saved = capability_problem("search_backend", "Check reuse", "Search backend is unavailable")
    assert saved["ok"] is True
    assert list_feedback("open", category="search_backend")[0]["summary"] == "Search backend is unavailable"


def test_case_form_gate_requires_submit_before_final_answer(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    import normalization_agent.services.parser_registry as parser_registry_shim
    monkeypatch.setattr(parser_registry_shim, "load_active", lambda: parser_snapshot)
    from normalization_agent.services.cases import get_case, start_case
    from normalization_agent.services.publication import publish_draft
    from normalization_agent.storage.drafts import save_draft

    saved = save_draft(normalization_snapshot, parser_release=parser_snapshot.version)
    assert publish_draft(saved["draft_id"], parser_snapshot)["ok"] is True
    case = start_case("test.auth", RAW)

    fake_model(monkeypatch)
    captured = {}
    turns = {"n": 0}

    class FakeAgent:
        def invoke(self, payload, config=None):
            turns["n"] += 1
            tools = {item.name: item for item in captured["tools"]}
            if turns["n"] == 1:
                # модель пытается уйти валидным ответом без submit - гейт не пропустит
                return {"messages": [*payload["messages"], accepted(tools, "test.auth", "covers the row")]}
            tools["set_case"].invoke({"case_id": case["case_id"], "reason": "active release covers the row"})
            submitted = tools["submit"].invoke({"case_id": case["case_id"]})
            assert submitted["ok"] is True, submitted
            return {"messages": [*payload["messages"], accepted(tools, "test.auth", "covers the row")]}

    monkeypatch.setattr(
        normalization_agent, "create_agent",
        lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent(),
    )
    result = normalization_agent.suggest(
        "Проверь покрытие строки активным релизом",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot, normalization_snapshot=normalization_snapshot,
        allow_save=True,
        case_id=case["case_id"],
    )
    assert turns["n"] == 2, "гейт не должен пускать ответ без закрытого наблюдения"
    assert result["ok"] is True, result
    final = get_case(case["case_id"])
    assert final["status"] == "submitted"
    # reuse: работа не менялась - черновик не заведён, вердикт выведен кодом
    assert final["form"]["submitted_result"] == {
        "verdict": "reuse", "parser_id": "test.auth", "normalization_release": 1,
        "draft_id": None, "normalized": final["form"]["submitted_result"]["normalized"],
        "blocking_feedback_ids": [],
    }
    assert "draft" not in result, "reuse без изменений не заводит черновик"
