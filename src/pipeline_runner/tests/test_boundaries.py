"""Boundary: pipeline_runner импортирует только публичные поверхности, не внутренности агентов."""

import ast
from pathlib import Path

FORBIDDEN_ROOTS = (
    "parser_agent",
    "normalization_agent",
    "taxonomy_agent",
    "runtime_gateway",
    "mp_siem_sdk",
    "mpsiem_xp_converter",
    "logicore_export",
)
SRC = Path(__file__).resolve().parents[1] / "src" / "pipeline_runner"


def _imported_roots(tree: ast.AST) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    return roots


def test_runner_never_imports_agents_or_gateway():
    violations: list[str] = []
    for file in SRC.rglob("*.py"):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        bad = _imported_roots(tree) & set(FORBIDDEN_ROOTS)
        if bad:
            violations.append(f"{file.name}: {sorted(bad)}")
    assert not violations, f"forbidden imports: {violations}"
