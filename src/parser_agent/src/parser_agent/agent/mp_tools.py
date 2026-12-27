"""XP-only Parser authoring tools: official SDK proof, formula reuse and MP case flow."""

import hashlib

from mp_siem_sdk import MpEvidenceCase, config_from_env, get_mp_siem_sdk, get_reference_search, mp_profile_from_env

from parser_agent.domain.models import PARSER_OBSERVATION_FIELDS
from parser_agent.domain.mp.response import MpParserResponse
from parser_agent.services.mp import cases as mp_cases, runtime as mp_runtime
from parser_agent.services.runtime import runtime as registry_runtime
from parser_agent.services.semantic import embedding_client, model_name

from .tools import (
    RegistryTool,
    _OBSERVATION_CASE_ID,
    _case_scope_error,
    explain,
    feedback,
    registry_tool,
    submit,
    web_search,
)


@registry_tool()
def search_mp_siem_reference(query: str, limit: int = 8, snippet_chars: int = 500) -> dict:
    """Searches official MP docs: exact AND terms first, then a ranked OR fallback."""
    return get_reference_search(
        embedding_client=embedding_client(),
        embedding_model=model_name(),
    ).search(query, limit=limit, snippet_chars=snippet_chars)


@registry_tool()
def get_mp_siem_reference_page(page: str, offset: int = 0, limit_chars: int = 6000) -> dict:
    """Reads one official reference page with exact offsets and pagination metadata."""
    return get_reference_search().get_page(page, offset=offset, limit_chars=limit_chars)


@registry_tool()
def validate_mp_formula(formula: str, evidence: list[MpEvidenceCase]) -> dict:
    """Builds any XP formula with rcc and replays evidence through normalizer-cli."""
    bound_case_id = _OBSERVATION_CASE_ID.get()
    if bound_case_id:
        case = registry_runtime.get_case(bound_case_id)
        if case is not None:
            form = case["form"]
            parser_id = form.get("mp_parser_id")
            profile = form.get("mp_profile") or mp_profile_from_env()
            if parser_id:
                previous = mp_cases.evidence_for_parser(parser_id, profile, exclude_case_id=bound_case_id)
                known_raws = {case.raw for case in evidence}
                evidence = [*evidence, *(item for item in previous if item.raw not in known_raws)]
    report = get_mp_siem_sdk().validate(formula, evidence, config_from_env())
    payload = report.model_dump(mode="json")
    if report.ok and report.graph_ok and report.replay_ok:
        violations = {
            case.case_id: sorted((case.actual_event or {}).keys())
            for case in report.cases
            if case.status == "normalized" and set((case.actual_event or {}).keys()) != PARSER_OBSERVATION_FIELDS
        }
        if violations:
            return {
                "ok": False,
                "error": "mp_parser_scope_violation",
                "message": "Parser replay must produce only msgid and time; all other assignments are forbidden.",
                "violations": violations,
                "validation": payload,
            }
    if bound_case_id and report.ok and report.graph_ok and report.replay_ok:
        attached = registry_runtime.fill_case(
            bound_case_id,
            mp_formula=formula,
            mp_validated_formula_sha256=hashlib.sha256(formula.encode("utf-8")).hexdigest(),
            mp_negative_evidence=sorted({case.raw for case in evidence if case.expect == "rejected"}),
        )
        if not attached.get("ok"):
            return {**attached, "validation": payload}
        payload["case_attached"] = True
    return payload


@registry_tool()
def search_mp_formula_cases(parser_id: str = "", family: str = "", limit: int = 3) -> dict:
    """Find bounded same-profile submitted formula candidates before designing a new one."""
    return mp_cases.search_mp_cases(parser_id=parser_id, family=family, limit=limit)


@registry_tool()
def get_mp_formula_case(case_id: str, parser_id: str = "", family: str = "") -> dict:
    """Read one scoped formula candidate; every reuse still needs fresh official replay."""
    return mp_cases.get_mp_case(case_id, parser_id=parser_id, family=family)


def _mp_case_status(case_id: str) -> dict:
    scope_error = _case_scope_error(case_id)
    if scope_error is not None:
        return scope_error
    return registry_runtime.mp_case_status(case_id)


