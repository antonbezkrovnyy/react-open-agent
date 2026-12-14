"""Оркестрация формы наблюдения: заведение, слоты, деривация вердикта.

`decision` и `parser_id` — не данные модели: они выводятся из фактов (dispatch +
diff черновика относительно base_release). Форма хранит только то, что знает
только модель: log_description, reason, research_report (DESIGN_case-form §1.3).
"""
from uuid import uuid4

from sqlalchemy.orm import Session

from parser_agent.domain import CaseForm, FieldSpec, ResearchReport
from parser_agent.engine import dispatch
from parser_agent.storage import cases as case_repository

from .runtime import engine, load_active, load_release, session_scope

REQUIRED_SLOTS = ("log_description", "reason")
REPORT_DECISIONS = ("extend", "new_branch")


def start_case(raw: str) -> dict:
    snapshot = load_active()
    with session_scope() as session:
        return case_repository.create_case(session, uuid4().hex, raw, snapshot.version)


def get_case(case_id: str) -> dict | None:
    with Session(engine()) as session:
        return case_repository.get_case(session, case_id)


def fill_form(
    case_id: str,
    *,
    draft_id: str | None = None,
    log_description: str | None = None,
    reason: str | None = None,
    report=None,
    report_record_schema: list | None = None,
) -> dict:
    case = get_case(case_id)
    if case is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    if case["status"] == "submitted":
        return {"ok": False, "error": "case_already_submitted", "case_id": case_id}
    form = CaseForm.model_validate(case["form"])
    if isinstance(report, dict):
        # LangChain может принести report словарём: форма хранит только валидную модель
        report = ResearchReport.model_validate(report)
    if report_record_schema is not None:
        # Секционный merge (фаза 4): правка output contract без переотправки всего
        # отчёта. Схема заменяется целиком и валидируется вместе с отчётом —
        # contract_source_mismatch за секционные правки тоже отвечает.
        base = report if report is not None else form.report
        if base is None:
            return {"ok": False, "error": "report_section_without_report", "case_id": case_id}
        schema = [
            FieldSpec.model_validate(item) if isinstance(item, dict) else item
            for item in report_record_schema
        ]
        report = ResearchReport.model_validate({**base.model_dump(), "record_schema": [item.model_dump() for item in schema]})
    updates = {
        key: value
        for key, value in {
            "draft_id": draft_id,
            "log_description": log_description,
            "reason": reason,
            "report": report,
        }.items()
        if value is not None
    }
    form = form.model_copy(update=updates)
    with session_scope() as session:
        updated = case_repository.update_form(session, case_id, form)
    if updated is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    return {"ok": True, "case": updated}


def attach_draft(case_id: str, draft_id: str) -> dict:
    return fill_form(case_id, draft_id=draft_id)


def derive_verdict(case: dict) -> dict:
    """decision/parser_id выводятся: dispatch active release + diff с base_release."""
    snapshot = load_active()
    selected = dispatch(snapshot, case["raw"])
    if selected["status"] != "covered":
        return {"decision": "unknown", "parser_id": None, "dispatch_status": selected["status"]}
    parser_id = selected.get("parser_id")
    if parser_id is None:
        # сломанный инвариант движка (тот же guard, что в engine.execute_observation)
        raise RuntimeError("covered dispatch without parser result")
    current = next(item for item in snapshot.parsers if item.parser_id == parser_id)
    base = load_release(case["base_release"])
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
    }


def mark_submitted(case_id: str, response) -> dict:
    case = get_case(case_id)
    if case is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    if case["status"] == "submitted":
        return {"ok": False, "error": "case_already_submitted", "case_id": case_id}
    form = CaseForm.model_validate(case["form"]).model_copy(update={"submitted_response": response})
    with session_scope() as session:
        updated = case_repository.mark_submitted(session, case_id, form)
    if updated is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    return {"ok": True, "case": updated}


def attach_research(case_id: str, research_id: int) -> dict:
    with session_scope() as session:
        updated = case_repository.attach_research(session, case_id, research_id)
    return {"ok": updated is not None, "case": updated}


def case_was_submitted(case_id: str, response) -> bool:
    case = get_case(case_id)
    return (
        case is not None
        and case["status"] == "submitted"
        and case["form"].get("submitted_response") == response.model_dump(mode="json")
    )

