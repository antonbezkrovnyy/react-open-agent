"""Public taxonomy and mapping error catalog with actionable recovery."""

from parser_agent.domain.models.errors import ErrorSpec


def _spec(code: str, meaning: str, recovery: str, *, dynamic: bool = False) -> ErrorSpec:
    return ErrorSpec(code=code, meaning=meaning, recovery=recovery, llm=True, dynamic=dynamic)


ERROR_CATALOG: dict[str, ErrorSpec] = {spec.code: spec for spec in [
    _spec("taxonomy_content_hash_mismatch", "Taxonomy content hash does not match its canonical content",
          "Recompute the snapshot with identified(); do not edit content_hash manually"),
    _spec("taxonomy_mismatch", "Mapping definition and supplied taxonomy have different identifiers",
          "Load the taxonomy named by MappingDefinition.taxonomy", dynamic=True),
    _spec("parser_id_mismatch", "Normalized input belongs to another parser",
          "Use the MappingDefinition pinned to the input parser_id", dynamic=True),
    _spec("normalization_release_mismatch", "Observation and mapping pin different normalization releases",
          "Rebuild the observation or mapping against one normalization release", dynamic=True),
    _spec("missing_parser_description", "Observation builder received no ParserDefinition.description",
          "Pass the nonempty description from the active ParserDefinition"),
    _spec("missing_normalized_metadata", "A normalized value has no FieldDefinition metadata",
          "Supply the active FieldDefinition with its canonical type and description", dynamic=True),
    _spec("missing_normalized_lineage", "A normalized value has no upstream Provenance",
          "Supply the NormalizationResult lineage item for the field", dynamic=True),
    _spec("normalization_failed", "Normalization rejected the input before taxonomy mapping",
          "Inspect the normalization result; do not map an unproven record"),
    _spec("unknown_taxonomy_field", "Target or event key is absent from the complete taxonomy",
          "Search all taxonomy fields and choose an existing flat target", dynamic=True),
    _spec("automatic_field_forbidden", "Mapping attempted to fill an automatic MP SIEM field",
          "Remove the target; MP SIEM owns automatic fields", dynamic=True),
    _spec("unsupported_condition_format", "Condition format has no registered implementation",
          "Use ip or hostname, or implement and register a new predicate with tests", dynamic=True),
    _spec("invalid_mapping_timezone", "Naive DateTime mapping has an invalid IANA timezone",
          "Set MappingRule.timezone to a valid IANA name such as UTC", dynamic=True),
    _spec("naive_datetime_requires_timezone", "Naive DateTime cannot be converted without an explicit zone",
          "Set MappingRule.timezone or provide an offset-aware normalized timestamp", dynamic=True),
    _spec("invalid_datetime", "Mapping source is not a valid ISO-8601 DateTime string",
          "Fix the normalized timestamp or its mapping rule", dynamic=True),
    _spec("unmapped_value", "Source scalar is absent from a closed value_map",
          "Add the observed value to value_map or correct the normalized source", dynamic=True),
    _spec("unmapped_normalized", "Normalized field has neither a mapping nor an unused reason",
          "Map the field or document its semantic loss in unused_normalized_reasons", dynamic=True),
    _spec("mapping_evidence_mismatch", "Evidence event differs exactly or mapping returned errors",
          "Compare actual and expected events with strict types and fix the definition or evidence", dynamic=True),
    _spec("mapping_order_violation", "Rules do not follow the MP SIEM guideline stage order",
          "Reorder mappings: required, category, subject, object, network, event source, interaction, info", dynamic=True),
    _spec("missing_required_field", "A taxonomy-required event value is absent, null or an empty string",
          "Add a mapping that produces a concrete value for the required field", dynamic=True),
    _spec("invalid_number", "Number field is not a signed 64-bit integer; booleans are not numbers",
          "Provide an integer in the signed 64-bit range", dynamic=True),
    _spec("invalid_ip", "IPAddress field is not a valid IPv4 or IPv6 string",
          "Provide a canonical IP address without a port or interface suffix", dynamic=True),
    _spec("invalid_datetime_utc", "Event DateTime is not an offset-aware ISO-8601 value at UTC",
          "Convert the timestamp to UTC and serialize it with Z or +00:00", dynamic=True),
    _spec("invalid_enum", "Enum field value is absent from the taxonomy values",
          "Choose an exact case-sensitive Enum value returned by get_taxonomy_values", dynamic=True),
    _spec("invalid_field_type", "Event value does not match its declared MP SIEM type",
          "Correct the value shape; expected type is included after the field name", dynamic=True),
    _spec("unsupported_taxonomy_type", "Taxonomy declares a field type unknown to this validator",
          "Implement the type validator before using the field", dynamic=True),
    _spec("invalid_source_name", "event_src.vendor/title is not lowercase or contains whitespace",
          "Use a nonempty lowercase identifier without whitespace", dynamic=True),
    _spec("invalid_id_format", "Event id does not follow the normalization identifier shape",
          "Use namespace_vendor_title_transport_event-type with at least five nonempty components", dynamic=True),
    _spec("invalid_event_src_hostname", "event_src.hostname is an IP or malformed hostname",
          "Use event_src.ip for IP values and exclude whitespace and slash-composite host shapes", dynamic=True),
    _spec("invalid_category_hierarchy", "Supplied category levels do not occur together in one taxonomy row",
          "Choose a matching generic/high/low row from get_taxonomy_categories", dynamic=True),
    _spec("invalid_taxonomy_kind", "Search kind is outside the supported registry entity kinds",
          "Use an empty kind or one of field, value, category", dynamic=True),
    _spec("invalid_search_mode", "Search mode is not exact, semantic or hybrid",
          "Choose mode=exact, semantic or hybrid"),
    _spec("invalid_search_limit", "Search limit is outside the supported range",
          "Choose a limit from 1 through 1000", dynamic=True),
    _spec("taxonomy_mapping_not_found", "The active taxonomy release has no mapping for the parser and normalization release",
          "Publish a MappingDefinition for this parser_id and the active normalization release", dynamic=True),
    _spec("stale_normalization_release", "A draft or active mapping pins a different normalization release",
          "Rebuild the observation and mapping evidence against the active normalization release", dynamic=True),
    _spec("taxonomy_draft_not_found", "The requested taxonomy draft does not exist",
          "Save the version-zero candidate snapshot and use the returned draft_id"),
    _spec("taxonomy_draft_version_must_be_zero", "Only a version-zero snapshot can be saved as a draft",
          "Start from the active snapshot content with version=0; publication assigns the monotonic version"),
    _spec("stale_taxonomy_draft", "The draft base is not the active taxonomy release",
          "Rebase the candidate onto the active taxonomy release and save a new draft"),
    _spec("taxonomy_validation_failed", "At least one mapping target, order, coverage or exact evidence check failed",
          "Fix every reported validation issue before publishing; no partial release is created"),
    _spec("semantic_index_failed", "The configured embedding provider could not complete the atomic taxonomy reindex",
          "Restore the provider and publish again; the release and draft publication state were rolled back"),
    _spec("taxonomy_active_release_metadata_missing", "The active-release metadata row is absent",
          "Repair the schema invariant with migration 0001 before using the registry"),
    _spec("taxonomy_active_release_missing", "Active metadata points to a release row that does not exist",
          "Restore the referenced release or repair active_release metadata", dynamic=True),
]}


def explain_error(code: str) -> ErrorSpec | None:
    """Resolve an exact error or the longest registered dynamic prefix."""
    exact = ERROR_CATALOG.get(code)
    if exact is not None:
        return exact
    best: ErrorSpec | None = None
    for spec in ERROR_CATALOG.values():
        if spec.dynamic and (code == spec.code or code.startswith(f"{spec.code}:")):
            if best is None or len(spec.code) > len(best.code):
                best = spec
    return best