def _mp_case_tool():
    def checked_xp_case(
        case_id: str,
        log_description: str | None = None,
        reason: str | None = None,
        parser_id: str | None = None,
        family: str | None = None,
        mp_formula: str | None = None,
    ):
        scope_error = _case_scope_error(case_id)
        if scope_error is not None:
            return scope_error
        filled = registry_runtime.fill_case(
            case_id,
            log_description=log_description,
            reason=reason,
            mp_parser_id=parser_id,
            mp_family=family,
            mp_formula=mp_formula,
        )
        if not filled.get("ok"):
            return filled
        return registry_runtime.mp_case_status(case_id)

    return RegistryTool.from_function(
        checked_xp_case,
        name="set_case",
        description="Fill XP-only case metadata and formula.xp; Native fields are not accepted.",
        mutates=True,
    )


def _submit_mp(case_id: str, unknown: bool = False):
    scope_error = _case_scope_error(case_id)
    if scope_error is not None:
        return scope_error
    case = registry_runtime.get_case(case_id)
    if case is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    form = case["form"]
    if not (form.get("log_description") or "").strip():
        return {"ok": False, "error": "missing_log_description"}
    if not (form.get("reason") or "").strip():
        return {"ok": False, "error": "case_form_incomplete", "outstanding": ["reason"]}
    if unknown:
        open_feedback = registry_runtime.list_feedback("open", agent="parser")
        if not any(item["blocking"] and case["raw"] in item["evidence"] for item in open_feedback):
            return {
                "ok": False,
                "error": "missing_unknown_feedback",
                "recovery": "Report the precise blocking limitation with this RAW before unknown submit.",
            }
        response = MpParserResponse(
            decision="unknown",
            log_description=form["log_description"],
            reason=form["reason"],
        )
        profile = None
    else:
        status = registry_runtime.mp_case_status(case_id)
        if status["outstanding"]:
            code = (
                "mp_formula_validation_required"
                if {"mp_formula", "official_validation"}.intersection(status["outstanding"])
                else "case_form_incomplete"
            )
            return {
                "ok": False,
                "error": code,
                "outstanding": status["outstanding"],
                "next_action": status["next_action"],
            }
        formula = form["mp_formula"]
        try:
            profile = mp_profile_from_env()
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        if form.get("mp_profile") != profile:
            return {"ok": False, "error": "mp_formula_validation_required"}
        response = MpParserResponse(
            decision=registry_runtime.mp_decision(case_id, formula, profile),
            parser_id=form["mp_parser_id"],
            family=form["mp_family"],
            log_description=form["log_description"],
            reason=form["reason"],
            formula_sha256=hashlib.sha256(formula.encode("utf-8")).hexdigest(),
        )
    if response.decision != "unknown":
        replayed = mp_runtime.execute_observation(
            case["raw"],
            candidate={
                "case_id": case_id,
                "parser_id": response.parser_id,
                "family": response.family,
                "profile": profile,
                "formula": formula,
                "formula_sha256": response.formula_sha256,
            },
        )
        if not replayed.get("ok"):
            return {
                "ok": False,
                "error": replayed.get("error") or (
                    "ambiguous_parser_selection" if replayed.get("status") == "ambiguous" else "authoring_replay_failed"
                ),
                "matches": replayed.get("matches", []),
            }
        if replayed.get("formula_sha256") != response.formula_sha256:
            return {"ok": False, "error": "authoring_replay_failed", "matches": [replayed]}
    marked = registry_runtime.mark_case_submitted(case_id, response)
    if not marked.get("ok"):
        return marked
    return {
        "ok": True,
        "submitted": True,
        "case_id": case_id,
        "decision": response.decision,
        "parser_id": response.parser_id,
        "response": response.model_dump(mode="json"),
    }


def _mp_submit_tool():
    return RegistryTool.from_function(
        _submit_mp,
        name=submit.name,
        description="Submit an XP-only case; accepted outcomes require exact official formula proof.",
        mutates=True,
        return_direct=True,
    )


def registry_mp_tools() -> list:
    """Return the disjoint XP-only controller tool surface."""
    return [
        web_search,
        feedback,
        explain,
        _mp_case_tool(),
        RegistryTool.from_function(
            _mp_case_status,
            name="case_status",
            description="Show XP-only case metadata and official-validation readiness.",
        ),
        _mp_submit_tool(),
        search_mp_siem_reference,
        get_mp_siem_reference_page,
        search_mp_formula_cases,
        get_mp_formula_case,
        validate_mp_formula,
    ]
