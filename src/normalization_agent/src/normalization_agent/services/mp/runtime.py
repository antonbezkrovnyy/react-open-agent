"""Official replay of Normalization-owned XP compositions and their declared capture transport."""

import hashlib

from parser_agent.domain.models.research import PARSER_OBSERVATION_FIELDS

from normalization_agent.domain.models.registry import NormalizationDefinition
from normalization_agent.services.runtime_base import NormalizationRuntimeBase


def _failure(error: str, *, captures: dict | None = None, trace: list[dict] | None = None, **details) -> dict:
    return {
        "ok": False,
        "error": error,
        "captures": captures or {},
        "trace": trace or [],
        **details,
    }


def execute_mp_formula(
    profile: NormalizationDefinition,
    raw: str,
    parser_observation: dict,
) -> dict:
    """Compile/replay a profile composition and prove that Parser-owned observations stay exact."""
    if profile.mp_formula is None:
        return _failure("mp_formula_executor_required")
    if set(profile.mp_capture_map) & PARSER_OBSERVATION_FIELDS:
        return _failure("mp_capture_map_invalid", fields=sorted(set(profile.mp_capture_map) & PARSER_OBSERVATION_FIELDS))
    if set(profile.mp_capture_map.values()) & PARSER_OBSERVATION_FIELDS:
        return _failure(
            "mp_capture_map_invalid",
            fields=sorted(set(profile.mp_capture_map.values()) & PARSER_OBSERVATION_FIELDS),
        )
    try:
        from mp_siem_sdk import config_from_env, get_mp_siem_sdk

        config = config_from_env()
        sdk = get_mp_siem_sdk()
        compiled = sdk.compile_formula(profile.mp_formula, config)
    except (OSError, ValueError) as error:
        code = str(error) if str(error).startswith("mp_sdk_") else "mp_sdk_config_invalid"
        return _failure(code)
    if not compiled.ok or compiled.artifact is None:
        return _failure(
            compiled.errors[0] if compiled.errors else "mp_sdk_rcc_failed",
            trace=[{"stage": "compile", "diagnostics": compiled.diagnostics}],
        )
    from mp_siem_sdk import MpEvidenceCase

    evidence = [MpEvidenceCase(case_id="current", raw=raw)]
    try:
        replayed = sdk.replay(compiled.artifact, evidence, config)
    except (OSError, ValueError) as error:
        code = str(error) if str(error).startswith("mp_sdk_") else "mp_sdk_process_failed"
        return _failure(code)
    if not replayed.cases:
        return _failure(
            replayed.errors[0] if replayed.errors else "mp_sdk_process_failed",
            trace=[{"stage": "replay", "diagnostics": replayed.diagnostics}],
        )
    observed = replayed.cases[0]
    if observed.status == "error":
        return _failure(observed.error or "mp_sdk_process_failed", trace=[{"stage": "replay", "diagnostics": observed.diagnostics}])
    if observed.status != "normalized":
        return _failure("mp_sdk_expected_normalized", trace=[{"stage": "replay", "diagnostics": observed.diagnostics}])
    if observed.raw_sha256 != hashlib.sha256(raw.encode("utf-8")).hexdigest():
        return _failure("mp_observation_raw_mismatch")
    actual = observed.actual_event
    if actual is None:
        return _failure("mp_sdk_invalid_output")
    transport = set(profile.mp_capture_map.values())
    unexpected = sorted(set(actual) - PARSER_OBSERVATION_FIELDS - transport)
    if unexpected:
        return _failure("mp_normalization_scope_violation", fields=unexpected)
    parser_fields = {name: actual[name] for name in PARSER_OBSERVATION_FIELDS if name in actual}
    if parser_fields != parser_observation:
        return _failure(
            "mp_parser_observation_mismatch",
            expected=parser_observation,
            actual=parser_fields,
        )
    captures = dict(parser_fields)
    for capture, field in profile.mp_capture_map.items():
        if field not in actual:
            return _failure("mp_capture_missing", capture=capture, transport=field)
        captures[capture] = actual[field]
    return {"ok": True, "captures": captures, "trace": []}


class RuntimeMpNormalization(NormalizationRuntimeBase):
    """MP runtime; every profile composition is proven through the official SDK."""

    formula_executor = staticmethod(execute_mp_formula)

    def _case_service(self):
        from normalization_agent.services.mp import cases as mp_cases

        return mp_cases
