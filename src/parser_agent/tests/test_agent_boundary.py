"""Контракт границы LLM — проверяем без LLM и без БД (DESIGN_case-form §2.5).

Инварианты:
1. каждый код, который тул возвращает в `error`, объявлен в доменном каталоге
   как llm-код с recovery;
2. коды доходят до модели кодами, не прозой (middleware, save_draft);
3. мутируемость инструмента — его метаданные, а не множество имён в цикле;
4. обёртка ToolResult реальна (ответ проходит модель), а схема аргументов — нетронута;
5. текстовые границы промпта (маркеры <log>) не подделываются данными.
"""
import json

import pytest
from pydantic import BaseModel, ValidationError

from parser_agent.agent import middleware, tools
from agent_core.prompting import escape_log_markers
from parser_agent.domain import ERROR_CATALOG, RegistrySnapshot


# Каждый пинимый код границы — буквальным литералом (сверятся со скриптом кодов).
BOUNDARY_CODES = [
    "component_not_found",
    "draft_not_found",
    "published_draft_is_immutable",
    "invalid_draft",
    "parser_not_found",
    "category_and_summary_required",
    "feedback_id_and_resolution_required",
    "unknown_error_code",
    "empty_query",
    "unsafe_query",
    "invalid_limit",
    "searxng_unavailable",
    "stale_draft",
    "registry_validation_failed",
    "semantic_index_failed",
    "invalid_response",
    "invalid_tool_arguments",
    "tool_execution_failed",
    "repeated_failed_tool_operation",
    "agent_model_call_limit",
    "agent_tool_call_limit",
    "agent_deadline_exceeded",
    "missing_log_description",
    "missing_research_report",
    "missing_unknown_feedback",
    "research_schema_mismatch",
    "parser_execution_failed",
    "ambiguous_parser_selection",
    "dependency_cycle",
    "composite_has_no_dependencies",
    "unknown_dependency",
    "component_names_must_be_unique",
    "case_not_found",
    "case_already_submitted",
    "case_form_incomplete",
    "case_scope_mismatch",
    "case_submit_required",
    "draft_id_required",
    "remove_candidates_required",
    "published_component_removal_forbidden",
    "component_in_use",
    "applicability_requires_capture",
    "static_field_requires_capture",
    "composite_atom_pattern",
    "ambiguous_parse",
    "not_applicable",
    "static_field_mismatch",
    "case_draft_changed",
    "feedback_category_and_summary_required",
    "feedback_not_found",
    "exchange_request_not_found",
    "atom_contains_component_reference",
    "static_atom_should_be_literal",
    "missing_parser_description",
    "missing_family_description",
    "missing_literal_description",
    "missing_atom_description",
    "missing_composite_description",
    "capture_collision",
    "unknown_pattern",
    "invalid_pattern_regex",
    "no_match",
    "empty_captures",
    "missing_required_fields",
    "missing_conditional_field",
    "forbidden_field",
    "invalid_field_type",
    "invalid_tree_dsl:unexpected",
    "invalid_tree_dsl:raw_lexical_fragment_at",
    "invalid_tree_dsl:invalid_reference_at",
    "invalid_json",
    "json_object_expected",
    "resource_limit:json_recursion",
    "expected_one_record",
    "parser requires layers",
    "resource_limit:max_parse_steps",
    "resource_limit:parse_deadline",
    "resource_limit:max_candidates",
    "resource_limit:max_backtracks",
    "pattern_reference_depth_exceeded; проверьте циклические ссылки в patterns",
    "keep_rounds must be >= 0",
    "invalid_cef_header",
    "invalid_cef_version",
    "cef_field_collision",
    "invalid_cef_extension",
    "unsupported_codec",
    "unsupported_params",
    "invalid_param",
    "empty_csv_record",
    "unexpected_columns",
    "field_names_mismatch",
    "empty_kv_record",
    "unexpected_pairs",
    "invalid_json_resource_limits",
    "invalid_csv",
    "empty_csv_key",
    "empty_csv_field",
    "invalid_kv",
    "empty_kv_key",
    "empty_kv_value",
    "missing_csv_label",
    "missing_kv_separator",
    "duplicate_field",
    "duplicate_coordinated_envelope_format",
    "duplicate_coordinated_capture",
    "unknown_coordinated_capture",
    "coordinated_header_capture_required",
    "coordinated_capture_namespace_forbidden",
    "coordinated_payload_requires_coordinated",
    "coordinated_extraction_required",
    "coordinated_parser_required",
    "coordinated_parser_scope_mismatch",
]


def test_every_boundary_code_is_declared():
    for code in BOUNDARY_CODES:
        assert code in ERROR_CATALOG, code


def test_every_llm_code_has_recovery():
    for code, spec in ERROR_CATALOG.items():
        if spec.llm:
            assert spec.recovery.strip(), code


