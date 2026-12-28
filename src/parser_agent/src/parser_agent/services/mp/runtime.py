"""Explicit MP-only observation runtime backed by the official MP SDK."""

from collections.abc import Sequence

from parser_agent.domain.models import PARSER_OBSERVATION_FIELDS

from . import cases as mp_cases

_BATCH_SIZE = 100


def _unknown(candidate_count: int) -> dict:
    return {
        "ok": False,
        "status": "unknown",
        "dispatch_status": "unknown",
        "error": "no_parser_matched",
        "parser_id": None,
        "candidates": candidate_count,
    }


def _ordered_candidates(candidates: list[dict]) -> list[dict]:
    """Order revisions newest-first so a rejected revision can fall back to an older one."""
    return sorted(candidates, key=lambda item: item.get("created_at", ""), reverse=True)


def _batches(indices: list[int], limit: int):
    for start in range(0, len(indices), limit):
        yield indices[start:start + limit]


def execute_observations(raws: Sequence[str], candidate: dict | None = None, formula_sha256: str | None = None) -> list[dict]:
    """Replay formula candidates in official batches while deriving each RAW verdict independently."""
    raw_list = [raw.rstrip("\r\n") for raw in raws]
    if not raw_list:
        return []
    if candidate is not None and formula_sha256 is not None:
        raise ValueError("invalid_tool_arguments")
    candidates = _ordered_candidates(mp_cases.validated_candidates())
    if formula_sha256 is not None:
        candidates = [item for item in candidates if item["formula_sha256"] == formula_sha256]
    if candidate is not None:
        candidates.append({**candidate, "created_at": candidate.get("created_at", "9999")})
    if not candidates:
        return [_unknown(0) for _raw in raw_list]

    from mp_siem_sdk import MpEvidenceCase, config_from_env, get_mp_siem_sdk

    config = config_from_env()
    sdk = get_mp_siem_sdk()
    batch_size = max(1, min(_BATCH_SIZE, config.max_cases))
    matches: dict[int, list[dict]] = {index: [] for index in range(len(raw_list))}
    matched_parsers: dict[int, set[str]] = {index: set() for index in range(len(raw_list))}
    errors: dict[int, dict] = {}

    def fail(index: int, code: str, current: dict, fields: list[str] | None = None) -> None:
        error = {
            "ok": False,
            "status": "error",
            "dispatch_status": "error",
            "error": code,
            "case_id": current["case_id"],
        }
        if fields is not None:
            error["fields"] = fields
        errors.setdefault(index, error)

    for current in candidates:
        active = [index for index in range(len(raw_list)) if index not in errors]
        if not active:
            break
        compiled = sdk.compile_formula(current["formula"], config)
        if not compiled.ok or compiled.artifact is None:
            for index in active:
                fail(index, "mp_sdk_rcc_failed", current)
            break

        for chunk in _batches(active, batch_size):
            evidence = [
                MpEvidenceCase(
                    case_id="current" if len(raw_list) == 1 else f"case-{index}",
                    raw=raw_list[index],
                )
                for index in chunk
            ]
            replayed = sdk.replay(compiled.artifact, evidence, config)
            if not replayed.cases:
                for index in chunk:
                    fail(index, "mp_sdk_process_failed", current)
                continue

            observed_by_id = {observed.case_id: observed for observed in replayed.cases}
            for position, expected in enumerate(evidence):
                index = chunk[position]
                observed = observed_by_id.get(expected.case_id)
                if observed is None:
                    fail(index, "mp_sdk_process_failed", current)
                    continue
                if observed.status == "error":
                    fail(index, "mp_sdk_process_failed", current)
                    continue
                if observed.status == "normalized" and set((observed.actual_event or {}).keys()) != PARSER_OBSERVATION_FIELDS:
                    fail(
                        index,
                        "mp_parser_scope_violation",
                        current,
                        sorted((observed.actual_event or {}).keys()),
                    )
                    continue
                if observed.status == "normalized" and current["parser_id"] not in matched_parsers[index]:
                    matched_parsers[index].add(current["parser_id"])
                    matches[index].append({
                        "parser_id": current["parser_id"],
                        "family": current["family"],
                        "case_id": current["case_id"],
                        "observation": observed.actual_event,
                        "formula_sha256": current["formula_sha256"],
                    })

    results = []
    for index in range(len(raw_list)):
        if index in errors:
            results.append(errors[index])
            continue
        found = matches[index]
        if not found:
            results.append(_unknown(len(candidates)))
        elif len(found) > 1:
            results.append({
                "ok": False,
                "status": "ambiguous",
                "dispatch_status": "ambiguous",
                "matches": found,
            })
        else:
            results.append({
                "ok": True,
                "status": "covered",
                "dispatch_status": "covered",
                **found[0],
            })
    return results


def execute_observation(raw: str, candidate: dict | None = None, formula_sha256: str | None = None) -> dict:
    """Replay newest compatible revisions and accept only one normalized parser_id."""
    return execute_observations([raw], candidate, formula_sha256)[0]
