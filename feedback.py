import registry_storage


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
    return registry_storage.report_feedback(category, summary, evidence, blocking=True)


def resolve_recovered(feedback_ids: list[int], resolution: str) -> None:
    for feedback_id in dict.fromkeys(feedback_ids):
        registry_storage.resolve_feedback(feedback_id, resolution)
