import json

from parser_registry.storage import feedback as feedback_repository
from parser_registry.storage.db import session_scope


CAPABILITY_CATEGORIES = {
    "missing_tool",
    "overbroad_tool",
    "unclear_tool_contract",
    "missing_context",
    "missing_evidence",
    "unsupported_transform",
    "validation_loop",
}


def _report(
    category: str,
    summary: str,
    evidence: list[str] | None,
    *,
    blocking: bool,
    agent: str,
    target_agent: str = "",
    proposed_contract: str = "",
    details: dict | None = None,
) -> dict:
    with session_scope() as session:
        return feedback_repository.report_feedback(
            session,
            category,
            summary,
            evidence,
            blocking,
            agent,
            target_agent,
            proposed_contract,
            details,
        )


def capability_problem(
    category: str,
    goal: str,
    attempt: str,
    tool_name: str = "",
    error: str = "",
    evidence: list[str] | None = None,
    proposed_contract: str = "",
    blocking: bool = True,
) -> dict:
    details = {
        "source": "normalization",
        "agent": "normalization",
        "goal": goal,
        "attempt": attempt,
        "tool_name": tool_name,
        "error": error,
        "proposed_contract": proposed_contract,
    }
    summary = f"[normalization] {goal}. {attempt}"
    if proposed_contract:
        summary += f" Минимальный следующий контракт: {proposed_contract}"
    return _report(
        category,
        summary,
        [json.dumps(details, ensure_ascii=False, sort_keys=True), *(evidence or [])],
        blocking=blocking,
        agent="normalization",
        proposed_contract=proposed_contract,
        details=details,
    )


def normalization_to_parser(
    category: str,
    parser_id: str,
    summary: str,
    evidence: list[str],
    proposed_contract: str,
    blocking: bool = False,
    details: dict | None = None,
) -> dict:
    return _report(
        category,
        summary,
        evidence,
        blocking=blocking,
        agent="normalization",
        target_agent="parser",
        proposed_contract=proposed_contract,
        details={"parser_id": parser_id, **(details or {})},
    )


def runner_problem(
    agent: str,
    category: str,
    message: str,
    recovery: str | None = None,
    evidence: list[str] | None = None,
    details: object = None,
    **references,
) -> dict:
    summary = message if recovery is None else f"{message} {recovery}"
    return _report(
        category,
        summary,
        evidence,
        blocking=True,
        agent=agent,
        proposed_contract=recovery or "",
        details={"references": references, "details": details},
    )


def resolve_recovered(feedback_ids: list[int], resolution: str) -> None:
    with session_scope() as session:
        for feedback_id in dict.fromkeys(feedback_ids):
            feedback_repository.resolve_feedback(session, feedback_id, resolution)
