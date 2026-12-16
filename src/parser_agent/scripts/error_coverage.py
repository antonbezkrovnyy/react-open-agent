"""AST coverage публичных error emitters → ERROR_CATALOG.

Старый контракт проверял catalog → tests. Этот модуль закрывает обратное
направление: raise/error-field/error-return → catalog. Неожиданные Python/DB
exceptions остаются вне публичного каталога и превращаются в tool_execution_failed.
"""
from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from parser_agent.domain import ERROR_CATALOG  # noqa: E402


@dataclass(frozen=True)
class Emission:
    path: str
    line: int
    kind: str
    literal: str
    code: str | None
    dynamic: bool
    llm: bool | None

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "line": self.line,
            "kind": self.kind,
            "literal": self.literal,
            "code": self.code,
            "dynamic": self.dynamic,
            "llm": self.llm,
        }


def _literal(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.FormattedValue):
                break
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
        return "".join(parts) or None
    return None


def _lookup(literal: str, catalog: dict) -> object | None:
    exact = catalog.get(literal)
    if exact is not None:
        return exact
    candidates = [
        spec for spec in catalog.values()
        if spec.dynamic and (literal == spec.code or literal.startswith(f"{spec.code}:"))
    ]
    return max(candidates, key=lambda spec: len(spec.code), default=None)


def _function_names(tree: ast.AST) -> dict[int, str]:
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in ast.walk(node):
                names[id(child)] = node.name
    return names


def scan_source(root: Path, catalog: dict = ERROR_CATALOG) -> list[Emission]:
    emissions = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        functions = _function_names(tree)
        relative = path.relative_to(root).as_posix()

        def add(node: ast.AST, value: ast.AST, kind: str, prefix: str = "") -> None:
            literal = _literal(value)
            if not literal:
                return
            literal = prefix + literal
            spec = _lookup(literal, catalog)
            emissions.append(Emission(
                path=relative,
                line=node.lineno,
                kind=kind,
                literal=literal,
                code=spec.code if spec is not None else None,
                dynamic=spec.dynamic if spec is not None else literal.endswith(":"),
                llm=spec.llm if spec is not None else None,
            ))

        for node in ast.walk(tree):
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args:
                prefix = "resource_limit:" if isinstance(node.exc.func, ast.Name) and node.exc.func.id == "ResourceLimit" else ""
                add(node, node.exc.args[0], "raise", prefix)
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value == "error":
                        add(node, value, "error-field")
                        break
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "problem" and node.args:
                    add(node, node.args[0], "problem")
                elif node.func.id == "failure" and len(node.args) >= 4:
                    add(node, node.args[3], "failure")
            elif isinstance(node, ast.Return) and node.value is not None:
                function = functions.get(id(node), "")
                if "error" in function or "failure" in function or "problem" in function:
                    add(node, node.value, "error-return")
    return emissions


def duplicate_catalog_codes(errors_path: Path) -> list[str]:
    tree = ast.parse(errors_path.read_text(encoding="utf-8"), filename=str(errors_path))
    codes = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_spec"
            and node.args
        ):
            code = _literal(node.args[0])
            if code:
                codes.append(code)
    return sorted({code for code in codes if codes.count(code) > 1})


def write_coverage(
    emissions: list[Emission],
    tests_root: Path,
    output: Path,
) -> None:
    tests_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted(tests_root.rglob("*.py"))
    )
    rows = []
    for emission in emissions:
        row = emission.as_dict()
        row["test_literal_present"] = emission.code in tests_text if emission.code else False
        rows.append(row)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({
        "emissions": len(rows),
        "uncatalogued": sum(row["code"] is None for row in rows),
        "rows": rows,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main_error_coverage(
    source_root: Path,
    tests_root: Path,
    output: Path,
    catalog: dict = ERROR_CATALOG,
) -> int:
    errors_path = source_root / "domain" / "models" / "errors.py"
    emissions = scan_source(source_root, catalog)
    write_coverage(emissions, tests_root, output)
    failed = False
    duplicates = duplicate_catalog_codes(errors_path)
    if duplicates:
        failed = True
        print("ERROR: duplicate _spec codes:", ", ".join(duplicates))
    for spec in catalog.values():
        if spec.llm and not spec.recovery.strip():
            failed = True
            print(f"ERROR: llm code without recovery: {spec.code}")
    missing = [item for item in emissions if item.code is None]
    for item in missing:
        failed = True
        print(f"ERROR: uncatalogued {item.kind} {item.path}:{item.line}: {item.literal}")
    if not failed:
        print(f"✅ Error emitters покрыты: {len(emissions)}; отчёт: {output}")
    return int(failed)


def main() -> int:
    package_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=package_root / "src" / "parser_agent")
    parser.add_argument("--tests", type=Path, default=package_root / "tests")
    parser.add_argument("--output", type=Path, default=package_root / "tmp" / "error_coverage.json")
    args = parser.parse_args()
    return main_error_coverage(args.source, args.tests, args.output)


if __name__ == "__main__":
    sys.exit(main())
