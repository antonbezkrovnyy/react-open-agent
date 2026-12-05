from parser_registry.domain.models import RegistrySnapshot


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
