"""Оркестрация формы наблюдения: заведение, слоты, деривация вердикта.

`decision` и `parser_id` — не данные модели: они выводятся из фактов (dispatch +
diff черновика относительно base_release). Форма хранит только то, что знает
только модель: log_description, reason, research_report (DESIGN_case-form §1.3).
"""
from uuid import uuid4

from sqlalchemy.orm import Session

from mp_siem_sdk import mp_profile_from_env
from parser_agent.domain import CaseForm, FieldSpec, ResearchReport
from parser_agent.engine import dispatch
from parser_agent.storage import cases as case_repository

from .runtime import runtime

REQUIRED_SLOTS = ("log_description", "reason")
REPORT_DECISIONS = ("extend", "new_branch")


def start_case(raw: str, base_release: int | None = None) -> dict:
    if base_release is None:
        base_release = runtime.load_active().version
    with runtime.session_scope() as session:
        return case_repository.create_case(session, uuid4().hex, raw, base_release)


def get_case(case_id: str) -> dict | None:
    with Session(runtime.engine()) as session:
        return case_repository.get_case(session, case_id)


def fill_form(
    case_id: str,
    *,
    draft_id: str | None = None,
    published_draft_id: str | None = None,
    published_release: int | None = None,
    log_description: str | None = None,
    reason: str | None = None,
    report=None,
    report_record_schema: list | None = None,
    mp_formula: str | None = None,
    mp_validated_formula_sha256: str | None = None,
    mp_negative_evidence: list[str] | None = None,
    mp_parser_id: str | None = None,
    mp_family: str | None = None,
    expected_draft_id: str | None = None,
    check_draft_unchanged: bool = False,
) -> dict:
    """Атомарно меняет слоты под row lock, не теряя параллельные обновления."""
    with runtime.session_scope() as session:
        case = case_repository.get_case(session, case_id, for_update=True)
        if case is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        if case["status"] == "submitted":
            return {"ok": False, "error": "case_already_submitted", "case_id": case_id}
        form = CaseForm.model_validate(case["form"])
        if check_draft_unchanged and form.draft_id != expected_draft_id:
            return {
                "ok": False,
                "error": "case_draft_changed",
                "expected_draft_id": expected_draft_id,
                "actual_draft_id": form.draft_id,
                "recovery": "Продолжи от actual_draft_id и повтори минимальное изменение",
            }
        if isinstance(report, dict):
            report = ResearchReport.model_validate(report)
        if report_record_schema is not None:
            base = report if report is not None else form.report
            if base is None:
                return {"ok": False, "error": "report_section_without_report", "case_id": case_id}
            schema = [
                FieldSpec.model_validate(item) if isinstance(item, dict) else item
                for item in report_record_schema
            ]
            report = ResearchReport.model_validate({
                **base.model_dump(),
                "record_schema": [item.model_dump() for item in schema],
            })
        try:
            mp_profile = mp_profile_from_env() if mp_formula is not None else None
        except ValueError as error:
            return {"ok": False, "error": str(error), "case_id": case_id}
        updates = {
            key: value
            for key, value in {
                "draft_id": draft_id,
                "published_draft_id": published_draft_id,
                "published_release": published_release,
                "log_description": log_description,
                "reason": reason,
                "report": report,
                "mp_formula": mp_formula,
                "mp_profile": mp_profile,
                "mp_validated_formula_sha256": mp_validated_formula_sha256,
                "mp_negative_evidence": mp_negative_evidence,
                "mp_parser_id": mp_parser_id,
                "mp_family": mp_family,
            }.items()
            if value is not None
        }
        form_data = form.model_dump()
        if mp_formula is not None and mp_formula != form.mp_formula and mp_validated_formula_sha256 is None:
            form_data["mp_validated_formula_sha256"] = None
        form = CaseForm.model_validate({**form_data, **updates})
        updated = case_repository.update_form(session, case_id, form)
    if updated is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    return {"ok": True, "case": updated}


def attach_draft(
    case_id: str,
    draft_id: str,
    *,
    expected_draft_id: str | None = None,
    check_draft_unchanged: bool = False,
) -> dict:
    return fill_form(
        case_id,
        draft_id=draft_id,
        expected_draft_id=expected_draft_id,
        check_draft_unchanged=check_draft_unchanged,
    )


