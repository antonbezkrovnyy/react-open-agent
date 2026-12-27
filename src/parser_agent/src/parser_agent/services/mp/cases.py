"""Bounded XP-only formula reuse from submitted Parser cases, never Native Registry."""

import hashlib

from sqlalchemy.orm import Session

from mp_siem_sdk import MpEvidenceCase, mp_profile_from_env
from parser_agent.storage import cases as case_repository

from parser_agent.services.runtime import runtime

_SCAN_LIMIT = 100
_ACCEPTED_DECISIONS = {"reuse", "new_formula"}


def _candidate(case: dict, profile: str, parser_id: str, family: str) -> dict | None:
    if case.get("status") != "submitted":
        return None
    form = case["form"]
    response = form.get("submitted_response") or {}
    formula = form.get("mp_formula")
    if not formula or response.get("decision") not in _ACCEPTED_DECISIONS:
        return None
    formula_hash = hashlib.sha256(formula.encode("utf-8")).hexdigest()
    candidate_parser = form.get("mp_parser_id")
    candidate_family = form.get("mp_family")
    if (
        form.get("mp_profile") != profile
        or form.get("mp_validated_formula_sha256") != formula_hash
        or not candidate_parser
        or not candidate_family
        or (parser_id and candidate_parser != parser_id)
        or (family and candidate_family != family)
    ):
        return None
    return {
        "case_id": case["case_id"],
        "research_id": case.get("research_id"),
        "parser_id": candidate_parser,
        "family": candidate_family,
        "profile": profile,
        "formula_sha256": formula_hash,
        "description": form.get("log_description") or "",
        "negative_evidence": list(form.get("mp_negative_evidence") or []),
        "created_at": str(case["created_at"]),
        "_formula": formula,
        "_raw": case["raw"],
    }


def _records() -> list[dict]:
    with Session(runtime.engine()) as session:
        return case_repository.list_submitted_cases(session, limit=_SCAN_LIMIT + 1)


def validated_candidates() -> list[dict]:
    """Return exact formulas whose official proof matches their current bytes."""
    profile = mp_profile_from_env()
    candidates = []
    for case in _records()[:_SCAN_LIMIT]:
        candidate = _candidate(case, profile, "", "")
        if candidate is not None:
            candidates.append({
                **{key: value for key, value in candidate.items() if not key.startswith("_")},
                "formula": candidate["_formula"],
            })
    return candidates


def validated_formula(formula_sha256: str, parser_id: str) -> dict | None:
    """Return the exact validated Parser formula for a scoped downstream composition."""
    for candidate in validated_candidates():
        if candidate["formula_sha256"] == formula_sha256 and candidate["parser_id"] == parser_id:
            return candidate
    return None


def evidence_for_parser(parser_id: str, profile: str, *, exclude_case_id: str) -> list[MpEvidenceCase]:
    """Return prior positive evidence that a revision of the same parser must continue to cover."""
    candidates = []
    for case in _records()[:_SCAN_LIMIT]:
        if case["case_id"] == exclude_case_id:
            continue
        candidate = _candidate(case, profile, parser_id, "")
        if candidate is not None:
            candidates.append(MpEvidenceCase(
                case_id=f"prior_{case['case_id']}",
                raw=candidate["_raw"],
                expect="normalized",
            ))
    return candidates


def search_mp_cases(parser_id: str = "", family: str = "", limit: int = 3) -> dict:
    """Return compact same-profile candidates without exposing RAW or full formulas."""
    try:
        profile = mp_profile_from_env()
        records = _records()
        candidates = [
            candidate
            for case in records[:_SCAN_LIMIT]
            if (candidate := _candidate(case, profile, parser_id, family)) is not None
        ]
        items = [{key: value for key, value in candidate.items() if not key.startswith("_")} for candidate in candidates]
        return {
            "ok": True,
            "profile": profile,
            "items": items[:max(1, min(limit, 20))],
            "complete": len(records) <= _SCAN_LIMIT,
        }
    except ValueError as error:
        return {"ok": False, "error": str(error)}


def get_mp_case(case_id: str, parser_id: str = "", family: str = "") -> dict:
    """Return one exact formula only after repeating profile and parser/family scope checks."""
    try:
        profile = mp_profile_from_env()
        with Session(runtime.engine()) as session:
            case = case_repository.get_case(session, case_id)
        if case is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        candidate = _candidate(case, profile, parser_id, family)
        if candidate is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        return {
            "ok": True,
            **{key: value for key, value in candidate.items() if not key.startswith("_")},
            "formula": candidate["_formula"],
            "raw": candidate["_raw"],
        }
    except ValueError as error:
        return {"ok": False, "error": str(error), "case_id": case_id}
