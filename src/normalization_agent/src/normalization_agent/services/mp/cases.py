"""Bounded, controller-scoped MP formula candidate reuse from Normalization cases.

This module is also the MP-mode case service surface: same function names as
`services.cases`, but `fill_form` resolves the MP profile from the process env
and every verdict/result derivation replays compositions through the official
SDK executor. Native mode never imports this module.
"""

import hashlib

from normalization_agent.domain.models.case import CaseResult
from normalization_agent.services import cases as native_cases
from normalization_agent.services import parser_registry
from normalization_agent.services.mp.runtime import execute_mp_formula
from normalization_agent.storage import cases as case_repository
from normalization_agent.storage.db import Session, engine

# Mode-neutral case operations re-exported unchanged for a uniform service surface.
start_case = native_cases.start_case
get_case = native_cases.get_case
pending_draft = native_cases.pending_draft
attach_draft = native_cases.attach_draft
mark_submitted = native_cases.mark_submitted
attach_research = native_cases.attach_research
case_was_submitted = native_cases.case_was_submitted

_SCAN_LIMIT = 100


def _candidate(case: dict, profile: str, parser_id: str, family: str, families: dict[str, str]) -> dict | None:
    form = case["form"]
    candidate_parser = case["parser_id"]
    if (
        case.get("research_id") is None
        or not form.get("mp_formula")
        or form.get("mp_profile") != profile
        or (parser_id and candidate_parser != parser_id)
    ):
        return None
    candidate_family = families.get(candidate_parser, "")
    if family and candidate_family != family:
        return None
    formula = form["mp_formula"]
    return {
        "case_id": case["case_id"],
        "research_id": case["research_id"],
        "parser_id": candidate_parser,
        "family": candidate_family,
        "profile": profile,
        "formula_sha256": hashlib.sha256(formula.encode("utf-8")).hexdigest(),
        "base_release": case["base_release"],
        "parser_release": case["parser_release"],
        "created_at": str(case["created_at"]),
        "_formula": formula,
        "_raw": case["raw"],
        "_context": case["context"],
    }


def search_mp_cases(parser_id: str = "", family: str = "", limit: int = 3) -> dict:
    """Return compact same-profile candidates without exposing RAW or full formulas."""
    from mp_siem_sdk import mp_profile_from_env

    try:
        profile = mp_profile_from_env()
        families = {item.parser_id: item.family for item in parser_registry.load_active().parsers}
        with Session(engine()) as session:
            records = case_repository.list_submitted_cases(session, limit=_SCAN_LIMIT + 1)
        candidates = [
            candidate
            for case in records[:_SCAN_LIMIT]
            if (candidate := _candidate(case, profile, parser_id, family, families)) is not None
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
        families = {item.parser_id: item.family for item in parser_registry.load_active().parsers}
        with Session(engine()) as session:
            case = case_repository.get_case(session, case_id)
        if case is None or case.get("status") != "submitted":
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        candidate = _candidate(case, profile, parser_id, family, families)
        if candidate is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        return {
            "ok": True,
            **{key: value for key, value in candidate.items() if not key.startswith("_")},
            "formula": candidate["_formula"],
            "raw": candidate["_raw"],
            "context": candidate["_context"],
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


def derive_verdict(case: dict, **kwargs) -> dict:
    """Verdict derivation with mandatory official replay of MP compositions."""
    return native_cases.derive_verdict(case, formula_executor=execute_mp_formula, **kwargs)


def build_result(case: dict, **kwargs) -> CaseResult:
    """Case result with mandatory official replay of MP compositions."""
    return native_cases.build_result(case, formula_executor=execute_mp_formula, **kwargs)


def case_status(case_id: str, **kwargs) -> dict:
    """Case status with mandatory official replay of MP compositions."""
    return native_cases.case_status(case_id, formula_executor=execute_mp_formula, **kwargs)
