"""Per-run research and capability feedback services used by the agent loop."""

from taxonomy_agent.storage.db import Session, engine, session_scope
from taxonomy_agent.storage import feedback as feedback_repository
from taxonomy_agent.storage import research as research_repository


def start_research(**kwargs) -> dict:
    with session_scope() as session:
        return research_repository.start_research(session, **kwargs)


def finish_research(research_id: int, result: dict) -> dict:
    with session_scope() as session:
        return research_repository.finish_research(session, research_id, result)


def get_research(research_id: int) -> dict | None:
    with Session(engine()) as session:
        return research_repository.get_research(session, research_id)


def list_research(parser_id: str = "", status: str = "", limit: int = 100) -> dict:
    with Session(engine()) as session:
        items = research_repository.list_research(session, parser_id=parser_id, status=status, limit=limit)
    return {"ok": True, "items": items, "total": len(items)}


def report_feedback(
    category: str,
    summary: str,
    *,
    run_id: str | None,
    case_id: str | None,
    evidence: list[str] | None = None,
    blocking: bool = False,
    proposed_contract: str = "",
    details: dict | None = None,
) -> dict:
    if not category.strip() or not summary.strip():
        return {"ok": False, "error": "invalid_tool_arguments", "recovery": "Feedback category and summary are required."}
    with session_scope() as session:
        return feedback_repository.report_feedback(
            session,
            category=category.strip(),
            summary=summary.strip(),
            run_id=run_id,
            case_id=case_id,
            evidence=evidence or [],
            blocking=blocking,
            proposed_contract=proposed_contract,
            details=details,
        )


def capability_problem(
    *,
    category: str,
    goal: str,
    attempt: str,
    run_id: str | None,
    case_id: str | None,
    tool_name: str = "",
    error: str = "",
    evidence: list[str] | None = None,
    proposed_contract: str = "",
    blocking: bool = True,
) -> dict:
    return report_feedback(
        category,
        attempt,
        run_id=run_id,
        case_id=case_id,
        evidence=evidence,
        blocking=blocking,
        proposed_contract=proposed_contract,
        details={"goal": goal, "tool_name": tool_name, "error": error},
    )


def runner_problem(
    code: str,
    message: str,
    recovery: str,
    *,
    run_id: str | None,
    case_id: str | None,
    raw: str,
    details: dict | None = None,
) -> dict:
    return report_feedback(
        code,
        f"{message} {recovery}",
        run_id=run_id,
        case_id=case_id,
        evidence=[raw],
        blocking=True,
        proposed_contract=recovery,
        details=details,
    )


def list_feedback(status: str | None = "open", *, run_id: str | None = None) -> list[dict]:
    with Session(engine()) as session:
        return feedback_repository.list_feedback(session, status=status, run_id=run_id)


def resolve_feedback(feedback_id: int, resolution: str) -> dict:
    if not resolution.strip():
        return {"ok": False, "error": "taxonomy_feedback_resolution_required"}
    with session_scope() as session:
        return feedback_repository.resolve_feedback(session, feedback_id, resolution.strip())


def resolve_recovered(feedback_ids: list[int], resolution: str) -> None:
    for feedback_id in dict.fromkeys(feedback_ids):
        resolve_feedback(feedback_id, resolution)
