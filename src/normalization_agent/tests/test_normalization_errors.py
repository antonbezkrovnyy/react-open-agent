"""Контракт каталога кодов ошибок: полнота, recovery и разбор динамических кодов."""
from normalization_agent.domain import ERROR_CATALOG, explain_error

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
