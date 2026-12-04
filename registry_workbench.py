import json
import time

import grok
import pipeline
from registry_runtime import build_snapshot, definitions, dispatch, execute_grok, execute_parser, pointer_value
from registry_schemas import Atom, Composite, ParserDefinition, RegistrySnapshot
from registry_schemas import Literal as LiteralComponent
from registry_semantic import lexical_score, search as semantic_search, search_many as semantic_search_many


def preview_model(model, item: dict, raw: str):
    data = {key: value for key, value in dict(item).items() if key in model.model_fields}
    if model in {LiteralComponent, Atom, Composite}:
        if model is LiteralComponent:
            if not data.get("values"):
                data["values"] = [raw or "preview"]
        elif not data.get("positive_examples"):
            data["positive_examples"] = [raw or "preview"]
        if not data.get("negative_examples"):
            data["negative_examples"] = ["preview-negative"]
    if model is ParserDefinition:
        if not data.get("required_fields"):
            layers = [layer if isinstance(layer, dict) else layer.model_dump(mode="json") for layer in data.get("layers", [])]
            codec_layer = next((layer for layer in layers if layer.get("source") == "$raw" and layer.get("kind") == "codec"), None)
            if codec_layer is not None:
                decoded = pipeline.try_parse(codec_layer.get("codec"), raw, codec_layer.get("params", {}))
                data["required_fields"] = list(decoded["fields"]) if decoded["ok"] else ["preview"]
                if decoded["ok"] and not data.get("record_schema"):
                    def field_type(value):
                        if isinstance(value, bool):
                            return "boolean"
                        if isinstance(value, int):
                            return "integer"
                        if isinstance(value, (dict, list)):
                            return "json"
                        return "string"
                    data["record_schema"] = [
                        {"name": name, "source": f"$.{name}", "type": field_type(value)}
                        for name, value in decoded["fields"].items()
                    ]
        if not data.get("evidence"):
            data["evidence"] = [{"raw": raw or "preview", "expected": {}}]
        if not data.get("negative_evidence"):
            data["negative_evidence"] = ["preview-negative"]
    return model.model_validate(data)


def decoded_input(raw: str, codec: str, params: dict, path: str, layer_id: str = "root") -> tuple[str | None, dict | None]:
    decoded = pipeline.try_parse(codec, raw, params)
    if not decoded["ok"]:
        return None, {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": decoded["error"]}
    value, error = pointer_value(decoded["fields"], path)
    if error:
        return None, {"ok": False, "captures": decoded["fields"], "matched": "", "residual": raw, "error": error}
    if not isinstance(value, str):
        return None, {"ok": False, "captures": decoded["fields"], "matched": "", "residual": raw, "error": f"invalid_source_type:{layer_id}:expected_string"}
    return value, None


def component_input(snapshot: RegistrySnapshot, raw: str) -> tuple[str | None, dict | None]:
    for parser in snapshot.parsers:
        codec_layer = next((layer for layer in parser.layers if layer.source == "$raw" and layer.kind == "codec"), None)
        if codec_layer is None:
            continue
        grok_layer = next((layer for layer in parser.layers if layer.kind == "grok" and getattr(layer.source, "layer", None) == codec_layer.id), None)
        if grok_layer is None:
            continue
        return decoded_input(raw, codec_layer.codec, codec_layer.params, grok_layer.source.path, grok_layer.id)
    return raw, None


def preview(snapshot: RegistrySnapshot, definitions_input: dict, raw: str, parser_id: str | None = None, component_name: str | None = None) -> dict:
    candidate = build_snapshot(
        snapshot,
        literals=[preview_model(LiteralComponent, item, raw) for item in definitions_input.get("literals", [])],
        atoms=[preview_model(Atom, item, raw) for item in definitions_input.get("atoms", [])],
        composites=[preview_model(Composite, item, raw) for item in definitions_input.get("composites", [])],
        parsers=[preview_model(ParserDefinition, item, raw) for item in definitions_input.get("parsers", [])],
        family_descriptions=definitions_input.get("family_descriptions"),
    )
    preview_input = raw
    if component_name is not None:
        component_raw, input_error = component_input(candidate, raw)
        preview_input = component_raw if component_raw is not None else raw
        result = input_error if input_error is not None else execute_grok(candidate, component_name, component_raw, mode="prefix")
    elif parser_id is not None:
        parser = next((item for item in candidate.parsers if item.parser_id == parser_id), None)
        result = {"ok": False, "error": "parser_not_found", "parser_id": parser_id} if parser is None else execute_parser(candidate, parser, raw)
    else:
        result = dispatch(candidate, raw)
    trace = result.get("trace") or []
    source_trace = next((item for item in reversed(trace) if item.get("kind") == "grok" and "input" in item), trace[-1] if trace and "input" in trace[-1] else None)
    if source_trace:
        preview_input = source_trace["input"]
        if "matched" not in result:
            result = {**result, "matched": source_trace.get("matched", ""), "matched_prefix": source_trace.get("matched_prefix", source_trace.get("matched", ""))}
    return {"state_hash": candidate.content_hash(), "input": preview_input, "result": result}


def component_usage(snapshot: RegistrySnapshot) -> dict[str, dict]:
    components = {item.name: item for item in [*snapshot.literals, *snapshot.atoms, *snapshot.composites]}
    parents = {}
    for composite in snapshot.composites:
        for dependency in composite.dependencies:
            parents.setdefault(dependency, set()).add(composite.name)
    usage = {name: {"composites": set(), "parsers": set()} for name in components}
    for name in components:
        pending = list(parents.get(name, set()))
        while pending:
            parent = pending.pop()
            if parent in usage[name]["composites"]:
                continue
            usage[name]["composites"].add(parent)
            pending.extend(parents.get(parent, set()))
    for parser in snapshot.parsers:
        reachable = set()
        pending = [layer.composite for layer in parser.layers if layer.composite]
        while pending:
            name = pending.pop()
            if name in reachable or name not in components:
                continue
            reachable.add(name)
            pending.extend(getattr(components[name], "dependencies", {}))
        for name in reachable:
            usage[name]["parsers"].add(parser.parser_id)
    return usage


def component_items(snapshot: RegistrySnapshot, name: str, kind: str) -> dict | None:
    source = {"literal": snapshot.literals, "atom": snapshot.atoms, "composite": snapshot.composites}.get(kind)
    if source is None:
        return None
    item = next((item for item in source if item.name == name), None)
    if item is None:
        return None
    return {
        "name": item.name,
        "kind": kind,
        "description": item.description,
        "syntax": getattr(item, "syntax", None),
        "pattern": getattr(item, "pattern", None),
        "values": getattr(item, "values", None),
        "dependencies": getattr(item, "dependencies", {}),
        "positive_examples": getattr(item, "positive_examples", getattr(item, "values", [])),
        "negative_examples": item.negative_examples,
    }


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
            items.append({
                **component_items(snapshot, component.name, kind),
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
        result = grok.search_pattern(component.name, raw, definitions(snapshot), min(0.3, remaining))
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
        if input_error is not None:
            return {
                "status": "unknown",
                "parser_id": None,
                "input": raw,
                "input_error": input_error["error"],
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
        recommendation = f"Уже подходит {dispatch_result['parser_id']}: новую ветку создавать не нужно."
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