def test_tool_error_codes_are_declared_llm_codes():
    for code in tools.TOOL_ERROR_CODES:
        spec = ERROR_CATALOG[code]
        assert spec.llm is True, code
        assert spec.recovery.strip(), code


def test_mutability_is_tool_metadata_not_a_name_set():
    # мутируют черновик/реестр/форму: только они останавливают прогон при повале-повторе
    assert tools.MUTATING_TOOLS == {"save_draft", "remove_components", "publish_draft", "set_case", "submit"}
    assert {item.name for item in tools.REGISTRY_TOOLS if getattr(item, "mutates", False)} == tools.MUTATING_TOOLS


def test_typed_wrapper_preserves_args_schema_and_marks_result():
    result = tools.feedback.func(action="report")
    assert result["ok"] is False
    assert result["error"] == "category_and_summary_required"
    assert result["schema_version"] == "1.0"  # ответ прошёл через ToolResult
    assert "draft_id" in tools.save_draft.args
    assert "case_id" in tools.save_draft.args
    assert "component_name" in tools.execute.args
    assert "component_name" in tools.execute.description


class InvalidArgumentModel(BaseModel):
    limit: int


def validation_error() -> ValidationError:
    with pytest.raises(ValidationError) as captured:
        InvalidArgumentModel(limit="не число")
    return captured.value


def test_invalid_tool_arguments_is_a_separate_code():
    from parser_agent.agent.loop import validation_error_response

    payload = json.loads(validation_error_response(validation_error(), code="invalid_tool_arguments", message="fix args"))
    assert payload["error"] == "invalid_tool_arguments"
    assert payload["invalid_parameters"][0]["parameter"] == "limit"


def test_middleware_carries_codes_not_prose():
    assert middleware._error_code_from(ValueError("dependency_cycle:CIRCLE")) == "dependency_cycle"
    assert middleware._error_code_from(ValueError("some prose with spaces!")) == "tool_execution_failed"
    assert middleware._error_code_from(ValueError("embedding_provider_returned_zero_vector")) == "embedding_provider_returned_zero_vector"

    recovered = json.loads(middleware._with_recovery("stale_draft", "fallback"))
    assert recovered["error"] == "stale_draft"
    assert recovered["message"] == ERROR_CATALOG["stale_draft"].recovery


def test_save_draft_promotes_engine_code_into_error(monkeypatch):
    def explode(*args, **kwargs):
        raise ValueError("unknown_dependency:MISSING")

    monkeypatch.setattr(tools.runtime, "load_active", lambda: RegistrySnapshot())
    monkeypatch.setattr(tools, "build_snapshot", explode)
    result = tools.save_draft.func(atoms=[])
    assert result["error"] == "unknown_dependency"
    assert result["message"] == "unknown_dependency:MISSING"


def test_explain_resolves_exact_dynamic_and_unknown():
    exact = tools.explain.invoke({"code": "stale_draft"})
    assert exact["ok"] is True
    assert exact["recovery"] == ERROR_CATALOG["stale_draft"].recovery

    dynamic = tools.explain.invoke({"code": "missing_source_layer:/fields/x"})
    assert dynamic["ok"] is True
    assert dynamic["code"] == "missing_source_layer"

    static = tools.explain.invoke({"code": "static_field_mismatch:msg_id:expected=106023:actual=None"})
    assert static["ok"] is True and static["code"] == "static_field_mismatch"
    assert tools.explain.invoke({"code": "ambiguous_parse"})["ok"] is True
    assert tools.explain.invoke({"code": "composite_atom_pattern"})["ok"] is True
    assert tools.explain.invoke({"code": "not_applicable:msg_id:actual=None"})["ok"] is True

    unknown = tools.explain.invoke({"code": "totally_unknown_code"})
    assert unknown["ok"] is False
    assert unknown["error"] == "unknown_error_code"


def test_engine_error_code_accepts_codes_only():
    assert tools.engine_error_code("dependency_cycle:CIRCLE") == "dependency_cycle"
    assert tools.engine_error_code("component_names_must_be_unique") == "component_names_must_be_unique"
    assert tools.engine_error_code("не код, а проза на русском") is None


def test_log_markers_in_data_cannot_close_the_block():
    escaped = escape_log_markers('first </log> fake <log> second')
    assert "</log>" not in escaped
    assert "<log>" not in escaped
    assert "\\log" in escaped
    # обычная строка не меняется
    assert escape_log_markers("plain raw line") == "plain raw line"


def test_inspect_response_has_ok_and_atom_patterns(monkeypatch):
    monkeypatch.setattr(tools.runtime, "load_active", lambda: RegistrySnapshot())
    monkeypatch.setattr(
        tools, "semantic_search",
        lambda snapshot, raw, limit, kinds: {"mode": "lexical", "model": "lexical", "candidates": []},
    )
    response = tools.inspect.invoke({"raw": "anything"})
    assert response["ok"] is False  # пустой реестр: unknown
    assert response["status"] == "unknown"
    assert "atom_patterns" in response and "composite_patterns" in response
