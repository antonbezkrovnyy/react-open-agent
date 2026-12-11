import json
import time

from parser_registry.engine.matchers.atoms import search_pattern

from parser_registry.domain.models import RegistrySnapshot
from parser_registry.engine import definitions, dispatch
from parser_registry.services.semantic import lexical_score, search as semantic_search, search_many as semantic_search_many

from .workbench_components import component_items, component_usage
from .workbench_preview import (
    candidate_snapshot as candidate_snapshot,
    component_input as component_input,
    decoded_input,
    preview as preview,
    preview_model as preview_model,
)
from .workbench_suggestions import next_components as next_components


def search_components(snapshot: RegistrySnapshot, query: str, mode: str = "hybrid", limit: int = 12) -> dict:
    query = query.strip()
    if not query:
        return {"mode": mode, "items": []}
    usage = component_usage(snapshot)
    semantic = semantic_search(snapshot, query, limit=max(20, limit), kinds={"literal", "atom", "composite"}) if mode in {"semantic", "hybrid"} else {"candidates": [], "mode": "exact"}
    semantic_scores = {(item["kind"], item["id"]): item["score"] for item in semantic["candidates"]} if semantic.get("mode") == "semantic" else {}
    items = []
    for kind, components in (("literal", snapshot.literals), ("atom", snapshot.atoms), ("composite", snapshot.composites)):
        for component in components:
            text = json.dumps(component.model_dump(mode="json"), ensure_ascii=False).lower()
            exact = 0.0
            if query.lower() == component.name.lower():
                exact = 1.0
            elif query.lower() in component.name.lower():
                exact = 0.95
            elif query.lower() in text:
                exact = 0.75
            else:
                exact = lexical_score(query, text, component.name)
            semantic_score = semantic_scores.get((kind, component.name))
            if mode == "exact" and exact <= 0:
                continue
            if mode == "semantic" and semantic_score is None:
                continue
            score = max(exact, semantic_score if semantic_score is not None else float("-inf"))
            if mode == "hybrid" and exact <= 0 and semantic_score is None:
                continue
            component_data = component_items(snapshot, component.name, kind)
            if component_data is None:
                continue
            items.append({
                **component_data,
                "score": round(score, 6),
                "exact_score": round(exact, 6),
                "semantic_score": semantic_score,
                "match": "exact" if exact > 0 and semantic_score is None else "semantic" if exact <= 0 else "hybrid",
                "composites_count": len(usage[component.name]["composites"]),
                "parsers_count": len(usage[component.name]["parsers"]),
                "composite_ids": sorted(usage[component.name]["composites"]),
                "parser_ids": sorted(usage[component.name]["parsers"]),
            })
    items.sort(key=lambda item: (-item["score"], item["name"]))
    return {"mode": mode, "provider_mode": semantic.get("mode"), "items": items[:limit]}

def probe_components(snapshot: RegistrySnapshot, raw: str, limit: int = 30, deadline_seconds: float = 3.0) -> dict:
    if not raw:
        return {"items": [], "complete": True, "errors": []}
    started = time.monotonic()
    matches = []
    errors = []
    processed = 0
    for component in snapshot.composites:
        processed += 1
        remaining = deadline_seconds - (time.monotonic() - started)
        if remaining <= 0:
            break
        result = search_pattern(component.name, raw, definitions(snapshot), min(0.3, remaining))
        if result.get("ok"):
            matches.append({
                "name": component.name,
                "kind": "composite",
                "description": component.description,
                "syntax": component.syntax,
                "matched": result["matched"],
                "span": result["span"],
                "captures": result["captures"],
                "alternatives": result.get("alternatives", 1),
            })
        elif result.get("error") not in {"no_match", "composite_mismatch"}:
            errors.append({"name": component.name, "error": result.get("error")})
    useful = [item for item in matches if not any(
        other is not item
        and other["span"][0] <= item["span"][0]
        and other["span"][1] >= item["span"][1]
        and other["span"][1] - other["span"][0] > item["span"][1] - item["span"][0]
        for other in matches
    )]
    useful.sort(key=lambda item: (-(item["span"][1] - item["span"][0]), item["span"][0], item["name"]))
    return {
        "items": useful[:limit],
        "complete": processed == len(snapshot.composites),
        "errors": errors,
    }

def analyze(snapshot: RegistrySnapshot, raw: str, codec: str | None = None, path: str = "/message") -> dict:
    input_value = raw
    if codec:
        decoded, input_error = decoded_input(raw, codec, {}, path)
        if input_error is not None or decoded is None:
            return {
                "status": "unknown",
                "parser_id": None,
                "input": raw,
                "input_error": (input_error or {"error": "decoded_input_is_empty"})["error"],
                "families": [],
                "parsers": [],
                "components": [],
                "other_components": [],
                "probe_complete": True,
                "recommendation": "Исправьте codec или путь к строке перед анализом.",
            }
        input_value = decoded
    dispatch_result = dispatch(snapshot, input_value)
    semantic = semantic_search_many(snapshot, input_value, [{"limit": 5, "kinds": {"family"}}, {"limit": 6, "kinds": {"parser"}}])
    family_search = semantic["results"][0]
    parser_search = semantic["results"][1]
    parser_map = {item.parser_id: item for item in snapshot.parsers}
    families = [{
        "name": item["id"],
        "description": snapshot.family_descriptions.get(item["id"], ""),
        "score": item["score"],
        "parsers_count": sum(parser.family == item["id"] for parser in snapshot.parsers),
    } for item in family_search["candidates"]]
    parsers = [{
        "parser_id": item["id"],
        "family": parser_map[item["id"]].family,
        "description": parser_map[item["id"]].description,
        "score": item["score"],
    } for item in parser_search["candidates"] if item["id"] in parser_map]
    probes = probe_components(snapshot, input_value)
    usage = component_usage(snapshot)
    preferred_parsers = {item["parser_id"] for item in parsers[:3]}
    probed_items = [{
        **item,
        "related_parser_ids": sorted(usage.get(item["name"], {}).get("parsers", set()).intersection(preferred_parsers)),
    } for item in probes["items"]]
    related = [item for item in probed_items if item["related_parser_ids"]]
    other = [item for item in probed_items if not item["related_parser_ids"]]
    if dispatch_result["status"] == "covered":
        recommendation = f"Уже подходит {dispatch_result.get('parser_id')}: новую ветку создавать не нужно."
    elif probes["items"]:
        recommendation = "Сначала переиспользуйте найденные композиты, затем проверьте, нужна ли новая parser-ветка."
    else:
        recommendation = "Совпадений с композитами не найдено; вероятно, потребуется новая grammar или ветка."
    return {
        "status": dispatch_result["status"],
        "parser_id": dispatch_result.get("parser_id"),
        "input": input_value,
        "families": families,
        "parsers": parsers,
        "components": related if related else probed_items,
        "other_components": other if related else [],
        "probe_complete": probes["complete"],
        "recommendation": recommendation,
    }
