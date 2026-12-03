from typing import Literal

from langchain_core.tools import tool

import registry_storage
from registry_runtime import (
    build_snapshot,
    dispatch,
    execute_grok,
    execute_parser,
    validate_snapshot,
)
from registry_schemas import Atom, Composite, ParserDefinition
from registry_schemas import Literal as LiteralComponent
from registry_semantic import search as semantic_search


@tool
def inspect(raw: str) -> dict:
    """Показывает выбор parser для RAW и компактную библиотеку доступных кирпичиков."""
    snapshot = registry_storage.load_active()
    result = dispatch(snapshot, raw)
    response = {
        "release": snapshot.version,
        "status": result["status"],
        "parser_id": result.get("parser_id"),
        "captures": result.get("result", {}).get("captures", {}),
        "error": result.get("error"),
        "parsers": [{
            "parser_id": parser.parser_id,
            "family": parser.family,
            "applicability": [condition.model_dump(mode="json") for condition in parser.applicability],
            "required_fields": parser.required_fields,
            "description": parser.description,
            "record_schema": [field.model_dump(mode="json") for field in parser.record_schema],
            "layers": [layer.model_dump(mode="json") for layer in parser.layers],
            "stages": [{
                "kind": stage.kind,
                "composite": stage.composite,
                "codec": stage.codec,
                "source": stage.source,
            } for stage in parser.stages],
        } for parser in snapshot.parsers],
        "literals": [{
            "name": item.name,
            "values": item.values,
            "description": item.description,
        } for item in snapshot.literals],
        "atoms": [item.name for item in snapshot.atoms],
        "composites": [item.name for item in snapshot.composites],
        "composite_patterns": {item.name: item.pattern for item in snapshot.composites},
        "family_descriptions": snapshot.family_descriptions,
    }
    if result["status"] != "covered":
        response["semantic_search"] = semantic_search(snapshot, raw, limit=6)
    if result["status"] == "ambiguous":
        response["matches"] = [item["parser_id"] for item in result["matches"]]
    if result["status"] == "unknown" and result.get("diagnosis"):
        diagnosis = result["diagnosis"]
        response["diagnosis"] = {
            "parser_id": diagnosis["parser_id"],
            "failed_stage": diagnosis["failed_stage"],
            "error": diagnosis["error"],
            "captures": diagnosis["captures"],
            "residual": diagnosis["residual"],
        }
    return response


@tool
def execute(
    raw: str,
    parser_id: str | None = None,
    draft_id: str | None = None,
    grok_name: str | None = None,
) -> dict:
    """Исполняет atom/composite или parser из active release/draft по стабильным именам."""
    if draft_id is not None:
        draft = registry_storage.get_draft(draft_id)
        if draft is None:
            return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        snapshot = draft["snapshot"]
    else:
        snapshot = registry_storage.load_active()
    if grok_name is not None:
        return execute_grok(snapshot, grok_name, raw)
    if parser_id is None:
        return dispatch(snapshot, raw)
    parser = next((item for item in snapshot.parsers if item.parser_id == parser_id), None)
    if parser is None:
        return {"ok": False, "error": "parser_not_found", "parser_id": parser_id}
    return execute_parser(snapshot, parser, raw)


@tool
def save_draft(
    atoms: list[Atom] = [],
    composites: list[Composite] = [],
    parsers: list[ParserDefinition] = [],
    draft_id: str | None = None,
    family_descriptions: dict[str, str] | None = None,
    literals: list[LiteralComponent] = [],
) -> dict:
    """Меняет только переданные кирпичики и пересобирает зависимости в новый draft."""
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
def validate_draft(draft_id: str) -> dict:
    """Проверяет atom examples, parser Evidence и глобальную однозначность."""
    draft = registry_storage.get_draft(draft_id)
    if draft is None:
        return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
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
    evidence: list[str] = [],
    blocking: bool = False,
    feedback_id: int | None = None,
    resolution: str = "",
) -> dict:
    """Сообщает об ограничении, показывает открытые записи или закрывает устранённую проблему."""
    if action == "report":
        if not category or not summary:
            return {"ok": False, "error": "category_and_summary_required"}
        return registry_storage.report_feedback(category, summary, evidence, blocking)
    if action == "list":
        return {"ok": True, "feedback": registry_storage.list_feedback("open")}
    if feedback_id is None or not resolution:
        return {"ok": False, "error": "feedback_id_and_resolution_required"}
    return registry_storage.resolve_feedback(feedback_id, resolution)


REGISTRY_TOOLS = [inspect, execute, save_draft, validate_draft, publish_draft, feedback]
