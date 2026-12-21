from parser_agent.domain.models import CaseForm, ParserResponse
from parser_agent.engine import dispatch, execute_parser
from parser_agent.services import runtime
from parser_agent.services.coordinated import validate_coordinated_parser_scope


def schema_drift(report_schema: list, parser_schema: list) -> dict:
    """Расхождение output contract по именам полей: ретрай становится точечным,
    а не вслепую — модель чинит конкретные поля через report_record_schema."""
    report = {field.name: field.model_dump(mode="json") for field in report_schema}
    parser = {field.name: field.model_dump(mode="json") for field in parser_schema}
    return {
        "missing": sorted(parser.keys() - report.keys()),
        "extra": sorted(report.keys() - parser.keys()),
        "conflicting": sorted(name for name in report.keys() & parser.keys() if report[name] != parser[name]),
    }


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
        open_feedback = runtime.list_feedback("open", agent="parser")
        if any(item["blocking"] and raw in item["evidence"] for item in open_feedback):
            return None
        return problem(
            "missing_unknown_feedback",
            "Unknown требует open blocking Feedback с этой RAW и причиной.",
            "Вызови feedback(action=report, blocking=true, evidence=[RAW]).",
        )
    snapshot = runtime.load_active()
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
            "Синхронизируй output contract через set_case(report_record_schema=...), чиня поля из details; "
            "отчёт целиком не пересылай; не создавай второй вариант схемы.",
            schema_drift(response.research_report.record_schema, parser.record_schema),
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


def check_coordinated_extraction(form: CaseForm, response: ParserResponse, raw: str) -> dict | None:
    """Coordinated-only parser scope gate; ordinary cases never reach this path."""
    if form.coordinated_extraction is None:
        return problem(
            "coordinated_extraction_required",
            "Coordinated case не содержит extraction payload.",
            "Передай coordinated_extraction через set_case и повтори submit.",
        )
    payload = form.coordinated_extraction
    declared = {item.path: item for item in payload.captures}
    expected = {
        "cef.cef_version",
        "cef.device_vendor",
        "cef.device_product",
        "cef.device_version",
        "cef.signature_id",
        "cef.name",
        "cef.severity",
    }
    missing = sorted(expected - set(declared))
    not_required = sorted(path for path in expected - {"cef.severity"} if path in declared and not declared[path].required)
    if missing or not_required:
        return problem(
            "coordinated_header_capture_required",
            f"Coordinated CEF header schema incomplete: missing={missing}, not_required={not_required}",
            "Объяви все CEF header captures; cef_version/device_vendor/device_product/device_version/"
            "signature_id/name имеют required=true, severity объявлен с фактической required-семантикой.",
            {"missing": missing, "not_required": not_required},
        )
    if response.parser_id is None:
        return problem(
            "coordinated_parser_required",
            "Coordinated submit требует parser из active release; unknown не имеет parser scope.",
            "Опубликуй parser через существующий validate/publish путь и повтори submit.",
        )
    snapshot = runtime.load_active()
    parser = next((item for item in snapshot.parsers if item.parser_id == response.parser_id), None)
    if parser is None:
        return problem(
            "coordinated_parser_required",
            "Coordinated submit требует parser из active release.",
            "Опубликуй parser через существующий validate/publish путь и повтори submit.",
        )
    checked = validate_coordinated_parser_scope(form.coordinated_extraction, snapshot, parser, raw)
    if not checked["ok"]:
        return problem(
            checked["error"],
            checked["message"],
            "Исправь coordinated payload или parser, затем повтори release validation/publish и submit.",
            checked["details"],
        )
    return None
