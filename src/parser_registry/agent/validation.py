from parser_registry.domain.models import ParserResponse
from parser_registry.engine import dispatch, execute_parser
from parser_registry.storage import feedback as feedback_repository, releases
from parser_registry.storage.db import session_scope


def problem(error: str, message: str, recovery: str, details: dict | None = None) -> dict:
    return {
        "error": error,
        "message": message,
        "recovery": recovery,
        "details": details or {},
    }


def check_response(response: ParserResponse, raw: str) -> dict | None:
    if not response.log_description.strip():
        return problem(
            "missing_log_description",
            "Response должен содержать описание самой RAW, а не только решение.",
            "Заполни log_description: формат и наблюдаемые признаки RAW без догадок.",
        )
    if response.decision in {"extend", "new_branch"} and response.research_report is None:
        return problem(
            "missing_research_report",
            "Изменение parser требует ResearchReport с интерпретацией RAW и output contract.",
            "Добавь research_report без executable parser JSON и повтори проверку.",
        )
    if response.decision == "unknown":
        with session_scope() as session:
            open_feedback = feedback_repository.list_feedback(session, "open")
        if any(item["blocking"] and raw in item["evidence"] for item in open_feedback):
            return None
        return problem(
            "missing_unknown_feedback",
            "Unknown требует open blocking Feedback с этой RAW и причиной.",
            "Вызови feedback(action=report, blocking=true, evidence=[RAW]).",
        )
    with session_scope() as session:
        snapshot = releases.load_active(session)
    parser = next((item for item in snapshot.parsers if item.parser_id == response.parser_id), None)
    if parser is None:
        return problem(
            "parser_not_found",
            "Response.parser_id отсутствует в active release.",
            "Опубликуй draft и используй стабильный parser_id из active release.",
        )
    if response.research_report is not None and response.research_report.record_schema != parser.record_schema:
        return problem(
            "research_schema_mismatch",
            "ResearchReport.record_schema отличается от executable ParserDefinition.record_schema.",
            "Синхронизируй output contract; не создавай второй вариант схемы.",
        )
    result = execute_parser(snapshot, parser, raw)
    if not result["ok"]:
        return problem(
            "parser_execution_failed",
            "Сохранённый parser не разобрал RAW.",
            "Исправь draft и повтори validate/publish.",
            {"error": result["error"], "failed_stage": result["failed_stage"], "failed_layer": result.get("failed_layer")},
        )
    selected = dispatch(snapshot, raw)
    if selected["status"] != "covered" or selected.get("parser_id") != parser.parser_id:
        return problem(
            "ambiguous_parser_selection",
            "RAW не выбирает этот parser однозначно.",
            "Раздели applicability или измени grammar; нельзя выбирать первый match.",
            {"status": selected["status"]},
        )
    return None
