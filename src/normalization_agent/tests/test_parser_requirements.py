from langchain_core.messages import AIMessage

from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.domain.models.response import NormalizationResponse
from normalization_agent.services.workbench import normalization_work
from parser_agent.domain import Atom, Composite, FieldSpec, Literal, ParserDefinition, make_layer
from parser_agent.engine import build_snapshot


RAW = "denied 22"


def parser_snapshots():
    return build_snapshot(
        literals=[
            Literal(name="ACTION", values=["denied"], negative_examples=["allowed"], description="Action"),
            Literal(name="SP", values=[" "], negative_examples=["\t"], description="Space"),
        ],
        atoms=[Atom(name="COUNT", pattern=r"[0-9]+", positive_examples=["22"], negative_examples=["many"], description="Count")],
        composites=[Composite(
            name="ACTION_COUNT",
            pattern="%{ACTION:action}%{SP}%{COUNT}",
            positive_examples=[RAW],
            negative_examples=["allowed 22"],
            description="Action and uncaptured count",
        )],
        parsers=[ParserDefinition(
            parser_id="test.count",
            family="test",
            layers=[make_layer(id="root", composite="ACTION_COUNT")],
            required_fields=["action"],
            record_schema=[FieldSpec(name="action", source="$.action", description="Action")],
            evidence=[{"raw": RAW, "expected": {"action": "denied"}}],
            negative_evidence=["allowed 22"],
            description="Base parser without count capture",
        )],
        family_descriptions={"test": "Requirements"},
    )


def test_agent_request_extraction_creates_only_parser_requirement_and_feedback(postgres_registry, monkeypatch):
    from normalization_agent import agent as normalization_agent

    base = parser_snapshots()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            request = next(item for item in captured["tools"] if item.name == "request_extraction")
            result = request.invoke({
                "summary": "Need the syntactic count capture",
                "requirement": {
                    "field": "count",
                    "expected_contract": {"type": "integer", "nullable": False},
                    "golden_tests": [{"raw": RAW, "expected": {"count": "22"}}],
                },
            })
            assert result["ok"] is True
            assert result["target_agent"] == "parser"
            captured["result"] = result
            response = NormalizationResponse(
                decision="blocked",
                parser_id="test.count",
                reason="Extraction requirement created.",
                limitations=["Parser must provide the missing capture."],
            )
            return {"messages": [AIMessage(content=response.model_dump_json())]}

    monkeypatch.setattr(normalization_agent, "make_model", lambda: object())
    monkeypatch.setattr(
        normalization_agent,
        "create_agent",
        lambda model, tools, system_prompt, middleware=None, **_: captured.setdefault("tools", tools) and FakeAgent(),
    )
    normalization_agent.suggest(
        "Request capture count",
        RAW,
        "test.count",
        normalization_work(NormalizationSnapshot(), "test.count"),
        parser_snapshot=base,
        normalization_snapshot=NormalizationSnapshot(),
    )

    result = captured["result"]
    artifact = result["requirement"]
    assert artifact["status"] == "pending"
    assert artifact["evidence"] == [RAW]
    from parser_agent.services import requirements as parser_requirements
    parser_req = parser_requirements.get_requirement(result["requirement_id"])
    assert parser_req["status"] == "pending"
    assert parser_req["parser_id"] == "test.count"
    from normalization_agent.storage.feedback import list_feedback
    outgoing = next(
        item
        for item in list_feedback("open", category="extraction_requirement")
        if item["details"].get("requirement_id") == artifact["requirement_id"]
    )
    assert outgoing["target_agent"] == "parser"
    assert outgoing["details"]["parser_requirement_id"] == result["requirement_id"]
