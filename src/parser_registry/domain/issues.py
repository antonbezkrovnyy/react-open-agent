from enum import Enum
from typing import Literal, TypedDict

from pydantic import ConfigDict

from .primitives import RegistryModel


class IssueKind(str, Enum):
    ARCHITECTURE = "architecture"
    STRUCTURE = "structure"
    UNREACHABLE_COMPONENT = "unreachable_component"
    CATCH_ALL = "catch_all"
    SCHEMA_REQUIRED_MISMATCH = "schema_required_mismatch"
    INVALID_FIELD_SOURCE = "invalid_field_source"
    MISSING_NEAR_MISS = "missing_near_miss"
    DOCUMENTATION = "documentation"
    SEMANTIC = "semantic"
    POSITIVE_EVIDENCE = "positive_evidence"
    DUPLICATE_SCHEMA_FIELD = "duplicate_schema_field"
    MISSING_FIELD_DESCRIPTION = "missing_field_description"
    MISSING_STATIC_VALUE = "missing_static_value"
    DYNAMIC_FIELD_HAS_STATIC_VALUE = "dynamic_field_has_static_value"
    PATTERN_POSITIVE = "PATTERN_POSITIVE"
    PATTERN_NEGATIVE = "PATTERN_NEGATIVE"
    MISSING_EXPECTED_CAPTURES = "missing_expected_captures"
    UNDOCUMENTED_CAPTURES = "undocumented_captures"
    CAPTURE_MISMATCH = "capture_mismatch"
    NEGATIVE_EVIDENCE = "negative_evidence"
    GLOBAL_DISPATCH = "global_dispatch"


class Issue(RegistryModel):
    model_config = ConfigDict(extra="allow")

    kind: IssueKind


class ValidationScope(RegistryModel):
    ok: bool
    checks: list[str]


class ValidationReport(RegistryModel):
    ok: bool
    issues: list[Issue]
    evidence: int
    scopes: dict[str, ValidationScope]
    not_checked: list[str]


class ExecutionResult(TypedDict):
    ok: bool
    status: Literal["parsed", "rejected"]
    raw: str
    parser_id: str
    captures: dict[str, object]
    residual: str
    error: str | None
    failed_stage: int | None
    failed_layer: str | None
    trace: list[dict]


class ParserMatch(TypedDict):
    parser_id: str
    result: ExecutionResult


class CoveredDispatchResult(TypedDict):
    status: Literal["covered"]
    ok: Literal[True]
    parser_id: str
    result: ExecutionResult


class AmbiguousDispatchResult(TypedDict):
    status: Literal["ambiguous"]
    ok: Literal[False]
    matches: list[ParserMatch]
    error: str


class UnknownDispatchResult(TypedDict):
    status: Literal["unknown"]
    ok: Literal[False]
    matches: list[ParserMatch]
    error: str
    diagnosis: ExecutionResult | None


DispatchResult = CoveredDispatchResult | AmbiguousDispatchResult | UnknownDispatchResult
