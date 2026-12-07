import re

from parser_registry.domain.models import RegistrySnapshot

from .atoms import (
    BUILTIN_PATTERNS,
    PATTERN_REFERENCE,
    compile_pattern,
    diagnose_dependencies,
    diagnose_pattern,
    execute_pattern,
    probe_pattern,
    run_pattern,
    search_pattern,
)
from .tree import execute_composite


__all__ = [
    "BUILTIN_PATTERNS",
    "PATTERN_REFERENCE",
    "catch_all_composite",
    "compile_pattern",
    "component_map",
    "definitions",
    "diagnose_dependencies",
    "diagnose_pattern",
    "execute_component",
    "execute_pattern",
    "probe_pattern",
    "run_pattern",
    "search_pattern",
]


def catch_all_composite(snapshot: RegistrySnapshot, name: str) -> bool:
    try:
        value = compile_pattern(f"%{{{name}}}", definitions(snapshot)).pattern.strip()
    except Exception:
        return False
    value = value.removeprefix("^").removesuffix("$")
    while value.startswith("(?:") and value.endswith(")"):
        value = value[3:-1]
    while value.startswith("(?P<") and value.endswith(")"):
        value = value[value.index(">") + 1:-1]
    while value.startswith("(?<") and value.endswith(")"):
        value = value[value.index(">") + 1:-1]
    return value in {".*", ".+"}

def definitions(snapshot: RegistrySnapshot) -> dict[str, str]:
    literal_patterns = {
        item.name: "(?:" + "|".join(re.escape(value) for value in item.values) + ")"
        for item in snapshot.literals
    }
    return {
        **literal_patterns,
        **{item.name: item.pattern for item in snapshot.atoms},
        **{item.name: item.pattern for item in snapshot.composites},
    }

def component_map(snapshot: RegistrySnapshot) -> dict:
    return {
        item.name: item
        for item in [*snapshot.literals, *snapshot.atoms, *snapshot.composites]
    }

def execute_component(snapshot: RegistrySnapshot, name: str, raw: str, mode: str = "fullmatch") -> dict:
    components = component_map(snapshot)
    component = components.get(name)
    if component is not None and getattr(component, "syntax", "regex") == "tree":
        return execute_composite(name, raw, components, definitions(snapshot), mode=mode)
    if mode in {"probe", "prefix"}:
        return probe_pattern(f"%{{{name}}}", raw, definitions(snapshot))
    return execute_pattern(name, raw, definitions(snapshot))
