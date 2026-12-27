import json

from langchain_core.messages import AIMessage, ToolMessage
import pytest

from normalization_agent import agent as normalization_agent
from normalization_agent.agent import loop as agent_loop
from normalization_agent.agent.limits import agent_limits
from normalization_agent.agent.session import NormalizationSession
from normalization_agent.agent.tools import build_tools
from normalization_agent.domain.models.registry import (
    EvidenceCase,
    FieldDefinition,
    NormalizationDefinitionsEdit,
    NormalizationProfileEdit,
)
from normalization_agent.domain.models.transformations import (
    SemanticCapability,
    SemanticExample,
    TransformationContract,
)
from normalization_agent.services.workbench import normalization_work
from parser_agent.domain import Composite, Literal, ParserDefinition, make_layer
from parser_agent.domain.models.contracts import parser_output_contract
from parser_agent.engine import build_snapshot
from tests.agent_support import accepted, blocked, fake_model
from tests.test_normalization import RAW, runtime_snapshot


def required_bundle() -> list[SemanticCapability]:
    return [
        SemanticCapability(
            semantic_capability="event.value",
            expected_contract=TransformationContract(type="string", source_capture="$.event"),
            evidence=[SemanticExample(raw=RAW, value="Accepted", source_value="Accepted")],
        ),
        SemanticCapability(
            semantic_capability="outcome.domain",
            expected_contract=TransformationContract(
                type="string",
                source_capture="$.event",
                allowed_values=["success", "failure", "unknown"],
            ),
            evidence=[SemanticExample(raw=RAW, value="success", source_value="Accepted")],
        ),
    ]


def test_upsert_definitions_typed_behavior_matrix():
    parser_snapshot, snapshot = runtime_snapshot()

    def session():
        return NormalizationSession(
            "task",
            RAW,
            "test.auth",
            normalization_work(snapshot, "test.auth"),
            parser_snapshot,
            snapshot,
        )

    assert session().upsert_definitions({})["error"] == "empty_definitions"
    assert session().upsert_definitions(NormalizationDefinitionsEdit())["error"] == "empty_definitions"

    field = FieldDefinition(name="behavior_field", type="string", description="Behavior fixture")
    field_only = session().upsert_definitions(NormalizationDefinitionsEdit(normalization_fields=[field]))
    assert field_only["ok"] is True, field_only

    source = snapshot.normalization_profiles[0]
    profile_payload = {
        "rules": [rule.model_dump(mode="json") for rule in source.rules],
        "components": [],
        "required_fields": source.required_fields,
        "allowed_fields": source.allowed_fields,
        "conflict_policy": source.conflict_policy,
        "evidence": [case.model_dump(mode="json") for case in source.evidence],
        "negative_evidence": source.negative_evidence,
    }
    profile = NormalizationProfileEdit.model_validate(profile_payload)
    profile_only = session().upsert_definitions(NormalizationDefinitionsEdit(normalization_profiles=[profile]))
    assert profile_only["ok"] is True, profile_only

    full = session().upsert_definitions(NormalizationDefinitionsEdit(
        normalization_fields=[field],
        normalization_profiles=[profile],
    ))
    assert full["ok"] is True, full

    wrong_scope = session().upsert_definitions({
        "normalization_profiles": [{**profile_payload, "parser_id": "other.parser"}],
    })
    assert wrong_scope["error"] == "parser_scope_forbidden"
    matching_scope = session().upsert_profile(source.model_dump(mode="json"))
    assert matching_scope["ok"] is True, matching_scope
    assert {"parser_id", "parser_release", "parser_schema_version"} <= set(
        NormalizationProfileEdit.model_json_schema()["properties"]
    )
    assert session().upsert_profile({**profile_payload, "parser_release": 999})["error"] == "parser_scope_forbidden"
    assert session().upsert_profile({**profile_payload, "parser_schema_version": "wrong"})["error"] == "parser_scope_forbidden"


