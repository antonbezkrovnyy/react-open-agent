import re

from parser_agent.config import Settings
from parser_agent.domain.models import Atom, Composite, RegistrySnapshot

from .atoms import (
    PATTERN_REFERENCE,
    compile_pattern,
    execute_pattern,
    probe_pattern,
    run_pattern,
    search_pattern,
)
from .tree import Alt, Opt, Ref, Repeat, Seq, execute_composite, parse_pattern, search_composite


__all__ = [
    "PATTERN_REFERENCE",
    "catch_all_composite",
    "compile_pattern",
    "component_map",
    "definitions",
    "execute_component",
    "execute_pattern",
    "probe_pattern",
    "run_pattern",
    "search_pattern",
]


def catch_all_composite(snapshot: RegistrySnapshot, name: str) -> bool:
    """Composite «ловит всё»: в дереве нет ни одного содержательного ограничения.

    Каждый лист — ссылка на atom-шаблон-дикий символ (.+/.*) или на такой же
    composite; литерал или ограничивающий atom встречается — уже не catch-all.
    """
    components = component_map(snapshot)
    composite = components.get(name)
    if not isinstance(composite, Composite):
        return False
    try:
        node = parse_pattern(composite.pattern)
    except Exception:
        return False
    return _catch_all_node(node, components, set())


def _catch_all_node(node, components: dict, visiting: set[str]) -> bool:
    if isinstance(node, Ref):
        target = components.get(node.name)
        if isinstance(target, Composite):
            if target.name in visiting:
                return False
            try:
                inner = parse_pattern(target.pattern)
            except Exception:
                return False
            return _catch_all_node(inner, components, visiting | {target.name})
        if isinstance(target, Atom):
            return target.pattern.strip().removeprefix("^").removesuffix("$") in {".*", ".+"}
        return False
    if isinstance(node, (Seq, Alt)):
        return bool(node.children) and all(_catch_all_node(child, components, visiting) for child in node.children)
    if isinstance(node, (Opt, Repeat)):
        return _catch_all_node(node.child, components, visiting)
    return False

def definitions(snapshot: RegistrySnapshot) -> dict[str, str]:
    literal_patterns = {
        item.name: "(?:" + "|".join(re.escape(value) for value in item.values) + ")"
        for item in snapshot.literals
    }
    # composite сюда не попадает: их паттерны — tree-DSL, а не regex
    return {
        **literal_patterns,
        **{item.name: item.pattern for item in snapshot.atoms},
    }

def component_map(snapshot: RegistrySnapshot) -> dict:
    return {
        item.name: item
        for item in [*snapshot.literals, *snapshot.atoms, *snapshot.composites]
    }

def execute_component(
    snapshot: RegistrySnapshot,
    name: str,
    raw: str,
    mode: str = "fullmatch",
    deadline_seconds: float | None = None,
) -> dict:
    components = component_map(snapshot)
    component = components.get(name)
    defs = definitions(snapshot)
    timeout = Settings.from_env(require_database=False).regex_timeout_seconds if deadline_seconds is None else deadline_seconds
    if isinstance(component, Composite):
        if mode == "search":
            return search_composite(name, raw, components, defs, deadline_seconds=timeout)
        return execute_composite(name, raw, components, defs, deadline_seconds=timeout, mode=mode)
    if mode == "search":
        return search_pattern(f"%{{{name}}}", raw, defs, timeout_seconds=timeout)
    if mode in {"probe", "prefix"}:
        return probe_pattern(f"%{{{name}}}", raw, defs, timeout_seconds=timeout)
    return execute_pattern(name, raw, defs, timeout_seconds=timeout)
