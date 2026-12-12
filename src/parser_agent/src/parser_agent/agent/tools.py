import functools
import json
import re
from typing import Annotated, Literal

from langchain_core.tools import StructuredTool
from pydantic import Field, ValidationError

from parser_agent.domain import ERROR_CATALOG, CaseForm, ParserResponse, ResearchReport, explain_error
from parser_agent.services import runtime
from parser_agent.engine import (
    build_snapshot,
    dispatch,
    execute_component,
    execute_observation,
    execute_parser,
    validate_components,
    validate_snapshot,
)
from parser_agent.domain.models import Atom, Composite, FieldSpec, ParserDefinition
from parser_agent.domain.models import Literal as LiteralComponent
from parser_agent.domain.models.tool_results import ToolResult
from parser_agent.services.semantic import search as semantic_search
from parser_agent.services.websearch import searxng_search

from .validation import check_response

# Код — не проза: сообщение ValueError движка попадает в `error` только если это
# код из каталога (с суффиксом динамических кодов), иначе остаётся invalid_draft.
ENGINE_CODE = re.compile(r"[a-z][a-z0-9_]*(?::[A-Za-z0-9_.:%=/-]+)?")


def engine_error_code(message: str) -> str | None:
    message = message.strip()
    if not ENGINE_CODE.fullmatch(message):
        return None
    if message in ERROR_CATALOG:
        return message
    spec = next(
        (item for item in ERROR_CATALOG.values()
         if item.dynamic and (message == item.code or message.startswith(f"{item.code}:"))),
        None,
    )
    return spec.code if spec is not None else None


class RegistryTool(StructuredTool):
    """Инструмент агента: мутируемость — поле инструмента, а не множество имён в цикле."""

    mutates: bool = False


def registry_tool(*, mutates: bool = False):
    """Тул агента: результат пропускается через ToolResult, мутируемость — метаданные.

    functools.wraps сохраняет сигнатуру и docstring для схемы аргументов LangChain;
    `mutates` читает guard цикла (`loop._guard_repeated_failure`).
    """

    def decorator(func):
        @functools.wraps(func)
        def typed_result(*args, **kwargs):
            return ToolResult.model_validate(func(*args, **kwargs)).model_dump(mode="json")

        return RegistryTool.from_function(typed_result, mutates=mutates)

    return decorator


@registry_tool()
def inspect(raw: str, component_name: str | None = None) -> dict:
    """Показывает компактный dispatch или полный component по его стабильному имени.

    Args:
        raw: RAW-строка для dispatch по active release.
        component_name: стабильное имя component; без него — обзор release.
    """
    snapshot = runtime.load_active()
    result = dispatch(snapshot, raw)
    response = {
        "ok": result["status"] == "covered",
        "release": snapshot.version,
        "status": result["status"],
        "parser_id": result.get("parser_id"),
        "captures": result.get("result", {}).get("captures", {}),
        "error": result.get("error"),
    }
    if component_name is not None:
        components = [
            *[("parser", item.parser_id, item) for item in snapshot.parsers],
            *[("literal", item.name, item) for item in snapshot.literals],
            *[("atom", item.name, item) for item in snapshot.atoms],
            *[("composite", item.name, item) for item in snapshot.composites],
        ]
        component = next((item for item in components if item[1] == component_name), None)
        if component is None:
            response["ok"] = False
            response["error"] = "component_not_found"
            response["component_name"] = component_name
            return response
        kind, _, item = component
        response["component_kind"] = kind
        response["component"] = item.model_dump(mode="json")
        return response
    response["parsers"] = [{
        "parser_id": parser.parser_id,
        "family": parser.family,
        "applicability": [condition.model_dump(mode="json") for condition in parser.applicability],
        "required_fields": parser.required_fields,
        "description": parser.description,
        "layers": [layer.model_dump(mode="json") for layer in parser.layers],
    } for parser in snapshot.parsers]
    response["literals"] = [{
        "name": item.name,
        "values": item.values,
        "description": item.description,
    } for item in snapshot.literals]
    response["atoms"] = [item.name for item in snapshot.atoms]
    response["atom_patterns"] = {item.name: item.pattern for item in snapshot.atoms}
    response["composites"] = [item.name for item in snapshot.composites]
    response["composite_patterns"] = {item.name: item.pattern for item in snapshot.composites}
    response["family_descriptions"] = snapshot.family_descriptions
    if result["status"] != "covered":
        response["semantic_search"] = semantic_search(snapshot, raw, limit=6, kinds={"parser"})
    if result["status"] == "ambiguous":
        response["matches"] = [item["parser_id"] for item in result.get("matches", [])]
    diagnosis = result.get("diagnosis")
    if result["status"] == "unknown" and diagnosis:
        response["diagnosis"] = {
            "parser_id": diagnosis["parser_id"],
            "failed_stage": diagnosis["failed_stage"],
            "failed_layer": diagnosis.get("failed_layer"),
            "error": diagnosis["error"],
            "captures": diagnosis["captures"],
            "residual": diagnosis["residual"],
            "failing_path": diagnosis.get("failing_path"),
            "trace": diagnosis.get("trace", []),
        }
        parser = next((item for item in snapshot.parsers if item.parser_id == diagnosis["parser_id"]), None)
        if parser is not None:
            response["diagnosis"]["parser"] = parser.model_dump(mode="json")
        if diagnosis.get("failing_path"):
            response["diagnosis"]["recovery"] = "Измени последний failing component или добавь нужную ветку, не повторяй неизменённый execute"
    return response


