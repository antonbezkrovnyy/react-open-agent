"""Контракт каталога кодов ошибок и границы тулов: recovery, mutates, ToolResult."""
from types import SimpleNamespace

from normalization_agent.agent.tools import TOOL_ERROR_CODES, build_tools
from normalization_agent.domain import ERROR_CATALOG, explain_error
from normalization_agent.domain.models.registry import FieldDefinition, NormalizationSnapshot
from normalization_agent.domain.models.tool_results import ToolResult
from normalization_agent.engine.validate import validate_normalization

# Коды границы LLM, которые обязаны быть в каталоге (пин от дрейфа формулировок).
BOUNDARY_CODES = [
    "parser_not_found",
    "normalization_profile_not_found",
    "unknown_field",
    "unknown_normalization_component",
    "invalid_requirement_transition",
    "requirement_pre_gate_failed",
    "unknown_normalization_entity_kind",
    "invalid_search_mode",
    "normalization_validation_failed",
    "stale_normalization_draft",
    "semantic_index_failed",
    "invalid_work",
    "tool_execution_failed",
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
    spec = explain_error("golden_mismatch:src_ip")
    assert spec is not None
    assert spec.code == "golden_mismatch"
    assert spec.dynamic is True
    spec = explain_error("invalid_context:timezone")
    assert spec is not None
    assert spec.code == "invalid_context"


def test_explain_error_unknown_is_none():
    assert explain_error("no_such_error_code") is None
    assert explain_error("golden_mismatcher") is None


def test_tool_error_codes_are_declared_llm_codes():
    for code in TOOL_ERROR_CODES:
        spec = ERROR_CATALOG[code]
        assert spec.llm is True, code
        assert spec.recovery.strip(), code


def test_mutability_is_tool_metadata_not_a_name_set():
    tools = build_tools(SimpleNamespace(parser_id="x", message="", raw=""))
    mutating = {item.name for item in tools if getattr(item, "mutates", False)}
    assert mutating == {
        "upsert_definitions",
        "upsert_component",
        "upsert_field",
        "upsert_value_set",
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
