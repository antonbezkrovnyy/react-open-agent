from langchain_core.messages import AIMessage

from normalization import agent as normalization_agent
from normalization.workbench import normalization_work
from tests.test_normalization import RAW, runtime_snapshot


def fake_model(monkeypatch):
    monkeypatch.setattr(normalization_agent, "make_model", lambda: object())


def test_agent_is_separate_scoped_and_returns_local_verified_work(monkeypatch):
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
            return {"messages": [AIMessage(
                content="FieldDefinition переиспользован; Evidence и lineage проходят.",
                usage_metadata={"input_tokens": 8, "output_tokens": 4, "total_tokens": 12},
            )]}

    def create(model, tools, system_prompt, middleware=None):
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
    assert captured["config"] == {"recursion_limit": 50}
    assert result["budget"] == {"recursion_limit": 50, "exceeded": False}
    names = [item.name for item in captured["tools"]]
    assert names == [
        "inspect_parser",
        "execute_parser",
        "search_fields",
        "search_components",
        "upsert_component",
        "upsert_field",
        "upsert_lookup",
        "upsert_transform",
        "upsert_profile",
        "upsert_mapping",
        "preview_normalization",
        "validate_draft",
        "request_extraction",
        "report_capability_feedback",
    ]
    assert "save_draft" not in names
    assert "publish_draft" not in names
    assert captured["middleware"] == [normalization_agent.handle_normalization_tool_errors]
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
            return {"messages": [AIMessage(content="Остановлено: нужна зарегистрированная чистая реализация.")]}

    captured = {}
    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest(
        "Добавь произвольный Transform",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot, normalization_snapshot=normalization_snapshot,
    )
    assert "work" not in result
    feedback = postgres_registry.list_feedback("open")
    assert any(item["category"] == "unsupported_transform" for item in feedback)
    assert all("exec_model_python" not in str(transform) for transform in result["preview"]["fields"].values())


def test_agent_can_create_search_and_bind_reusable_component(monkeypatch):
    from normalization.schemas import NormalizationComponent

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
            return {"messages": [AIMessage(content="NormalizationComponent переиспользован через binding.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None: captured.setdefault("tools", tools) and FakeAgent())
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
            missing = tools["publish_draft"].invoke({"draft_id": "not-local", "confirm": True})
            assert missing["ok"] is False
            saved = tools["save_draft"].invoke({"confirm": True})
            assert saved["ok"] is True
            published = tools["publish_draft"].invoke({"draft_id": saved["draft_id"], "confirm": True})
            assert published["ok"] is True
            return {"messages": [AIMessage(content="Draft прошёл существующие gates.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None: captured.setdefault("tools", tools) and FakeAgent())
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
    from normalization import storage as normalization_storage
    assert normalization_storage.load_active().version == 1
    assert postgres_registry.load_active().version == 0


def test_capability_feedback_supports_all_required_categories(postgres_registry):
    from parser_registry.services.feedback import CAPABILITY_CATEGORIES, capability_problem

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
    assert {item["category"] for item in postgres_registry.list_feedback("open")} == CAPABILITY_CATEGORIES


def test_recursion_budget_returns_structured_stop_and_feedback(monkeypatch, postgres_registry):
    from langgraph.errors import GraphRecursionError

    parser_snapshot, normalization_snapshot = runtime_snapshot()

    class FakeAgent:
        def invoke(self, payload, config=None):
            assert config == {"recursion_limit": 50}
            raise GraphRecursionError("limit")

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None: FakeAgent())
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
    assert result["budget"] == {"recursion_limit": 50, "exceeded": True}
    assert result["model_metrics"]["model_calls"] == 0
    feedback = postgres_registry.list_feedback("open", agent="normalization", category="validation_loop")
    assert len(feedback) == 1
    assert feedback[0]["details"]["error"] == "agent_recursion_limit"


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
            return {"messages": [AIMessage(content="Невалидный upsert отклонён без частичной mutation.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None: captured.setdefault("tools", tools) and FakeAgent())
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
            return {"messages": [AIMessage(content="Остановлено без третьего повторения.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest("Проверь missing source", RAW, "test.auth", work, parser_snapshot=parser_snapshot, normalization_snapshot=normalization_snapshot)
    assert result["ok"] is False
    assert any(item["category"] == "validation_loop" for item in postgres_registry.list_feedback("open"))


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
    feedback = postgres_registry.list_feedback(None, agent="normalization", category="tool_execution_failed")
    assert len(feedback) == 1
    assert feedback[0]["details"]["tool_name"] == "preview_normalization"
    assert "boom" in feedback[0]["details"]["error"]