@registry_tool()
def web_search(query: str, limit: int = 5) -> dict:
    """Ищет документацию через SearXNG по обезличенным vendor/message/field identifiers, не по RAW.

    Args:
        query: короткие идентификаторы формата (message ID, product, field names);
            без RAW, IP, hostname, username и наблюдаемых значений.
        limit: число результатов, от 1 до 10.
    """
    return searxng_search(query, limit)


@registry_tool()
def execute(
    raw: str,
    parser_id: str | None = None,
    draft_id: str | None = None,
    component_name: str | None = None,
) -> dict:
    """Исполняет literal/atom/composite или parser из active release/draft.

    Выбор: component_name — component (приоритет над parser_id), иначе parser_id —
    parser, иначе observation-разбор. draft_id выбирает источник снапшота и
    совместим с component_name и parser_id.

    Args:
        raw: строка для разбора.
        parser_id: стабильный id parser из выбранного release/draft.
        draft_id: черновик вместо active release.
        component_name: стабильное имя literal/atom/composite.
    """
    if draft_id is not None:
        draft = runtime.get_draft(draft_id)
        if draft is None:
            return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        snapshot = draft["snapshot"]
    else:
        snapshot = runtime.load_active()
    if component_name is not None:
        return execute_component(snapshot, component_name, raw)
    if parser_id is None:
        return execute_observation(snapshot, raw)
    parser = next((item for item in snapshot.parsers if item.parser_id == parser_id), None)
    if parser is None:
        return {"ok": False, "error": "parser_not_found", "parser_id": parser_id}
    return {**execute_parser(snapshot, parser, raw)}


