import hashlib
import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from tests.examples.cisco_registry import publish_cisco
from parser_agent.domain.models import ParserResponse
from parser_agent.domain.mp.response import MpParserResponse


@pytest.mark.native
def test_agent_has_exact_thirteen_native_operations(postgres_registry):
    from parser_agent.agent.tools import REGISTRY_TOOLS
    assert [item.name for item in REGISTRY_TOOLS] == [
        "inspect", "web_search", "execute", "save_draft", "preview_draft", "remove_components",
        "validate_draft", "publish_draft", "feedback", "explain", "set_case", "case_status", "submit",
    ]


@pytest.mark.acceptance
def test_tools_execute_by_stable_names(postgres_registry):
    from parser_agent.agent import tools as registry_tools
    publish_cisco()
    snapshot = postgres_registry.load_active()
    raw = snapshot.parsers[0].evidence[0].raw
    expected = snapshot.parsers[0].parser_id
    inspection = registry_tools.inspect.invoke({"raw": raw})
    assert inspection["status"] == "covered"
    assert inspection["parser_id"] == expected
    execution = registry_tools.execute.invoke({"raw": raw, "parser_id": expected})
    assert execution["ok"] is True
    assert registry_tools.execute.invoke({"raw": "10.0.0.1", "component_name": "IP_TOKEN"})["ok"] is True
    assert registry_tools.execute.invoke({"raw": "not-ip", "component_name": "IP_TOKEN"})["ok"] is False
    assert registry_tools.execute.invoke({"raw": "999.1.1.1", "component_name": "IP_TOKEN"})["ok"] is False


@pytest.mark.acceptance
def test_response_uses_parser_id_and_unknown_needs_raw_feedback(postgres_registry):
    from parser_agent.agent.validation import check_response
    publish_cisco()
    snapshot = postgres_registry.load_active()
    raw = snapshot.parsers[0].evidence[0].raw
    response = ParserResponse(decision="reuse", parser_id=snapshot.parsers[0].parser_id, log_description="Observed test log", reason="matched")
    assert check_response(response, raw) is None
    missing = ParserResponse(decision="reuse", parser_id="missing.parser", log_description="Observed test log", reason="missing")
    assert check_response(missing, raw)["error"] == "parser_not_found"
    unknown = ParserResponse(decision="unknown", log_description="Observed test log", reason="not enough Evidence")
    assert check_response(unknown, raw)["error"] == "missing_unknown_feedback"
    saved = postgres_registry.report_feedback("insufficient_evidence", "unknown format", [raw], blocking=True)
    assert check_response(unknown, raw) is None
    postgres_registry.resolve_feedback(saved["id"], "documented")


@pytest.mark.acceptance
@pytest.mark.mp
def test_react_response_is_submitted_and_saved(postgres_registry, tmp_path, monkeypatch):
    from mp_siem_sdk import MpCaseResult, MpValidationReport
    from parser_agent.agent import tools
    from parser_agent.agent.metrics import make_model_metrics
    from parser_agent.agent.observation import run_observation

    raw = "<132>Feb 12 2023 13:00:30 host : %ASA-4-106100: denied"
    observation = {"msgid": "106100", "time": "2023-02-12T13:00:30.000Z"}
    formula = "TEXT = 'raw'\nmsgid = \"106100\"\ntime = $ts\n"
    formula_sha256 = hashlib.sha256(formula.encode("utf-8")).hexdigest()
    expected = MpParserResponse(
        decision="new_formula",
        parser_id="cisco_asa.syslog",
        family="cisco",
        log_description="Observed test log",
        reason="official replay matched",
        formula_sha256=formula_sha256,
    )
    mp_tools = {tool.name: tool for tool in tools.registry_tools("mp")}
    from parser_agent.agent import mp_tools as mp_tools_module

    class FakeSdk:
        def validate(self, formula, evidence, config):
            return MpValidationReport(
                ok=True,
                graph_ok=True,
                replay_ok=True,
                cases=[MpCaseResult(case_id="positive", ok=True, status="normalized", actual_event=observation)],
            )

    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    monkeypatch.setattr(mp_tools_module, "config_from_env", lambda: object())
    monkeypatch.setattr(mp_tools_module, "get_mp_siem_sdk", lambda: FakeSdk())
    monkeypatch.setattr(
        mp_tools_module.mp_runtime,
        "execute_observation",
        lambda raw, candidate: {"ok": True, "formula_sha256": candidate["formula_sha256"]},
    )

    class FakeAgent:
        def stream(self, state, **kwargs):
            prompt = state["messages"][0].content
            case_id = prompt.split("\ncase_id=", 1)[1].splitlines()[0]
            filled = mp_tools["set_case"].invoke({
                "case_id": case_id,
                "parser_id": expected.parser_id,
                "family": expected.family,
                "log_description": expected.log_description,
                "reason": expected.reason,
            })
            assert filled["ok"] is True
            validated = mp_tools["validate_mp_formula"].invoke({
                "formula": formula,
                "evidence": [{
                    "case_id": "positive",
                    "raw": raw,
                    "expect": "normalized",
                    "expected_event": observation,
                }],
            })
            assert validated["ok"] is True and validated["case_attached"] is True
            submitted = mp_tools["submit"].invoke({"case_id": case_id})
            assert submitted["ok"] is True and submitted["case_id"] == case_id
            message = AIMessage(
                content="",
                tool_calls=[{"name": "submit", "args": {"case_id": case_id}, "id": "submit-current"}],
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )
            result = ToolMessage(
                content=json.dumps(submitted),
                tool_call_id="submit-current",
                name="submit",
            )
            yield {"type": "updates", "data": {"model": {"messages": [message]}}}
            yield {"type": "updates", "data": {"tools": {"messages": [result]}}}

    monkeypatch.setenv("PARSER_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    metrics = make_model_metrics()
    actual, case_id = run_observation(
        FakeAgent(), raw, show_response=False, show_tools=False, model_metrics=metrics,
        guidance="Typed MP parsing task",
        mp_task="Build MP formula without Native changes",
        target_mode="mp",
    )
    assert actual == expected
    assert metrics["total_tokens"] == 15
    assert postgres_registry.research_count() == 0
    assert postgres_registry.load_active().version == 0
    stored_case = postgres_registry.get_case(case_id)
    assert stored_case["status"] == "submitted"
    assert stored_case["form"]["mp_validated_formula_sha256"] == formula_sha256
    events = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text().splitlines()]
    started = next(event for event in events if event["event"] == "observation_start")
    assert started["guidance"] == "Typed MP parsing task"
    assert "Typed MP parsing task" in started["prompt"]
    assert "Build MP formula without Native changes" in started["prompt"]
    assert events[-1]["event"] == "case_submitted"
    stored_trace = postgres_registry.get_observation_trace(events[0]["trace_id"])
    assert stored_trace["status"] == "succeeded"
    assert stored_trace["case_id"] == events[0]["case_id"]
    assert '"event": "case_submitted"' in stored_trace["content"]


def test_model_uses_bounded_sdk_retries(monkeypatch):
    import agent_core.llm as core_llm
    import parser_agent.agent.model as agent
    captured = {}

    class FakeModel:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    # сборка переехала в agent_core.llm (seam closed), обвязка — на месте
    monkeypatch.setattr(core_llm, "ChatDeepSeek", FakeModel)
    agent.make_model()
    assert captured["max_retries"] == 5
    assert captured["temperature"] == 0
    assert captured["max_tokens"] == 16384