def attach_publication(
    case_id: str,
    draft_id: str,
    release: int,
    *,
    expected_draft_id: str | None = None,
    check_draft_unchanged: bool = False,
) -> dict:
    return fill_form(
        case_id,
        draft_id=draft_id,
        published_draft_id=draft_id,
        published_release=release,
        expected_draft_id=expected_draft_id,
        check_draft_unchanged=check_draft_unchanged,
    )


def derive_verdict(case: dict) -> dict:
    """decision/parser_id выводятся: dispatch active release + diff с base_release."""
    snapshot = runtime.load_active()
    selected = dispatch(snapshot, case["raw"])
    if selected["status"] != "covered":
        return {"decision": "unknown", "parser_id": None, "dispatch_status": selected["status"]}
    parser_id = selected.get("parser_id")
    if parser_id is None:
        # сломанный инвариант движка (тот же guard, что в engine.execute_observation)
        raise RuntimeError("covered dispatch without parser result")
    current = next(item for item in snapshot.parsers if item.parser_id == parser_id)
    base = runtime.load_release(case["base_release"])
    base_parser = None if base is None else next(
        (item for item in base.parsers if item.parser_id == parser_id), None,
    )
    if base_parser is None:
        decision = "new_branch"
    elif base_parser.model_dump(mode="json") == current.model_dump(mode="json"):
        decision = "reuse"
    else:
        decision = "extend"
    return {"decision": decision, "parser_id": parser_id, "dispatch_status": "covered"}


def workspace_summary(case: dict, form: CaseForm) -> dict:
    """Компактное актуальное состояние вместо повторной истории больших tool calls."""
    draft = runtime.get_draft(form.draft_id) if form.draft_id else None
    working = None
    if draft is not None:
        snapshot = draft["snapshot"]
        working = {
            "draft_id": draft["draft_id"],
            "base_release": draft["base_release"],
            "status": draft["status"],
            "components": {
                "literals": len(snapshot.literals),
                "atoms": len(snapshot.atoms),
                "composites": len(snapshot.composites),
                "parsers": len(snapshot.parsers),
            },
            "parser_ids": [item.parser_id for item in snapshot.parsers],
        }
    return {
        "base_release": case["base_release"],
        "working_draft": working,
        "published_draft_id": form.published_draft_id,
        "published_release": form.published_release,
        "research_id": case["research_id"],
    }


def case_status(case_id: str) -> dict:
    case = get_case(case_id)
    if case is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    form = CaseForm.model_validate(case["form"])
    verdict = derive_verdict(case)
    filled = {
        "log_description": bool((form.log_description or "").strip()),
        "reason": bool((form.reason or "").strip()),
        "report": form.report is not None,
        "draft": form.draft_id is not None,
    }
    outstanding = [slot for slot in REQUIRED_SLOTS if not filled[slot]]
    if verdict["decision"] in REPORT_DECISIONS and not filled["report"]:
        outstanding.append("report")
    next_action = f"set_case(case_id='{case_id}', {outstanding[0]}=...)" if outstanding else f"submit(case_id='{case_id}')"
    return {
        "ok": True,
        "case_id": case_id,
        "status": case["status"],
        "verdict_preview": verdict,
        "filled": filled,
        "outstanding": outstanding,
        "next_action": next_action,
        "workspace": workspace_summary(case, form),
    }


def mark_submitted(case_id: str, response) -> dict:
    with runtime.session_scope() as session:
        case = case_repository.get_case(session, case_id, for_update=True)
        if case is None:
            return {"ok": False, "error": "case_not_found", "case_id": case_id}
        if case["status"] == "submitted":
            return {"ok": False, "error": "case_already_submitted", "case_id": case_id}
        form = CaseForm.model_validate(case["form"]).model_copy(update={"submitted_response": response})
        updated = case_repository.mark_submitted(session, case_id, form)
    if updated is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    return {"ok": True, "case": updated}


def attach_research(case_id: str, research_id: int) -> dict:
    with runtime.session_scope() as session:
        updated = case_repository.attach_research(session, case_id, research_id)
    return {"ok": updated is not None, "case": updated}


def case_was_submitted(case_id: str, response) -> bool:
    case = get_case(case_id)
    return (
        case is not None
        and case["status"] == "submitted"
        and case["form"].get("submitted_response") == response.model_dump(mode="json")
    )

