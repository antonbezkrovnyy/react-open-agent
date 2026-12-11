import time

from parser_registry.domain.models import RegistrySnapshot
from parser_registry.engine import execute_component

from .workbench_components import component_items, component_usage
from .workbench_preview import candidate_snapshot, preview


def next_components(snapshot: RegistrySnapshot, definitions_input: dict, raw: str, parser_id: str | None = None, component_name: str | None = None, limit: int = 8, deadline_seconds: float = 3.0) -> dict:
    definitions_input = {
        **definitions_input,
        "parsers": [item for item in definitions_input.get("parsers", []) if item.get("layers")],
    }
    candidate = candidate_snapshot(snapshot, definitions_input, raw)
    current = preview(snapshot, definitions_input, raw, parser_id=parser_id, component_name=component_name)
    current_result = current["result"]
    input_value = current["input"]
    residual_value = current_result.get("residual")
    if residual_value is None:
        residual_value = current_result.get("remaining_input")
    residual = input_value if residual_value is None else residual_value
    if current_result.get("matched"):
        residual = input_value[len(current_result["matched"]):]
    usage = component_usage(candidate)
    kinds = {
        item.name: kind
        for kind, items in (("literal", candidate.literals), ("atom", candidate.atoms), ("composite", candidate.composites))
        for item in items
    }
    components = {
        item.name: item
        for item in [*candidate.literals, *candidate.atoms, *candidate.composites]
        if item.name != component_name
    }

    def reaches_root(name: str, visited: set[str]) -> bool:
        if not component_name:
            return False
        if name == component_name:
            return True
        if name in visited:
            return False
        visited.add(name)
        return any(reaches_root(dependency, visited) for dependency in getattr(components.get(name), "dependencies", {}))

    candidates = [(name, component) for name, component in components.items() if not reaches_root(name, set())]
    matches = []
    started = time.monotonic()
    processed = 0
    for name, component in candidates:
        if time.monotonic() - started >= deadline_seconds:
            break
        processed += 1
        result = execute_component(candidate, name, residual, mode="prefix")
        matched = result.get("matched") or result.get("matched_prefix") or ""
        if not result.get("ok") or not matched:
            continue
        item = component_items(candidate, name, kinds[name])
        if item is None:
            continue
        matches.append({
            **item,
            "matched": matched,
            "captures": result.get("captures", {}),
            "parsers_count": len(usage[name]["parsers"]),
            "composites_count": len(usage[name]["composites"]),
        })
    kind_priority = {"composite": 0, "literal": 1, "atom": 2}
    matches.sort(key=lambda item: (kind_priority[item["kind"]], -item["parsers_count"], -item["composites_count"], -len(item["matched"]), item["name"]))
    return {
        "input": input_value,
        "matched_current": current_result.get("matched") or current_result.get("matched_prefix") or "",
        "residual": residual,
        "complete": processed == len(candidates),
        "done": not residual,
        "items": matches[:limit],
    }
