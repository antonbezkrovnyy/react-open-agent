"""Контракт каталога кодов ошибок и границы тулов: recovery, mutates, ToolResult."""
from copy import deepcopy
import json
from types import SimpleNamespace

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
import pytest

from normalization_agent.agent import middleware
from normalization_agent.agent.session import NormalizationSession
from normalization_agent.agent.tools import TOOL_ERROR_CODES, build_tools
from normalization_agent.domain import ERROR_CATALOG, explain_error
from normalization_agent.domain.models.registry import FieldDefinition, NormalizationSnapshot
from normalization_agent.domain.models.tool_results import ToolResult
from normalization_agent.engine.validate import validate_normalization
from normalization_agent.services.workbench import normalization_work

# Коды границы LLM, которые обязаны быть в каталоге (пин от дрейфа формулировок).
BOUNDARY_CODES = [
    "parser_not_found",
    "normalization_profile_not_found",
    "unknown_field",
    "unknown_normalization_component",
    "invalid_requirement_transition",
    "unknown_normalization_entity_kind",
    "invalid_search_mode",
    "normalization_validation_failed",
    "stale_normalization_draft",
    "semantic_index_failed",
    "invalid_work",
    "tool_execution_failed",
    "invalid_tool_arguments",
    "case_draft_changed",
    "case_scope_mismatch",
    "decision_mismatch",
    "timestamp_requires_reference_time",
    "parser_scope_forbidden",
    "preview_required",
    "state_hash_mismatch",
]


def test_catalog_keys_match_codes():
    for code, spec in ERROR_CATALOG.items():
        assert spec.code == code


def test_every_boundary_code_is_declared():
    for code in BOUNDARY_CODES:
        assert code in ERROR_CATALOG, code


def test_every_llm_code_has_recovery():
    for code, spec in ERROR_CATALOG.items():
        if spec.llm:
            assert spec.recovery.strip(), code


def test_explain_error_exact_match():
    spec = explain_error("stale_normalization_draft")
    assert spec is not None
    assert spec.code == "stale_normalization_draft"


def test_explain_error_dynamic_prefix():
    spec = explain_error("invalid_context:timezone")
    assert spec is not None
    assert spec.code == "invalid_context"


@pytest.mark.parametrize(("emitted", "expected"), [
    ("invalid_context:timezone", "invalid_context"),
    ("unknown_field:event", "unknown_field"),
    ("missing_required_normalized_field:event", "missing_required_normalized_field"),
    ("forbidden_normalized_field:reserved", "forbidden_normalized_field"),
    ("field_conflict:event", "field_conflict"),
    ("duplicate_mapping_rule:rule", "duplicate_mapping_rule"),
    ("component_hash_mismatch:component:expected=old:actual=new", "component_hash_mismatch"),
    ("invalid_component_hash:component", "invalid_component_hash"),
    ("component_inputs_mismatch:component", "component_inputs_mismatch"),
    ("parser_schema_version_mismatch:expected=old:actual=new", "parser_schema_version_mismatch"),
    ("unknown_normalization_component:missing", "unknown_normalization_component"),
    ("invalid_rule_source:broken_rule", "invalid_rule_source"),
    ("unknown_lookup:missing", "unknown_lookup"),
    ("unknown_transform:missing", "unknown_transform"),
    ("value_not_allowed:event:bad", "value_not_allowed"),
    ("value_not_canonical:event", "value_not_canonical"),
    ("unsupported_transform:missing", "unsupported_transform"),
    ("invalid_normalization_translation:field.event", "invalid_normalization_translation"),
    ("normalization_localization_not_english:field.event", "normalization_localization_not_english"),
    ("normalization_localization_not_russian:field.event", "normalization_localization_not_russian"),
    ("localization_failed:RuntimeError: boom", "localization_failed"),
    ("invalid_discovery_response:1 validation error", "invalid_discovery_response"),
    ("discovery_failed:RuntimeError: boom", "discovery_failed"),
    (
        "rule source kind must be capture|const|lookup|transform|meta, got invalid",
        "rule source kind must be capture|const|lookup|transform|meta, got ",
    ),
    (
        "parser metadata source must be one of: {'family', 'parser_id', 'parser_release'}",
        "parser metadata source must be one of: ",
    ),
    ("component source must reference declared input: $.missing", "component source must reference declared input: "),
    (
        "component computed source must reference declared input: $.missing",
        "component computed source must reference declared input: ",
    ),
    (
        "component condition must reference declared input: $.missing",
        "component condition must reference declared input: ",
    ),
    ("unsupported_field_type:xml", "unsupported_field_type"),
    ("invalid_field_type:expected=integer", "invalid_field_type"),
    ("missing_transform_output:event", "missing_transform_output"),
    ("unknown_parser_metadata:raw", "unknown_parser_metadata"),
    ("lookup_unknown:auth_result_words:unknown", "lookup_unknown"),
    ("accepted_outcome:lookup_unknown:auth_result_words:unknown", "lookup_unknown"),
    ("broken_rule:invalid_rule_source:None", "invalid_rule_source"),
    ("normalization_active_release_missing:3", "normalization_active_release_missing"),
])
def test_explain_error_resolves_real_emitted_dynamic_strings(emitted, expected):
    spec = explain_error(emitted)
    assert spec is not None
    assert spec.code == expected
    assert spec.dynamic is True