@registry_tool(mutates=True)
def save_draft(
    atoms: list[Atom] | None = None,
    composites: list[Composite] | None = None,
    parsers: list[ParserDefinition] | None = None,
    draft_id: str | None = None,
    family_descriptions: dict[str, str] | None = None,
    literals: list[LiteralComponent] | None = None,
    case_id: str | None = None,
) -> dict:
    """Меняет только переданные кирпичики и пересобирает зависимости в новый draft.

    draft_id — content-hash: повторный save_draft с тем же содержимым возвращает
    тот же draft. Без draft_id черновик создаётся от active release; для
    продолжения передавай draft_id из предыдущего ответа.
    В EvidenceCase достаточно raw с пустым expected — движок допишет захваты
    прогоном. Одним вызовом меняй минимальную связку (кирпичи либо один parser),
    parser — отдельным вызовом после его кирпичей.

    Args:
        atoms: атомы для добавления/замены.
        composites: композиты для добавления/замены.
        parsers: парсеры для добавления/замены.
        draft_id: продолжение существующего черновика.
        family_descriptions: описания Family для semantic index.
        literals: литералы для добавления/замены.
        case_id: наблюдение, к которому привязывается черновик.
    """
    atoms = atoms or []
    composites = composites or []
    parsers = parsers or []
    literals = literals or []
    if draft_id is not None:
        draft = runtime.get_draft(draft_id)
        if draft is None:
            return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        if draft["status"] == "published":
            return {"ok": False, "error": "published_draft_is_immutable", "draft_id": draft_id}
        base = draft["snapshot"]
    else:
        base = runtime.load_active()
    try:
        snapshot = build_snapshot(
            base,
            atoms=atoms,
            composites=composites,
            parsers=parsers,
            family_descriptions=family_descriptions,
            literals=literals,
        )
    except ValueError as error:
        code = engine_error_code(str(error)) or "invalid_draft"
        return {"ok": False, "error": code, "message": str(error)}
    base_release = draft["base_release"] if draft_id is not None else None
    saved = runtime.save_draft(snapshot, base_release=base_release)
    if case_id is not None and saved.get("ok"):
        attached = runtime.attach_case_draft(case_id, saved["draft_id"])
        saved["case_attached"] = bool(attached.get("ok"))
    return saved


@registry_tool()
def validate_draft(draft_id: str, scope: Literal["components", "release"] = "release") -> dict:
    """Проверяет components отдельно или весь release без необходимости создавать probe parsers.

    Args:
        draft_id: черновик из save_draft.
        scope: components — только кирпичики; release — весь реестр с evidence.
    """
    draft = runtime.get_draft(draft_id)
    if draft is None:
        return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
    if scope == "components":
        return {**validate_components(draft["snapshot"]), "draft_id": draft_id}
    return {**validate_snapshot(draft["snapshot"]), "draft_id": draft_id}


@registry_tool(mutates=True)
def publish_draft(draft_id: str) -> dict:
    """Публикует весь проверенный Registry как один следующий release.

    Args:
        draft_id: черновик, прошедший validate_draft(scope='release').
    """
    return runtime.publish_draft(draft_id)


@registry_tool()
def feedback(
    action: Literal["report", "list", "resolve"],
    category: str = "",
    summary: str = "",
    evidence: list[str] | None = None,
    blocking: bool = False,
    feedback_id: int | None = None,
    resolution: str = "",
    proposed_contract: str = "",
    details: dict | None = None,
) -> dict:
    """Сообщает об ограничении, показывает открытые записи или закрывает устранённую проблему.

    Args:
        action: report — сообщить; list — открытые записи; resolve — закрыть.
        category: стабильная категория проблемы (для report).
        summary: что происходит (для report).
        evidence: строки-доказательства, например RAW (для report).
        blocking: блокирует ли это наблюдение (для report).
        feedback_id: закрываемая запись (для resolve).
        resolution: чем закрыта проблема (для resolve).
        proposed_contract: минимальный следующий контракт (для report).
        details: структурированные обстоятельства (для report).
    """
    if action == "report":
        if not category or not summary:
            return {"ok": False, "error": "category_and_summary_required"}
        return runtime.report_feedback(
            category,
            summary,
            evidence,
            blocking,
            agent="parser",
            proposed_contract=proposed_contract,
            details=details,
        )
    if action == "list":
        runtime.ensure_schema()
        return {"ok": True, "feedback": runtime.list_feedback("open", agent="parser", inbox=True)}
    if feedback_id is None or not resolution:
        return {"ok": False, "error": "feedback_id_and_resolution_required"}
    return runtime.resolve_feedback(feedback_id, resolution)


@registry_tool()
def explain(code: str) -> dict:
    """Объясняет код ошибки из результатов инструментов: смысл и минимальное следующее действие.

    Args:
        code: код из поля error ответа инструмента.
    """
    spec = explain_error(code)
    if spec is None:
        return {"ok": False, "error": "unknown_error_code", "code": code}
    return {"ok": True, "code": spec.code, "meaning": spec.meaning, "recovery": spec.recovery}


