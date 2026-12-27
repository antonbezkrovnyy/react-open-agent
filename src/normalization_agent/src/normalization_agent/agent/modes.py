"""Controller-owned target selection and target-specific argument guards."""

import copy
from typing import Literal


TargetMode = Literal["native", "mp"]
TARGET_MODES = frozenset({"native", "mp"})


def validate_target_mode(target_mode: str) -> None:
    if target_mode not in TARGET_MODES:
        raise ValueError("invalid_tool_arguments")


def validate_mp_arguments(target_mode: TargetMode, *, mp_formula: str | None, mp_task: str | None) -> None:
    validate_target_mode(target_mode)
    if target_mode == "native" and (mp_formula is not None or mp_task is not None):
        raise ValueError("invalid_tool_arguments")


def case_tool_schema(source, target_mode: TargetMode) -> dict:
    """Filter case arguments and unreachable schema definitions for the selected target."""
    if not isinstance(source, dict):
        source = source.model_json_schema()
    allowed = {
        "native": set(),
        "mp": {"mp_formula"},
    }[target_mode]
    schema = {
        **source,
        "properties": {
            name: value
            for name, value in source.get("properties", {}).items()
            if name != "mp_formula" or name in allowed
        },
    }
    schema["required"] = [name for name in source.get("required", []) if name in schema["properties"]]
    definitions = source.get("$defs", {})
    reachable: set[str] = set()

    def visit(value) -> None:
        if isinstance(value, dict):
            reference = value.get("$ref")
            if isinstance(reference, str) and reference.startswith("#/$defs/"):
                reachable.add(reference.rsplit("/", 1)[-1])
            for nested in value.values():
                visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    visit({key: value for key, value in schema.items() if key != "$defs"})
    visited: set[str] = set()
    while reachable - visited:
        name = (reachable - visited).pop()
        visited.add(name)
        if name in definitions:
            visit(definitions[name])
    if definitions:
        schema["$defs"] = {name: value for name, value in definitions.items() if name in reachable}
    return schema


def native_profile_tool_schema(source) -> dict:
    """Derive Native tool JSON Schema from typed models without exposing MP composition fields."""
    schema = source if isinstance(source, dict) else source.model_json_schema()
    schema = copy.deepcopy(schema)

    def strip_mp_fields(value) -> None:
        if isinstance(value, dict):
            properties = value.get("properties")
            if isinstance(properties, dict):
                for name in ("mp_formula", "mp_capture_map"):
                    properties.pop(name, None)
                if "required" in value:
                    value["required"] = [name for name in value["required"] if name in properties]
            for nested in value.values():
                strip_mp_fields(nested)
        elif isinstance(value, list):
            for nested in value:
                strip_mp_fields(nested)

    strip_mp_fields(schema)
    return schema


def case_argument_error(target_mode: TargetMode, arguments: dict) -> dict | None:
    """Reject model-supplied case slots that belong to another controller-selected target."""
    forbidden = set(arguments) & {"mp_formula"} if target_mode == "native" else set()
    present = sorted(name for name in forbidden if arguments.get(name) is not None)
    if not present:
        return None
    return {
        "ok": False,
        "error": "invalid_tool_arguments",
        "message": f"target_mode={target_mode} forbids case arguments: {', '.join(present)}",
        "recovery": "Use only case artifacts enabled by the controller-selected target_mode.",
    }


def case_service_for(target_mode: TargetMode):
    """Mode-specific case orchestration with a uniform function surface.

    Native returns `services.cases` (no MP executor: MP formulas are never
    executed in a Native process); MP returns `services.mp.cases`, which
    resolves profiles from the process env and replays compositions through
    the official SDK before any verdict/result derivation.
    """
    if target_mode == "mp":
        from normalization_agent.services.mp import cases as mp_cases
        return mp_cases
    from normalization_agent.services import cases as native_cases
    return native_cases
