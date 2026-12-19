"""Typed SDK configuration, evidence and validation reports."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SdkModel(BaseModel):
    """Closed SDK boundary model."""

    model_config = ConfigDict(extra="forbid")


class MpSiemSdkConfig(SdkModel):
    """Official executable and supporting-file locations."""

    normalizer_cli: Path = Field(description="Path to official normalizer-cli executable")
    rcc: Path = Field(description="Path to official rcc executable")
    taxonomy: Path = Field(description="Official taxonomy.json used by rcc")
    knowledge_base: Path = Field(description="KB directory or archive associated with the graph")
    schema_file: Path | None = Field(default=None, description="Optional tabular-list schema.json")
    appendix: Path | None = Field(default=None, description="Optional appendix.xp for automatic host fields")
    lib_path: Path | None = Field(default=None, description="Optional macro directory")
    dotnet_root: Path | None = Field(default=None, description="Optional local .NET runtime root for rcc")
    timeout_seconds: float = Field(default=30, gt=0, description="Timeout for every external process")


class MpEvidenceCase(SdkModel):
    """One RAW input and its expected runtime outcome."""

    case_id: str = Field(min_length=1, description="Stable evidence case identifier")
    raw: str = Field(min_length=1, description="One physical RAW line without embedded newline")
    expect: Literal["normalized", "rejected"] = Field(default="normalized", description="Expected MP runtime outcome")
    expected_event: dict[str, object] | None = Field(
        default=None,
        description="Optional exact non-automatic event fields expected for normalized output",
    )


class MpCaseResult(SdkModel):
    """Actual result of one normalizer-cli process."""

    case_id: str = Field(description="Evidence case identifier")
    ok: bool = Field(description="Whether actual MP outcome matches the expectation")
    status: Literal["normalized", "rejected", "error"] = Field(description="Observed MP process outcome")
    expected_event: dict[str, object] | None = Field(default=None, description="Expected non-automatic event, if declared")
    actual_event: dict[str, object] | None = Field(default=None, description="Actual non-automatic event, if produced")
    error: str | None = Field(default=None, description="Stable mismatch or process error code")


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
    warnings: list[str] = Field(default_factory=list, description="Compiler and runtime warnings")
    formula_sha256: str = Field(default="", description="SHA-256 of exact formula.xp bytes")
    graph_sha256: str = Field(default="", description="SHA-256 of generated formulas_graph.json")
    cases: list[MpCaseResult] = Field(default_factory=list, description="Per-RAW actual results")
    external_acceptance: Literal["not_run"] = Field(default="not_run", description="MP import is never claimed by this report")


ERROR_CATALOG = {
    "mp_sdk_config_invalid": "Check SDK executable and supporting-file paths",
    "mp_sdk_process_failed": "Inspect the captured compiler/runtime diagnostics",
    "mp_sdk_rcc_failed": "Fix formula.xp using rcc errors and warnings",
    "mp_sdk_expected_normalized": "RAW expected a normalized event but MP rejected it",
    "mp_sdk_expected_rejection": "RAW expected rejection but MP normalized it",
    "mp_sdk_event_mismatch": "Compare expected and actual non-automatic fields",
    "mp_sdk_invalid_output": "Do not infer event shape from malformed SDK output",
    "mp_sdk_timeout": "Increase analysis scope or simplify the formula; do not hide the timeout",
}