def test_explain_error_unknown_is_none():
    assert explain_error("no_such_error_code") is None
    assert explain_error("golden_mismatcher") is None
    assert explain_error("component source must reference declared input") is None


def test_tool_error_codes_are_declared_llm_codes():
    for code in TOOL_ERROR_CODES:
        spec = ERROR_CATALOG[code]
        assert spec.llm is True, code
        assert spec.recovery.strip(), code


def test_normalization_mutation_tools_expose_typed_provider_schemas():
    tools = {item.name: item for item in build_tools(SimpleNamespace(parser_id="x", message="", raw=""))}

    def parameters(name: str) -> dict:
        return convert_to_openai_tool(tools[name])["function"]["parameters"]

    definitions = parameters("upsert_definitions")["properties"]["definitions"]["properties"]
    assert definitions["normalization_fields"]["items"]["properties"]["name"]
    assert definitions["transforms"]["items"]["properties"]["positive_examples"]
    assert definitions["normalization_components"]["items"]["properties"]["rules"]
    assert definitions["normalization_profiles"]["items"]["properties"]["evidence"]
    assert parameters("upsert_mapping")["properties"]["rule"]["properties"]["source"]
    assert parameters("upsert_mapping")["properties"]["evidence"]["anyOf"][0]["items"]["properties"]["expected"]
    assert parameters("preview_normalization")["properties"]["context"]["anyOf"][0]["properties"]["reference_time"]
    assert parameters("upsert_component")["properties"]["component"]["properties"]["inputs"]
    extraction = parameters("request_extraction")["properties"]["requirement"]["properties"]
    assert extraction["expected_contract"]["properties"]["grammar"]
    assert extraction["expected_contract"]["properties"]["source_capture"]
    assert extraction["golden_tests"]["items"]["properties"]["expected"]


def test_mutability_is_tool_metadata_not_a_name_set():
    tools = build_tools(SimpleNamespace(parser_id="x", message="", raw=""))
    mutating = {item.name for item in tools if getattr(item, "mutates", False)}
    assert mutating == {
        "upsert_definitions",
        "upsert_component",
        "upsert_field",
        "upsert_lookup",
        "upsert_transform",
        "upsert_profile",
        "upsert_mapping",
        "request_extraction",
        "report_capability_feedback",
        "set_case",
        "submit",
    }


def test_tool_results_pass_through_tool_result_envelope():
    # результат каждого тула валидируется конвертом; маркер схемы доходит до модели
    assert ToolResult.model_validate({"ok": True, "items": []}).model_dump(mode="json")["schema_version"] == "1.0"


def test_real_tool_schema_error_is_compact_invalid_tool_arguments():
    tools = {item.name: item for item in build_tools(SimpleNamespace(parser_id="x", message="", raw=""))}
    message = tools["web_search"].invoke({"query": "vendor documentation", "limit": ["x" * 600]})
    assert isinstance(message, ToolMessage)
    assert message.status == "error"
    payload = json.loads(message.content)
    assert payload["ok"] is False
    assert payload["error"] == "invalid_tool_arguments"
    parameter = payload["invalid_parameters"][0]
    assert parameter["parameter"] == "limit"
    assert "integer" in parameter["problem"]
    assert len(parameter["received"]) == 500
    assert "validation_errors" not in payload
    assert "with kwargs" not in message.content


def test_unexpected_tool_kwarg_is_recoverable_invalid_tool_arguments():
    tools = {item.name: item for item in build_tools(SimpleNamespace(parser_id="x", message="", raw=""))}
    message = tools["set_case"].invoke({"case_id": "unused", "name": "standalone-capture"})
    assert isinstance(message, ToolMessage)
    assert message.status == "error"
    payload = json.loads(message.content)
    assert payload["ok"] is False
    assert payload["error"] == "invalid_tool_arguments"
    assert "unexpected keyword argument 'name'" in payload["invalid_parameters"][0]["problem"]
    assert "unused_capture_reasons" in payload["allowed_arguments"]
    assert "name" not in payload["allowed_arguments"]
    assert "not a tool capability gap" in payload["message"]


def test_successful_tool_transport_can_carry_domain_failure():
    request = SimpleNamespace(tool_call={"id": "call-domain", "name": "validate_draft", "args": {}})
    transported = ToolMessage(
        content=json.dumps({"ok": False, "error": "registry_validation_failed", "issues": []}),
        tool_call_id="call-domain",
        name="validate_draft",
        status="success",
    )
    result = middleware.handle_normalization_tool_errors.wrap_tool_call(request, lambda _request: transported)
    assert result is transported
    assert result.status == "success"
    assert json.loads(result.content)["ok"] is False


