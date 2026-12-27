"""Bounded XP-only formula reuse from submitted Parser cases, never Native Registry."""

from __future__ import annotations

import hashlib

from sqlalchemy.orm import Session
from typing import TYPE_CHECKING, Literal

from parser_agent.domain.models.case import CaseForm
from parser_agent.storage import cases as case_repository

from parser_agent.services import cases as native_cases
from parser_agent.services.runtime import runtime

if TYPE_CHECKING:
    from mp_siem_sdk import MpEvidenceCase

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
    from mp_siem_sdk import mp_profile_from_env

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
    from mp_siem_sdk import MpEvidenceCase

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
    from mp_siem_sdk import mp_profile_from_env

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
    from mp_siem_sdk import mp_profile_from_env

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


def fill_form(case_id: str, **slots) -> dict:
    """Resolve the MP profile from the process env before storing the formula slot."""
    if slots.get("mp_formula") is not None:
        from mp_siem_sdk import mp_profile_from_env

        try:
            slots["mp_profile"] = mp_profile_from_env()
        except ValueError as error:
            return {"ok": False, "error": str(error), "case_id": case_id}
    return native_cases.fill_form(case_id, **slots)


def case_status(case_id: str) -> dict:
    """Return XP-only case readiness without reading Native Registry or dispatch."""
    case = native_cases.get_case(case_id)
    if case is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    form = CaseForm.model_validate(case["form"])
    required = {
        "log_description": bool((form.log_description or "").strip()),
        "reason": bool((form.reason or "").strip()),
        "parser_id": bool(form.mp_parser_id),
        "family": bool(form.mp_family),
        "mp_formula": bool(form.mp_formula),
    }
    outstanding = [name for name, present in required.items() if not present]
    formula = form.mp_formula or ""
    formula_hash = hashlib.sha256(formula.encode("utf-8")).hexdigest() if formula else None
    validated = bool(formula_hash and form.mp_validated_formula_sha256 == formula_hash)
    if not outstanding and not validated:
        outstanding.append("official_validation")
    if outstanding:
        first = outstanding[0]
        next_action = (
            "validate_mp_formula(formula=..., evidence=...)"
            if first == "official_validation"
            else f"set_case(case_id='{case_id}', {first}=...)"
        )
    else:
        next_action = f"submit(case_id='{case_id}')"
    return {
        "ok": True,
        "case_id": case_id,
        "status": case["status"],
        "verdict_preview": {"decision": "new_formula" if validated else "unknown"},
        "filled": {**required, "official_validation": validated},
        "outstanding": outstanding,
        "next_action": next_action,
        "workspace": {
            "mp_parser_id": form.mp_parser_id,
            "mp_family": form.mp_family,
            "mp_profile": form.mp_profile,
            "formula_sha256": formula_hash,
            "validated_formula_sha256": form.mp_validated_formula_sha256,
        },
    }


def decision(case_id: str, formula: str, profile: str) -> Literal["reuse", "new_formula"]:
    """Derive reuse from another submitted case with the exact same validated formula."""
    formula_hash = hashlib.sha256(formula.encode("utf-8")).hexdigest()
    with Session(runtime.engine()) as session:
        records = case_repository.list_submitted_cases(session, limit=101)
    for other in records[:100]:
        if other["case_id"] == case_id:
            continue
        form = other["form"]
        if form.get("mp_profile") != profile or not form.get("mp_formula"):
            continue
        other_formula = form["mp_formula"]
        other_hash = hashlib.sha256(other_formula.encode("utf-8")).hexdigest()
        if form.get("mp_validated_formula_sha256") == other_hash and other_hash == formula_hash:
            return "reuse"
    return "new_formula"


def retire_case(case_id: str, *, reason: str = "") -> dict:
    """Withdraw a submitted MP formula revision from validated candidates."""
    with runtime.session_scope() as session:
        case = case_repository.get_case(session, case_id, for_update=True)
        if case is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        if case["status"] != "submitted":
            return {"ok": False, "error": "case_not_retirable", "case_id": case_id, "status": case["status"]}
        updated = case_repository.retire(session, case_id)
    if updated is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    return {"ok": True, "case": updated, "reason": reason}