def test_requirement_bundle_validation_blocks_and_recovers_in_same_session():
    parser_snapshot, snapshot = runtime_snapshot()
    session = NormalizationSession(
        "task",
        RAW,
        "test.auth",
        normalization_work(snapshot, "test.auth"),
        parser_snapshot,
        snapshot,
        required_capabilities=required_bundle(),
    )
    assert session.validate()["ok"] is True

    outcome = next(field for field in snapshot.normalization_fields if field.name == "outcome")
    incomplete = outcome.model_copy(update={"allowed_values": ["success", "failure"]})
    assert session.upsert_field(incomplete)["ok"] is True

    rejected = session.validate()

    assert rejected["ok"] is False
    assert rejected["error"] == "requirement_readback_required"
    assert rejected["missing_capabilities"] == ["outcome.domain"]
    assert "allowed_values" in rejected["recovery"]

    assert session.upsert_field(outcome)["ok"] is True
    recovered = session.validate()
    assert recovered["ok"] is True, recovered


def test_incomplete_bundle_cannot_submit_and_recovers_without_new_case(monkeypatch, postgres_registry):
    parser_snapshot, snapshot = runtime_snapshot()
    import normalization_agent.services.parser_registry as parser_registry_shim
    from normalization_agent.services.cases import get_case, start_case
    from normalization_agent.storage.releases import load_active

    monkeypatch.setattr(parser_registry_shim, "load_active", lambda: parser_snapshot)
    case = start_case("test.auth", RAW)
    session = NormalizationSession(
        "task",
        RAW,
        "test.auth",
        normalization_work(snapshot, "test.auth"),
        parser_snapshot,
        snapshot,
        allow_save=True,
        case_id=case["case_id"],
        required_capabilities=required_bundle(),
    )
    tools = {tool.name: tool for tool in build_tools(session, include_case_tools=True)}
    tools["set_case"].invoke({
        "case_id": case["case_id"],
        "reason": "Resolve the complete semantic bundle",
        "unused_capture_reasons": {"host": "Peer hostname is outside this normalized profile"},
    })
    outcome = next(field for field in snapshot.normalization_fields if field.name == "outcome")
    assert tools["upsert_field"].invoke({
        "field": outcome.model_copy(update={"allowed_values": ["success", "failure"]}),
    })["ok"] is True

    rejected = tools["submit"].invoke({"case_id": case["case_id"]})

    assert rejected["ok"] is False
    assert rejected["error"] == "requirement_readback_required"
    assert rejected["missing_capabilities"] == ["outcome.domain"]
    assert get_case(case["case_id"])["status"] == "open"
    assert load_active().version == 0

    assert tools["upsert_field"].invoke({"field": outcome})["ok"] is True
    recovered = tools["submit"].invoke({"case_id": case["case_id"]})

    assert recovered["ok"] is True, recovered
    assert get_case(case["case_id"])["status"] == "submitted"
    assert load_active().version == 0