@registry_tool(mutates=True)
def set_case(
    case_id: str,
    log_description: str | None = None,
    reason: str | None = None,
    report: ResearchReport | None = None,
    report_record_schema: Annotated[list[FieldSpec] | None, Field(min_length=1)] = None,
) -> dict:
    """Заполняет слоты формы наблюдения; черновик привязывается save_draft(case_id=...).

    Args:
        case_id: форма наблюдения из начала задания.
        log_description: описание наблюдаемой RAW: формат и признаки без догадок.
        reason: обоснование вердикта.
        report: отчёт исследования; обязателен при extend/new_branch.
        report_record_schema: синхронизация output contract без переотправки всего
            отчёта — после research_schema_mismatch правь только схему, details ошибки
            называют расходящиеся поля.
    """
    return runtime.fill_case(
        case_id,
        log_description=log_description,
        reason=reason,
        report=report,
        report_record_schema=report_record_schema,
    )


@registry_tool()
def case_status(case_id: str) -> dict:
    """Показывает состояние формы наблюдения: что заполнено, чего не хватает, какое действие следующее.

    Args:
        case_id: форма наблюдения из начала задания.
    """
    return runtime.case_status(case_id)


@registry_tool(mutates=True)
def submit(case_id: str) -> dict:
    """Собирает и проверяет итоговый ParserResponse из формы; decision и parser_id выводит система.

    Args:
        case_id: заполненная форма наблюдения.
    """
    case = runtime.get_case(case_id)
    if case is None:
        return {"ok": False, "error": "case_not_found", "case_id": case_id}
    if case["status"] == "submitted":
        return {"ok": False, "error": "case_already_submitted", "case_id": case_id}
    status = runtime.case_status(case_id)
    if not status["ok"]:
        return status
    if status["outstanding"]:
        return {
            "ok": False,
            "error": "case_form_incomplete",
            "outstanding": status["outstanding"],
            "next_action": status["next_action"],
            "recovery": ERROR_CATALOG["case_form_incomplete"].recovery,
        }
    form = CaseForm.model_validate(case["form"])
    verdict = status["verdict_preview"]
    try:
        response = ParserResponse(
            decision=verdict["decision"],
            parser_id=verdict["parser_id"],
            log_description=form.log_description or "",
            reason=form.reason or "",
            research_report=form.report,
        )
    except ValidationError as error:
        return {"ok": False, "error": "invalid_response", "invalid_parameters": json.loads(error.json())}
    issue = check_response(response, case["raw"])
    if issue:
        return {"ok": False, "error": issue["error"], "message": issue["message"], "recovery": issue["recovery"], "details": issue["details"]}
    marked = runtime.mark_case_submitted(case_id, response)
    if not marked["ok"]:
        return marked
    return {
        "ok": True,
        "submitted": True,
        "case_id": case_id,
        "decision": response.decision,
        "parser_id": response.parser_id,
        "response": response.model_dump(mode="json"),
    }


REGISTRY_TOOLS = [
    inspect, web_search, execute, save_draft, validate_draft, publish_draft,
    feedback, explain, set_case, case_status, submit,
]

MUTATING_TOOLS = {item.name for item in REGISTRY_TOOLS if getattr(item, "mutates", False)}

# Коды, которые тулы возвращают в поле `error`; boundary-тест сверяет их с
# доменным каталогом (каждый — llm-код с recovery).
TOOL_ERROR_CODES = {
    "component_not_found",
    "draft_not_found",
    "published_draft_is_immutable",
    "invalid_draft",
    "parser_not_found",
    "category_and_summary_required",
    "feedback_id_and_resolution_required",
    "unknown_error_code",
    "empty_query",
    "unsafe_query",
    "invalid_limit",
    "searxng_unavailable",
    "stale_draft",
    "registry_validation_failed",
    "semantic_index_failed",
    "case_not_found",
    "case_already_submitted",
    "case_form_incomplete",
    "report_section_without_report",
}
