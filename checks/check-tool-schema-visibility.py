"""Reject untyped dict arguments in model-facing registry tools unless explicitly open-form."""

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

# These arguments are intentionally open mappings, not hidden closed Pydantic contracts.
OPEN_FORM = {
    "src/normalization_agent/src/normalization_agent/agent/tools.py:set_case:unused_capture_reasons": (
        "arbitrary capture name -> human-readable reason"
    ),
    "src/taxonomy_agent/src/taxonomy_agent/agent/tools.py:set_case:unused_normalized_reasons": (
        "arbitrary normalized field -> human-readable reason"
    ),
    "src/parser_agent/src/parser_agent/agent/tools.py:save_draft:family_descriptions": (
        "arbitrary parser family -> localized description"
    ),
    "src/parser_agent/src/parser_agent/agent/tools.py:preview_draft:family_descriptions": (
        "arbitrary parser family -> localized description"
    ),
    "src/parser_agent/src/parser_agent/agent/tools.py:feedback:details": (
        "open operational feedback details, not a closed tool payload"
    ),
}


def main() -> None:
    violations = []
    for path in sorted(ROOT.glob("src/*_agent/src/*_agent/agent/**/*.py")):
        relative = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not any("registry_tool" in ast.unparse(item) for item in node.decorator_list):
                continue
            for argument in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
                if argument.annotation is None or "dict" not in ast.unparse(argument.annotation):
                    continue
                identity = f"{relative}:{node.name}:{argument.arg}"
                if identity not in OPEN_FORM:
                    violations.append(
                        f"{relative}:{node.lineno}:{node.name}({argument.arg}: {ast.unparse(argument.annotation)})"
                    )
    if violations:
        raise SystemExit(
            "Untyped model-facing tool arguments found. Use a Pydantic model or explicitly document open-form:\n"
            + "\n".join(violations)
        )
    print(f"Tool schema visibility: {len(OPEN_FORM)} documented open-form arguments; no hidden dict contracts")


if __name__ == "__main__":
    main()
