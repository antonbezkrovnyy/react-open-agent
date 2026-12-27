"""Typed SDK configuration, artifacts, evidence and validation reports."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SdkModel(BaseModel):
    """Closed SDK boundary model."""

    model_config = ConfigDict(extra="forbid")


class MpResourceLimits(SdkModel):
    """Caller-controlled resource budgets shared by local and remote official execution."""

    timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False, description="Timeout per official process")
    overall_timeout_seconds: float = Field(
        default=120, gt=0, allow_inf_nan=False, description="Shared finite deadline for the complete operation"
    )
    process_retries: int = Field(
        default=2, ge=0, le=5, description="Additional attempts for transient process/transport failures"
    )
    retry_backoff_seconds: float = Field(
        default=0.2, ge=0, le=10, allow_inf_nan=False, description="Initial exponential backoff between retries"
    )
    max_cases: int = Field(default=100, ge=1, le=10_000, description="Maximum evidence cases per request")
    max_formula_bytes: int = Field(default=1_000_000, ge=1, description="Maximum UTF-8 formula bytes")
    max_raw_bytes: int = Field(default=1_000_000, ge=1, description="Maximum UTF-8 bytes in one RAW line")
    max_graph_bytes: int = Field(default=64_000_000, ge=1, description="Maximum graph bytes retained or transported")
    max_support_file_bytes: int = Field(
        default=16_000_000, ge=1, description="Maximum bytes in a server-owned supporting file"
    )
    max_output_bytes: int = Field(default=16_000_000, ge=1, description="Maximum normalized output bytes per case")
    trace_rejected_only: bool = Field(
        default=True, description="Run detailed trace only for rejected or error outcomes"
    )


class MpSiemSdkConfig(MpResourceLimits):
    """Official executable and supporting-file locations plus resource limits."""

    normalizer_cli: Path = Field(description="Path to official normalizer-cli executable")
    rcc: Path = Field(description="Path to official rcc executable")
    taxonomy: Path = Field(description="Official taxonomy.json used by rcc")
    knowledge_base: Path = Field(description="KB directory or archive associated with the graph")
    schema_file: Path | None = Field(default=None, description="Optional tabular-list schema.json")
    appendix: Path | None = Field(default=None, description="Optional appendix.xp for automatic host fields")
    lib_path: Path | None = Field(default=None, description="Optional macro directory")
    dotnet_root: Path | None = Field(default=None, description="Optional local .NET runtime root for rcc")


class MpEvidenceCase(SdkModel):
    """One RAW input and its expected runtime outcome."""

    case_id: str = Field(min_length=1, description="Stable evidence case identifier")
    raw: str = Field(min_length=1, description="One physical RAW line without embedded newline")
    expect: Literal["normalized", "rejected"] = Field(default="normalized", description="Expected MP runtime outcome")
    expected_event: dict[str, object] | None = Field(
        default=None,
        description="Optional exact non-automatic event fields expected for normalized output",
    )


class MpEventDiff(SdkModel):
    """One exact JSON difference; paths are RFC 6901 JSON pointers."""

    path: str = Field(description="JSON pointer to the differing field or array item")
    change: Literal["missing", "unexpected", "type_mismatch", "value_mismatch"]
    expected: object = Field(default=None, description="Expected value, when the field is not unexpected")
    actual: object = Field(default=None, description="Actual value, when the field is not missing")


class MpCaseResult(SdkModel):
    """Actual result of one normalizer-cli process compared with its expectation."""

    case_id: str = Field(description="Evidence case identifier")
    raw_sha256: str = Field(default="", description="SHA-256 of the exact replayed RAW, before the trailing process newline")
    ok: bool = Field(description="Whether actual MP outcome matches the expectation")
    status: Literal["normalized", "rejected", "error"] = Field(description="Observed MP process outcome")
    expected_event: dict[str, object] | None = Field(default=None, description="Expected non-automatic event, if declared")
    actual_event: dict[str, object] | None = Field(default=None, description="Actual non-automatic event, if produced")
    error: str | None = Field(default=None, description="Stable mismatch or process error code")
    field_diffs: list[MpEventDiff] = Field(default_factory=list, description="Bounded exact expected/actual field diff")
    exit_code: int | None = Field(default=None, description="normalizer-cli normalization process exit code")
    stderr: str = Field(default="", description="Bounded normalization-process stderr")
    trace_exit_code: int | None = Field(default=None, description="Separate normalizer-cli --trace process exit code")
    trace: str = Field(default="", description="Bounded stdout/stderr from the separate --trace process")
    diagnostics: list[str] = Field(default_factory=list, description="Bounded runtime and trace diagnostic lines")
    warnings: list[str] = Field(default_factory=list, description="Filtered non-empty runtime warning lines")
    duration_ms: float = Field(default=0, ge=0, description="Observed wall time for this replay case")


class MpObservedCase(SdkModel):
    """Expectation-independent runtime observation suitable for safe replay caching."""

    case_id: str
    raw_sha256: str = Field(default="", description="SHA-256 identity of the exact observed RAW")
    status: Literal["normalized", "rejected", "error"]
    actual_event: dict[str, object] | None = None
    error: str | None = None
    exit_code: int | None = None
    stderr: str = ""
    trace_exit_code: int | None = None
    trace: str = ""
    diagnostics: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    duration_ms: float = Field(default=0, ge=0)


class MpGraphArtifact(SdkModel):
    """Immutable controller-owned compiled graph bytes; no temporary path escapes the API."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    graph_bytes: bytes = Field(exclude=True, repr=False, description="Exact formulas_graph.json bytes")
    graph_sha256: str
    formula_sha256: str
    config_fingerprint: str
    environment_fingerprint: str
    automatic_fields: frozenset[str] = Field(default_factory=frozenset)


