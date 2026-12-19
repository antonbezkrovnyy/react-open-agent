"""Public machine-error catalog for deterministic RuleSpec and RuleBundle contracts."""

from pydantic import Field

from parser_agent.domain.models.primitives import RegistryModel


class ErrorSpec(RegistryModel):
    """Meaning and recovery metadata for one stable public error code."""

    code: str = Field(min_length=1, description="Stable serialized machine error code")
    meaning: str = Field(min_length=1, description="Plain-language contract failure")
    recovery: str = Field(default="", description="Minimum corrective action when the error is actionable")
    llm: bool = Field(default=False, description="Whether this code is exposed to an LLM boundary")
    dynamic: bool = Field(default=False, description="Whether a stable prefix may carry a diagnostic suffix")


def _spec(code: str, meaning: str, recovery: str = "", *, dynamic: bool = False) -> ErrorSpec:
    return ErrorSpec(code=code, meaning=meaning, recovery=recovery, dynamic=dynamic)


ERROR_CATALOG: dict[str, ErrorSpec] = {spec.code: spec for spec in [
    _spec("duplicate_envelope_format", "Probe alternatives contain the same source format twice"),
    _spec("duplicate_capture_path", "A flattened capture path is declared more than once"),
    _spec("unknown_capture_reference", "An operation, applicability rule or evidence case uses an undeclared capture", dynamic=True),
    _spec("duplicate_value_output", "Two semantic operations produce the same logical value", dynamic=True),
    _spec("unknown_value_reference", "An operation or evidence case uses an undeclared logical value", dynamic=True),
    _spec("value_dependency_cycle", "Semantic value references contain a dependency cycle"),
    _spec("operation_input_type_mismatch", "A semantic operation receives an unsupported input type", dynamic=True),
    _spec("evidence_event_fact_mismatch", "Positive evidence contradicts a constant event fact", dynamic=True),
    _spec("event_value_type_mismatch", "An event fact references a logical value of the wrong type", dynamic=True),
    _spec("duplicate_evidence_case_id", "Two evidence cases have the same stable identifier"),
    _spec("evidence_content_hash_mismatch", "Serialized evidence hash does not match its content"),
    _spec("spec_content_hash_mismatch", "Serialized RuleSpec hash does not match its semantic content"),
    _spec("spec_evidence_hash_mismatch", "Serialized RuleSpec evidence hash does not match the linked corpus"),
    _spec("bundle_target_set_invalid", "RuleBundle must contain exactly one native and one mp_siem_28.0 variant"),
    _spec("bundle_rule_id_mismatch", "RuleBundle and Semantic RuleSpec rule identifiers differ", dynamic=True),
    _spec("coordinated_rule_id_mismatch", "Coordinated agent payloads belong to different rule identifiers", dynamic=True),
    _spec("coordinated_payload_invalid", "A coordinated agent payload does not have its closed JSON shape", dynamic=True),
    _spec("coordinated_evidence_required", "Candidate assembly requires an explicit EvidenceCorpus"),
    _spec("coordinated_evidence_empty", "Candidate assembly requires at least one evidence case"),
    _spec("target_provenance_stale", "A result cannot be recorded for a variant from another spec/evidence hash", dynamic=True),
    _spec("target_not_found", "The requested target variant is absent", dynamic=True),
    _spec("native_unsupported_operation", "A semantic operation cannot be lowered without changing its meaning", dynamic=True),
    _spec("native_unsupported_capture", "A flattened capture has no lossless Native capture mapping", dynamic=True),
    _spec("native_capture_collision", "Two flattened captures lower to the same Native capture name", dynamic=True),
    _spec("native_taxonomy_mismatch", "Native lowering requires the coordinated MP SIEM 28.0 taxonomy", dynamic=True),
    _spec("native_candidate_validation_failed", "A lowered registry candidate failed an existing engine gate", dynamic=True),
    _spec("native_spec_identity_mismatch", "Replay input does not match the candidate semantic and evidence identities", dynamic=True),
    _spec("native_replay_mismatch", "Native replay output differs from exact semantic or target evidence", dynamic=True),
    _spec("mp_unsupported_rule", "The coordinated rule is not the implemented RuBackup 603 MP shape", dynamic=True),
    _spec("mp_unsupported_extraction", "The extraction graph has no lossless RuBackup MP TEXT lowering", dynamic=True),
    _spec("mp_unsupported_operation", "The semantic operation graph has no exact closed MP expression lowering", dynamic=True),
    _spec("mp_unsupported_event", "The neutral event facts have no exact RuBackup MP assignment lowering", dynamic=True),
    _spec("mp_taxonomy_mismatch", "MP validation requires the full coordinated MP SIEM 28.0 taxonomy", dynamic=True),
    _spec("mp_ast_round_trip_failed", "Rendered MP formula does not parse back to the generated typed AST", dynamic=True),
    _spec("mp_artifact_state_invalid", "MP rule, formula, taxonomy hash and validation state are inconsistent", dynamic=True),
    _spec("mp_artifact_not_ready", "The requested MP formula is absent or stale for the current semantic identities", dynamic=True),
    _spec("mp_evidence_conflict", "One evidence case is expected both to normalize and to be rejected by MP", dynamic=True),
    _spec(
        "mp_acceptance_unsupported_output",
        "The real normalizer output shape is outside the conservative documented acceptance contract",
        "Supply one JSON event object per one-case process or extend the parser only from an official output contract",
        dynamic=True,
    ),
    _spec(
        "mp_acceptance_invalid_output",
        "The real normalizer output or statistics are malformed or internally inconsistent",
        "Inspect the captured process output and fix the SDK invocation or output before deriving acceptance",
        dynamic=True,
    ),
]}