def test_middleware_exception_has_type_and_retains_capability_feedback(monkeypatch):
    request = SimpleNamespace(tool_call={
        "id": "call-exception",
        "name": "preview_normalization",
        "args": {"raw": "Accepted 22 host1"},
    })
    feedback = {}

    def record_feedback(*args, **kwargs):
        feedback.update({"args": args, "kwargs": kwargs})
        return {"ok": True}

    def fail(_request):
        raise RuntimeError("boom")

    monkeypatch.setattr(middleware, "capability_problem", record_feedback)
    message = middleware.handle_normalization_tool_errors.wrap_tool_call(request, fail)
    payload = json.loads(message.content)
    assert message.status == "error"
    assert payload["ok"] is False
    assert payload["error"] == "tool_execution_failed"
    assert payload["exception_type"] == "RuntimeError"
    assert feedback["args"][0] == "tool_execution_failed"
    assert feedback["kwargs"]["tool_name"] == "preview_normalization"
    assert "boom" in feedback["kwargs"]["error"]


def test_validate_draft_summary_preserves_full_session_validation(monkeypatch):
    from normalization_agent.agent import session as session_module
    from tests.test_normalization import RAW, runtime_snapshot

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    session = NormalizationSession(
        "Validate compactly",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot,
        normalization_snapshot,
    )
    issues = [{
        "kind": "normalization",
        "name": f"C{index}",
        "error": "normalized_value_mismatch",
        "failing_path": [f"N{number}" for number in range(30)],
        "trace": [{"path": ["ROOT"], "offset": 2, "name": "EXPECTED", "failed_input": "x" * 1000}],
    } for index in range(11)]
    report = {"ok": False, "state_hash": "hash", "issues": issues, "evidence": 1}
    monkeypatch.setattr(session_module, "validate_work", lambda *_args, **_kwargs: deepcopy(report))
    monkeypatch.setattr(session, "failed", lambda *_args: False)
    validate = next(item for item in build_tools(session) if item.name == "validate_draft")

    summary = validate.invoke({})
    assert summary["issues_total"] == 11
    assert summary["issues_truncated"] == 1
    assert len(summary["issues"]) == 10
    assert "trace" not in summary["issues"][0]
    assert summary["issues"][0]["failure"]["name"] == "EXPECTED"
    assert len(summary["issues"][0]["failure"]["failed_input"]) == 501
    assert summary["issues"][0]["trace_entries"] == 1
    assert summary["issues"][0]["trace_truncated"] is True
    assert summary["issues"][0]["failing_path"] == [f"N{number}" for number in range(18, 30)]
    assert summary["issues"][0]["failing_path_truncated"] == 18
    assert session.last_full_validation is not None
    assert len(session.last_full_validation["issues"]) == 11
    assert session.last_full_validation["issues"][0]["trace"]

    full = validate.invoke({"detail": "full"})
    assert len(full["issues"]) == 11
    assert full["issues"][0]["trace"]
    assert "issues_total" not in full
    assert full["issues"] == session.last_full_validation["issues"]


def test_brick_content_id_is_semantic_stable():
    field = FieldDefinition(name="event", description="Observed event", type="string").identified()
    assert field.id
    # описание — документация: id не меняется; тип — смысл: меняется
    assert field.identified().id == field.id
    assert field.model_copy(update={"description": "Other words"}).identified().id == field.id
    assert field.model_copy(update={"type": "integer"}).identified().id != field.id


def test_validate_flags_stale_brick_id():
    from tests.test_normalization import runtime_snapshot

    forged = FieldDefinition(name="event", description="Observed event", type="string").identified()
    forged = forged.model_copy(update={"id": "0" * 64})
    parser_snapshot, _ = runtime_snapshot()
    issues = validate_normalization(parser_snapshot, NormalizationSnapshot(normalization_fields=[forged]))
    assert [issue["error"] for issue in issues] == ["brick_id_mismatch"]


def test_session_tool_and_localization_error_emitters():
    from agent_core.metrics import make_model_metrics
    from normalization_agent.agent.localization import _request
    from tests.test_normalization import RAW, runtime_snapshot

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    session = NormalizationSession(
        "Exercise public guards",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot,
        normalization_snapshot,
    )
    assert session.upsert_definitions({"unexpected_collection": []})["error"] == "unknown_definition_collections"
    assert session.save(False)["error"] == "explicit_confirmation_required"
    assert session.publish("draft-1", False)["error"] == "explicit_confirmation_required"
    assert session.publish("draft-1", True)["error"] == "draft_not_created_by_this_normalization_session"

    tools = {tool.name: tool for tool in build_tools(session)}
    unknown = tools["explain"].invoke({"error_code": "not.a.real.error"})
    assert unknown["error"] == "unknown_error_code"
    assert unknown["recovery"]

    class WrongIdentifiers:
        def invoke(self, messages):
            return AIMessage(content=json.dumps({"translations": {"field:other": "Перевод"}}))

    with pytest.raises(ValueError) as mismatch:
        _request(WrongIdentifiers(), {"field:event": "Event"}, "ru", make_model_metrics())
    assert str(mismatch.value) == "normalization_localization_identifier_mismatch"