class MpCompileReport(SdkModel):
    """Typed rcc result and, on success, an in-memory graph artifact."""

    ok: bool
    artifact: MpGraphArtifact | None = None
    errors: list[str] = Field(default_factory=list)
    diagnostics: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    formula_sha256: str = ""
    graph_sha256: str = ""
    config_fingerprint: str = ""
    environment_fingerprint: str = ""
    timings_ms: dict[str, float] = Field(default_factory=dict)
    cache_hit: bool = False
    attempts: int = Field(default=1, ge=1, exclude_if=lambda value: value == 1)


class MpReplayReport(SdkModel):
    """Expectation-independent normalizer-cli observations for a compiled graph."""

    ok: bool = Field(description="True when every case produced valid official runtime output")
    graph_sha256: str
    formula_sha256: str
    config_fingerprint: str
    environment_fingerprint: str
    cases: list[MpObservedCase] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    diagnostics: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    timings_ms: dict[str, float] = Field(default_factory=dict)
    cache_hit: bool = False
    attempts: int = Field(default=1, ge=1, exclude_if=lambda value: value == 1)


class MpValidationReport(SdkModel):
    """Separate graph compilation and runtime replay results without import claims."""

    ok: bool = Field(description="True only when graph build and every expected replay outcome pass")
    graph_ok: bool = Field(description="Whether rcc built formulas_graph.json successfully")
    replay_ok: bool = Field(description="Whether all normalizer-cli cases match expectations")
    errors: list[str] = Field(default_factory=list, description="Stable graph/replay error codes")
    diagnostics: list[str] = Field(
        default_factory=list,
        description="Bounded official rcc/runtime diagnostics with exact file, line and compiler messages",
    )
    warnings: list[str] = Field(default_factory=list, description="Filtered compiler and runtime warnings")
    formula_sha256: str = Field(default="", description="SHA-256 of exact formula.xp bytes")
    graph_sha256: str = Field(default="", description="SHA-256 of generated formulas_graph.json")
    cases: list[MpCaseResult] = Field(default_factory=list, description="Per-RAW actual results")
    config_fingerprint: str = Field(default="", description="Fingerprint of executable and supporting-file inputs")
    environment_fingerprint: str = Field(default="", description="Fingerprint of runtime-relevant environment values")
    timings_ms: dict[str, float] = Field(default_factory=dict, description="Per-stage and overall wall timings")
    cache_hits: list[str] = Field(default_factory=list, description="Compile/replay stages served by the bounded cache")
    attempts: dict[str, int] = Field(
        default_factory=dict,
        exclude_if=lambda value: not value,
        description="Official process/transport attempts only when a retry was required",
    )
    external_acceptance: Literal["not_run"] = Field(default="not_run", description="MP import is never claimed by this report")


ERROR_CATALOG = {
    "mp_sdk_config_invalid": "Check SDK executable, supporting-file paths, evidence bounds and artifact compatibility",
    "mp_sdk_filesystem_failed": "Check isolated workspace and supporting-file filesystem access",
    "mp_sdk_process_failed": "Inspect the captured exit code, stderr and compiler/runtime diagnostics",
    "mp_sdk_rcc_failed": "Fix formula.xp using rcc errors and warnings",
    "mp_sdk_expected_normalized": "RAW expected a normalized event but MP rejected it",
    "mp_sdk_expected_rejection": "RAW expected rejection but MP normalized it; inspect the actual event",
    "mp_sdk_event_mismatch": "Inspect field_diffs for exact expected and actual non-automatic fields",
    "mp_sdk_invalid_output": "Do not infer event shape from malformed or oversized SDK output",
    "mp_sdk_timeout": "The named compile/replay/overall stage reached a finite configured deadline",
    "embedding_provider_invalid_vector": "Configure an embedding provider returning finite numeric vectors",
    "embedding_provider_returned_zero_vector": "Configure an embedding provider returning nonzero vectors",
    "embedding_provider_count_mismatch": "Check embedding provider batch response cardinality",
    "embedding_provider_dimension_mismatch": "Use one embedding model and dimension for query and documents",
}
