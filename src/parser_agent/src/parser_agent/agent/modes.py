"""Controller-owned target selection and target-specific argument guards."""

from typing import Literal, cast

from parser_agent.config import Settings


StandaloneTargetMode = Literal["native", "mp"]
TargetMode = Literal["native", "mp", "coordinated"]
TARGET_MODES = frozenset({"native", "mp", "coordinated"})
_COORDINATED_ARGUMENTS = {"coordinated", "coordinated_extraction"}


def standalone_target_mode(value: str | None = None) -> StandaloneTargetMode:
    """Resolve an explicitly supplied CLI/API value or require PARSER_TARGET_MODE."""
    if value is None:
        return Settings.from_env(require_database=False).require_target_mode()
    if value not in {"native", "mp"}:
        raise ValueError("PARSER_TARGET_MODE must be native or mp")
    return cast(StandaloneTargetMode, value)


def add_target_mode_argument(parser) -> None:
    configured = Settings.from_env(require_database=False).target_mode
    parser.add_argument(
        "--target-mode",
        choices=["native", "mp"],
        default=configured,
        required=configured is None,
        help="Required execution target; PARSER_TARGET_MODE may supply the explicit process default.",
    )


def validate_target_mode(target_mode: str) -> None:
    if target_mode not in TARGET_MODES:
        raise ValueError("invalid_tool_arguments")


def resolve_target_mode(target_mode: TargetMode, *, legacy_coordinated: bool = False) -> TargetMode:
    """Keep the old coordinated=True API as an explicit alias for coordinated mode."""
    validate_target_mode(target_mode)
    if legacy_coordinated:
        if target_mode == "mp":
            raise ValueError("invalid_tool_arguments")
        return "coordinated"
    return target_mode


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
        "coordinated": _COORDINATED_ARGUMENTS | {"mp_formula"},
    }[target_mode]
    schema = {
        **source,
        "properties": {
            name: value
            for name, value in source.get("properties", {}).items()
            if name not in (_COORDINATED_ARGUMENTS | {"mp_formula"}) or name in allowed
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


def case_argument_error(target_mode: TargetMode, arguments: dict) -> dict | None:
    """Reject model-supplied case slots that belong to another controller-selected target."""
    target_arguments = _COORDINATED_ARGUMENTS | {"mp_formula"}
    forbidden = set(arguments) & target_arguments if target_mode == "native" else set(arguments) & _COORDINATED_ARGUMENTS
    present = sorted(name for name in forbidden if arguments.get(name) is not None)
    if target_mode == "coordinated" or not present:
        return None
    return {
        "ok": False,
        "error": "invalid_tool_arguments",
        "message": f"target_mode={target_mode} forbids case arguments: {', '.join(present)}",
        "recovery": "Use only case artifacts enabled by the controller-selected target_mode.",
    }
