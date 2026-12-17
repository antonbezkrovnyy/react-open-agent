from taxonomy_agent.domain import ERROR_CATALOG


# Bare public literals complement the real-emitter assertions in the other test modules.
CATALOGUED_EMITTER_CODES = {
    "taxonomy_content_hash_mismatch",
    "taxonomy_mismatch",
    "parser_id_mismatch",
    "normalization_release_mismatch",
    "missing_parser_description",
    "missing_normalized_metadata",
    "missing_normalized_lineage",
    "normalization_failed",
    "unknown_taxonomy_field",
    "automatic_field_forbidden",
    "unsupported_condition_format",
    "invalid_mapping_timezone",
    "naive_datetime_requires_timezone",
    "invalid_datetime",
    "unmapped_value",
    "unmapped_normalized",
    "mapping_evidence_mismatch",
    "mapping_order_violation",
    "missing_required_field",
    "invalid_number",
    "invalid_ip",
    "invalid_datetime_utc",
    "invalid_enum",
    "invalid_field_type",
    "unsupported_taxonomy_type",
    "invalid_source_name",
    "invalid_id_format",
    "invalid_event_src_hostname",
    "invalid_category_hierarchy",
    "invalid_taxonomy_kind",
    "invalid_search_mode",
    "invalid_search_limit",
    "taxonomy_mapping_not_found",
    "stale_normalization_release",
    "taxonomy_draft_not_found",
    "taxonomy_draft_version_must_be_zero",
    "stale_taxonomy_draft",
    "taxonomy_validation_failed",
    "semantic_index_failed",
    "taxonomy_active_release_metadata_missing",
    "taxonomy_active_release_missing",
}


def test_catalog_matches_real_emitter_regressions_and_has_recovery():
    assert set(ERROR_CATALOG) == CATALOGUED_EMITTER_CODES
    assert all(spec.recovery.strip() for spec in ERROR_CATALOG.values())