def test_agent_is_separate_scoped_and_returns_local_verified_work(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    source_parser = parser_snapshot.parsers[0]
    other_raw = "Denied 23 host1"
    other_parser = ParserDefinition(
        parser_id="test.other",
        family="test",
        layers=[make_layer(id="root", composite="OTHER_LINE")],
        required_fields=source_parser.required_fields,
        record_schema=source_parser.record_schema,
        evidence=[{"raw": other_raw, "expected": {"event": "Denied", "port": "23", "host": "host1"}}],
        negative_evidence=[RAW],
        description="Independent normalization runtime fixture",
    )
    parser_snapshot = build_snapshot(
        literals=[*parser_snapshot.literals, Literal(
            name="OTHER_ACTION", values=["Denied"], negative_examples=["Accepted"], description="Other action",
        )],
        atoms=parser_snapshot.atoms,
        composites=[*parser_snapshot.composites, Composite(
            name="OTHER_LINE",
            pattern="%{OTHER_ACTION:event}%{SP}%{PORT:port}%{SP}%{HOST:host}",
            positive_examples=[other_raw],
            negative_examples=[RAW],
            description="Other authentication line",
        )],
        parsers=[source_parser, other_parser],
        family_descriptions=parser_snapshot.family_descriptions,
    )
    source_profile = normalization_snapshot.normalization_profiles[0]
    other_profile = source_profile.model_copy(update={
        "parser_id": "test.other",
        "parser_schema_version": parser_output_contract(other_parser, parser_snapshot.version).schema_version,
        "evidence": [EvidenceCase(raw=other_raw, expected={
            "event": "Denied",
            "outcome": "failure",
            "auth_method": "publickey",
            "source_port": 23,
            "parser_id": "test.other",
        })],
        "negative_evidence": [RAW],
    })
    normalization_snapshot = normalization_snapshot.model_copy(update={
        "lookups": [lookup.model_copy(update={"entries": {**lookup.entries, "Denied": "failure"}})
                    for lookup in normalization_snapshot.lookups],
        "normalization_profiles": [source_profile, other_profile],
    }).identified()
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
            assert validation["ok"] is True, validation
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
    assert {profile["parser_id"] for profile in result["work"]["normalization_profiles"]} == {"test.auth", "test.other"}
    assert result["work"]["normalization_fields"] != work["normalization_fields"]
    assert work["normalization_fields"] == normalization_work(normalization_snapshot, "test.auth")["normalization_fields"]
    assert result["model_metrics"]["model_calls"] == 1
    assert result["model_metrics"]["total_tokens"] == 12
    assert captured["config"] == {"recursion_limit": 200}
    assert result["budget"] == {
        "recursion_limit": 200, "exceeded": False, "limits": result["budget"]["limits"],
    }
    assert result["budget"]["limits"] == agent_limits()
    names = [item.name for item in captured["tools"]]
    assert names == [
        "inspect_parser",
        "execute_parser",
        "search_fields",
        "search_components",
        "inspect_definition",
        "search_lookups",
        "search_transforms",
        "list_transform_implementations",
        "search_profiles",
        "search_research",
        "web_search",
        "upsert_definitions",
        "upsert_component",
        "upsert_field",
        "upsert_lookup",
        "upsert_transform",
        "upsert_profile",
        "upsert_mapping",
        "preview_normalization",
        "validate_draft",
        "request_extraction",
        "explain",
        "report_capability_feedback",
    ]
    assert {"set_case", "case_status", "submit"}.isdisjoint(names)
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
                inputs=["event", "port"],
                rules=[
                    {"name": "event_value", "field": "event", "source": "capture:$.event"},
                    {"name": "source_port_value", "field": "source_port", "source": "capture:$.port"},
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
            return {"messages": [accepted(tools, "test.auth", "Draft passed the release gates.", decision="reuse")]}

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


def test_agent_reuse_returns_successful_noop_draft_and_unchanged_publication(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    from normalization_agent.services.publication import publish_draft
    from normalization_agent.storage.drafts import save_draft

    saved = save_draft(normalization_snapshot, parser_release=parser_snapshot.version)
    published = publish_draft(saved["draft_id"], parser_snapshot)
    assert published["ok"] is True
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            return {"messages": [accepted(tools, "test.auth", "Active profile already covers the observation.", decision="reuse")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(
        normalization_agent,
        "create_agent",
        lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent(),
    )
    result = normalization_agent.suggest(
        "Reuse the active profile",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
        allow_save=True,
        allow_publish=True,
    )
    assert result["ok"] is True, result["error"]
    assert result["draft"] == {"ok": True, "draft_id": None}
    assert result["publish"]["ok"] is True
    assert result["publish"]["status"] == "unchanged"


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
            return {"messages": [accepted(tools, "test.auth", "Invalid upsert rejected without partial mutation.", decision="reuse")]}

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
    work["normalization_profiles"][0]["rules"][0]["source"] = "capture:$.missing"
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            if not captured.get("previewed"):
                preview = next(item for item in captured["tools"] if item.name == "preview_normalization")
                first = preview.invoke({"raw": RAW})
                second = preview.invoke({"raw": RAW})
                assert first["stop_required"] is False
                assert second["stop_required"] is True
                captured["previewed"] = True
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
    assert payload["exception_type"] == "RuntimeError"
    assert message.status == "error"
    assert message.tool_call_id == "call-error"
    from normalization_agent.storage.feedback import list_feedback
    feedback = list_feedback(None, category="tool_execution_failed")
    assert len(feedback) == 1
    assert feedback[0]["details"]["tool_name"] == "preview_normalization"
    assert "boom" in feedback[0]["details"]["error"]


def test_agent_can_register_field_with_allowed_values_and_enforce_it_in_preview(monkeypatch):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            field = next(item for item in normalization_snapshot.normalization_fields if item.name == "event")
            updated = tools["upsert_field"].invoke({"field": {
                **field.model_dump(mode="json"),
                "allowed_values": ["Accepted", "Failed"],
            }})
            assert updated["ok"] is True
            assert tools["preview_normalization"].invoke({"raw": RAW})["ok"] is True
            assert tools["validate_draft"].invoke({})["ok"] is True
            return {"messages": [accepted(tools, "test.auth", "Field allowed_values registered and enforced.")]}

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent())
    result = normalization_agent.suggest(
        "Register allowed values for event",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
    )
    assert result["ok"] is True
    assert next(
        field for field in result["work"]["normalization_fields"] if field["name"] == "event"
    )["allowed_values"] == ["Accepted", "Failed"]
    assert result["preview"]["normalized"]["event"] == "Accepted"


def test_agent_upserts_complete_definition_bundle_atomically(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            bundle = normalization_work(normalization_snapshot, "test.auth")
            bundle["normalization_fields"] = [
                {**field, "allowed_values": ["Accepted", "Failed"]} if field["name"] == "event" else field
                for field in bundle["normalization_fields"]
            ]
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
    assert next(
        field for field in result["work"]["normalization_fields"] if field["name"] == "event"
    )["allowed_values"] == ["Accepted", "Failed"]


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
            return {"messages": [accepted(tools, "test.auth", "Structured response completed after recovery.", decision="reuse")]}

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
    assert result["response"]["decision"] == "reuse"
    assert result["response"]["state_hash"] == result["validation"]["state_hash"]


def test_trajectory_records_prompt_hash_messages_and_summary(monkeypatch, tmp_path, postgres_registry):
    import json

    from normalization_agent.agent.prompts import PROMPT_VERSION, prompt_hash, system_prompt

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}
    trace_path = tmp_path / "run.trace.jsonl"

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            return {"messages": [*payload["messages"], accepted(tools, "test.auth", "Готово", decision="reuse")]}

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
            return {"messages": [*payload["messages"], accepted(tools, "test.auth", "Готово", decision="reuse")]}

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


@pytest.mark.parametrize(
    ("max_tool_calls", "expected_ok", "mutate_after_submit", "skip_initial_validation"),
    [(80, True, False, False), (0, False, False, False), (80, False, True, False), (80, True, False, True)],
)
def test_terminal_submit_requires_no_additional_model_turn(
    monkeypatch, postgres_registry, max_tool_calls, expected_ok, mutate_after_submit, skip_initial_validation,
):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    import normalization_agent.services.parser_registry as parser_registry_shim
    monkeypatch.setattr(parser_registry_shim, "load_active", lambda: parser_snapshot)
    from normalization_agent.services.cases import start_case
    from normalization_agent.services.publication import publish_draft
    from normalization_agent.storage.drafts import save_draft

    saved = save_draft(normalization_snapshot, parser_release=parser_snapshot.version)
    assert publish_draft(saved["draft_id"], parser_snapshot)["ok"] is True
    case = start_case("test.auth", RAW)
    fake_model(monkeypatch)
    monkeypatch.setattr(agent_loop, "agent_limits", lambda: {
        "max_model_calls": 40, "max_tool_calls": max_tool_calls, "deadline_seconds": 600,
    })
    captured = {}
    turns = {"count": 0}

    class FakeAgent:
        def invoke(self, payload, config=None):
            turns["count"] += 1
            tools = {item.name: item for item in captured["tools"]}
            if not skip_initial_validation:
                validation = tools["validate_draft"].invoke({})
                assert validation["ok"] is True
            tools["set_case"].invoke({"case_id": case["case_id"], "reason": "active release covers the row", "unused_capture_reasons": {"host": "Peer hostname is not required by this normalized profile"}})
            submitted = tools["submit"].invoke({"case_id": case["case_id"]})
            assert submitted["ok"] is True
            if mutate_after_submit:
                changed = tools["upsert_field"].invoke({"field": {
                    "name": "post_submit_change", "type": "string", "description": "Must not reuse old submit",
                }})
                assert changed["ok"] is True
                assert tools["validate_draft"].invoke({})["ok"] is True
            call = AIMessage(content="", tool_calls=[{
                "id": "submit-1", "name": "submit", "args": {"case_id": case["case_id"]},
            }])
            result = ToolMessage(content=json.dumps(submitted), tool_call_id="submit-1", name="submit")
            return {"messages": [*payload["messages"], call, result, AIMessage(content="ignored after submit")]}

    monkeypatch.setattr(
        normalization_agent, "create_agent",
        lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent(),
    )
    result = normalization_agent.suggest(
        "Проверь покрытие строки активным релизом",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
        allow_save=True,
        case_id=case["case_id"],
    )
    assert result["ok"] is expected_ok, result
    assert turns["count"] == 1
    assert result["case"]["status"] == "submitted"
    if expected_ok:
        assert result["response"]["decision"] == "reuse"
    elif mutate_after_submit:
        assert result["error"] == "case_draft_changed"
        assert result["budget"]["exceeded"] is False
    else:
        assert result["error"] == "agent_tool_call_limit"
        assert result["budget"]["exceeded"] is True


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
                return {"messages": [*payload["messages"], accepted(tools, "test.auth", "covers the row", decision="reuse")]}
            tools["set_case"].invoke({"case_id": case["case_id"], "reason": "active release covers the row", "unused_capture_reasons": {"host": "Peer hostname is not required by this normalized profile"}})
            submitted = tools["submit"].invoke({"case_id": case["case_id"]})
            assert submitted["ok"] is True, submitted
            return {"messages": [*payload["messages"], accepted(tools, "test.auth", "covers the row", decision="reuse")]}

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
        "field_metadata": final["form"]["submitted_result"]["field_metadata"],
        "unused_capture_reasons": {"host": "Peer hostname is not required by this normalized profile"},
        "blocking_feedback_ids": [],
    }
    assert "draft" not in result, "reuse без изменений не заводит черновик"


@pytest.mark.parametrize(("scenario", "expected", "wrong"), [
    ("reuse", "reuse", "extend"),
    ("extend", "extend", "reuse"),
    ("new_profile", "new_profile", "blocked"),
    ("blocked", "blocked", "reuse"),
])
def test_case_less_wrong_decision_is_rejected_for_every_derived_branch(
    monkeypatch, postgres_registry, scenario, expected, wrong,
):
    from normalization_agent.domain.models.registry import NormalizationSnapshot
    from normalization_agent.domain.models.response import NormalizationResponse

    parser_snapshot, snapshot = runtime_snapshot()
    base = NormalizationSnapshot() if scenario == "new_profile" else snapshot
    raw = "Failed 22 host1" if scenario == "blocked" else RAW
    captured = {}
    turns = {"count": 0}

    class FakeAgent:
        def invoke(self, payload, config=None):
            turns["count"] += 1
            if turns["count"] == 2:
                captured["recovery"] = json.loads(payload["messages"][-1].content)
            tools = {item.name: item for item in captured["tools"]}
            if scenario == "extend" and turns["count"] == 1:
                assert tools["upsert_field"].invoke({"field": {
                    "name": "decision_extension", "type": "string", "description": "Derived extend fixture",
                }})["ok"] is True
            validation = tools["validate_draft"].invoke({})
            assert validation["ok"] is True, validation
            decision = wrong if turns["count"] == 1 else expected
            response = NormalizationResponse(
                decision=decision,
                parser_id="test.auth",
                reason="Decision must be derived from registry facts.",
                state_hash=validation["state_hash"],
                limitations=["Parser rejects this observation."] if decision == "blocked" else [],
            )
            return {"messages": [*payload["messages"], AIMessage(content=response.model_dump_json())]}

    fake_model(monkeypatch)
    monkeypatch.setattr(
        normalization_agent, "create_agent",
        lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent(),
    )
    result = normalization_agent.suggest(
        "Return a verified decision without case tools",
        raw,
        "test.auth",
        normalization_work(snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=base,
    )

    assert turns["count"] == 2, result
    assert captured["recovery"]["error"] == "decision_mismatch"
    assert captured["recovery"]["expected_decision"] == expected
    assert captured["recovery"]["actual_decision"] == wrong
    assert result["response"]["decision"] == expected
    assert result["ok"] is (expected != "blocked")
    from normalization_agent.storage.feedback import list_feedback
    assert list_feedback("open", category="decision_mismatch") == []


@pytest.mark.parametrize("target_mode", ["native", "mp"])
def test_controller_rejects_mismatched_case_before_model_or_case_writes(
    monkeypatch, postgres_registry, target_mode,
):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    import normalization_agent.services.parser_registry as parser_registry_shim
    monkeypatch.setattr(parser_registry_shim, "load_active", lambda: parser_snapshot)
    from normalization_agent.services.cases import get_case, start_case

    wrong_cases = [start_case("test.other", RAW), start_case("test.auth", "Failed 22 host1")]
    fake_model(monkeypatch)
    monkeypatch.setattr(
        normalization_agent, "create_agent",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("model must not start")),
    )
    for wrong in wrong_cases:
        with pytest.raises(ValueError, match="case_scope_mismatch"):
            normalization_agent.suggest(
                "Use only the bound observation",
                RAW,
                "test.auth",
                normalization_work(normalization_snapshot, "test.auth"),
                parser_snapshot=parser_snapshot,
                normalization_snapshot=normalization_snapshot,
                case_id=wrong["case_id"],
                target_mode=target_mode,
            )
        assert get_case(wrong["case_id"])["form"]["reason"] is None
        assert get_case(wrong["case_id"])["form"]["draft_id"] is None


def test_failed_submit_can_repair_and_resubmit_latest_draft(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    import normalization_agent.services.parser_registry as parser_registry_shim
    monkeypatch.setattr(parser_registry_shim, "load_active", lambda: parser_snapshot)
    from normalization_agent.services.cases import get_case, start_case
    from normalization_agent.services.publication import publish_draft
    from normalization_agent.storage.drafts import save_draft

    saved = save_draft(normalization_snapshot, parser_release=parser_snapshot.version)
    assert publish_draft(saved["draft_id"], parser_snapshot)["ok"] is True
    case = start_case("test.auth", RAW)
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {item.name: item for item in captured["tools"]}
            assert tools["upsert_field"].invoke({"field": {
                "name": "before_failed_submit", "type": "string", "description": "First saved candidate",
            }})["ok"] is True
            first = tools["submit"].invoke({"case_id": case["case_id"]})
            assert first["error"] == "case_form_incomplete"
            first_draft_id = get_case(case["case_id"])["form"]["draft_id"]
            assert first_draft_id is not None
            assert get_case(case["case_id"])["status"] == "open"

            assert tools["upsert_field"].invoke({"field": {
                "name": "after_failed_submit", "type": "string", "description": "Repaired saved candidate",
            }})["ok"] is True
            assert tools["set_case"].invoke({
                "case_id": case["case_id"],
                "reason": "The repaired candidate now has a complete observation form",
                "unused_capture_reasons": {"host": "Peer hostname is not required by this normalized profile"},
            })["ok"] is True
            second = tools["submit"].invoke({"case_id": case["case_id"]})
            assert second["ok"] is True, second
            second_draft_id = second["case"]["form"]["submitted_result"]["draft_id"]
            assert second_draft_id is not None and second_draft_id != first_draft_id
            captured["draft_ids"] = (first_draft_id, second_draft_id)
            call = AIMessage(content="", tool_calls=[{
                "id": "submit-repaired", "name": "submit", "args": {"case_id": case["case_id"]},
            }])
            message = ToolMessage(
                content=json.dumps(second), tool_call_id="submit-repaired", name="submit",
            )
            return {"messages": [*payload["messages"], call, message]}

    fake_model(monkeypatch)
    monkeypatch.setattr(
        normalization_agent, "create_agent",
        lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent(),
    )
    result = normalization_agent.suggest(
        "Repair the failed submission and submit the latest draft",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
        allow_save=True,
        case_id=case["case_id"],
    )

    assert result["ok"] is True, result
    first_draft_id, second_draft_id = captured["draft_ids"]
    assert result["draft"]["draft_id"] == second_draft_id != first_draft_id
    assert result["case"]["form"]["submitted_result"]["draft_id"] == second_draft_id
    assert result["response"]["decision"] == "extend"
