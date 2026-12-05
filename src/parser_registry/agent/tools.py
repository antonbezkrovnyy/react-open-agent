from typing import Literal

from langchain_core.tools import tool

import registry_storage
from parser_registry.engine import (
    build_snapshot,
    dispatch,
    execute_grok,
    execute_observation,
    execute_parser,
    validate_components,
    validate_snapshot,
)
from parser_registry.domain.models import Atom, Composite, ParserDefinition
from parser_registry.domain.models import Literal as LiteralComponent
from parser_registry.domain.tool_results import (
    ExecuteResult,
    FeedbackResult,
    InspectResult,
    PublishResult,
    SaveDraftResult,
    ValidateResult,
    WebSearchResult,
)
from parser_registry.services.semantic import search as semantic_search
from parser_registry.services.websearch import searxng_search


@tool
def web_search(query: str, limit: int = 5) -> dict:
    """Ищет документацию через SearXNG по обезличенным vendor/message/field identifiers, не по RAW."""
    return searxng_search(query, limit)


@tool
def inspect(raw: str, component_name: str | None = None) -> dict:
    """Показывает компактный dispatch или полный component по его стабильному имени."""
    snapshot = registry_storage.load_active()
    result = dispatch(snapshot, raw)
    response = {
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
    response["composites"] = [item.name for item in snapshot.composites]
    response["composite_patterns"] = {item.name: item.pattern for item in snapshot.composites}
    response["family_descriptions"] = snapshot.family_descriptions
    if result["status"] != "covered":
        response["semantic_search"] = semantic_search(snapshot, raw, limit=6, kinds={"parser"})
    if result["status"] == "ambiguous":
        response["matches"] = [item["parser_id"] for item in result["matches"]]
    if result["status"] == "unknown" and result.get("diagnosis"):
        diagnosis = result["diagnosis"]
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


@tool
def execute(
    raw: str,
    parser_id: str | None = None,
    draft_id: str | None = None,
    component_name: str | None = None,
) -> dict:
    """Исполняет literal/atom/composite или parser из active release/draft."""
    if draft_id is not None:
        draft = registry_storage.get_draft(draft_id)
        if draft is None:
            return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        snapshot = draft["snapshot"]
    else:
        snapshot = registry_storage.load_active()
    if component_name is not None:
        return execute_grok(snapshot, component_name, raw)
    if parser_id is None:
        return execute_observation(snapshot, raw)
    parser = next((item for item in snapshot.parsers if item.parser_id == parser_id), None)
    if parser is None:
        return {"ok": False, "error": "parser_not_found", "parser_id": parser_id}
    return execute_parser(snapshot, parser, raw)


@tool
def save_draft(
    atoms: list[Atom] | None = None,
    composites: list[Composite] | None = None,
    parsers: list[ParserDefinition] | None = None,
    draft_id: str | None = None,
    family_descriptions: dict[str, str] | None = None,
    literals: list[LiteralComponent] | None = None,
) -> dict:
    """Меняет только переданные кирпичики и пересобирает зависимости в новый draft."""
    atoms = atoms or []
    composites = composites or []
    parsers = parsers or []
    literals = literals or []
    if draft_id is not None:
        draft = registry_storage.get_draft(draft_id)
        if draft is None:
            return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        if draft["status"] == "published":
            return {"ok": False, "error": "published_draft_is_immutable", "draft_id": draft_id}
        base = draft["snapshot"]
    else:
        base = registry_storage.load_active()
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
        return {"ok": False, "error": "invalid_draft", "message": str(error)}
    base_release = draft["base_release"] if draft_id is not None else None
    return registry_storage.save_draft(snapshot, base_release=base_release)


@tool
def validate_draft(draft_id: str, scope: Literal["components", "release"] = "release") -> dict:
    """Проверяет components отдельно или весь release без необходимости создавать probe parsers."""
    draft = registry_storage.get_draft(draft_id)
    if draft is None:
        return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
    if scope == "components":
        return validate_components(draft["snapshot"])
    return validate_snapshot(draft["snapshot"])


@tool
def publish_draft(draft_id: str) -> dict:
    """Публикует весь проверенный Registry как один следующий release."""
    return registry_storage.publish_draft(draft_id)


@tool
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
    """Сообщает об ограничении, показывает открытые записи или закрывает устранённую проблему."""
    if action == "report":
        if not category or not summary:
            return {"ok": False, "error": "category_and_summary_required"}
        return registry_storage.report_feedback(
            category,
            summary,
            evidence,
            blocking,
            agent="parser",
            proposed_contract=proposed_contract,
            details=details,
        )
    if action == "list":
        return {"ok": True, "feedback": registry_storage.list_feedback("open", agent="parser", inbox=True)}
    if feedback_id is None or not resolution:
        return {"ok": False, "error": "feedback_id_and_resolution_required"}
    return registry_storage.resolve_feedback(feedback_id, resolution)


REGISTRY_TOOLS = [inspect, web_search, execute, save_draft, validate_draft, publish_draft, feedback]

TOOL_RESULT_MODELS = {
    "inspect": InspectResult,
    "web_search": WebSearchResult,
    "execute": ExecuteResult,
    "save_draft": SaveDraftResult,
    "validate_draft": ValidateResult,
    "publish_draft": PublishResult,
    "feedback": FeedbackResult,
}

for registry_tool in REGISTRY_TOOLS:
    result_model = TOOL_RESULT_MODELS[registry_tool.name]
    original = registry_tool.func

    def typed_result(*args, _original=original, _model=result_model, **kwargs):
        return _model.model_validate(_original(*args, **kwargs)).model_dump(mode="json")

    registry_tool.func = typed_result
