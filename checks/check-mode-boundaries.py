"""Static guardrail for Native and MP mode boundaries.

The migration is incremental.  This check does not yet require every module to
live under ``native/`` or ``mp/``.  It does stop two regressions immediately:

1. domain/engine/storage must stay mode-neutral;
2. MP SDK and MP service imports may only appear in MP modules or modules that
   are explicitly listed as transitional seams.
"""

from __future__ import annotations

import ast
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]

# Transitional seams that still carry MP branches or import MP services.
# Every entry needs an owner and must disappear as native/ and mp/ packages are
# completed.  New files are not allowed to be added here casually.
MP_SDK_ALLOWLIST: set[tuple[str, str]] = set()
# services/runtime.py hosts the single lazy mode selector (runtime_class_for_mode):
# it is the only non-MP module allowed to reach the MP runtime class.
MP_SERVICE_IMPORT_ALLOWLIST = {
    ("parser_agent", "agent/cli.py"),
    ("parser_agent", "entrypoints/api.py"),
    ("parser_agent", "entrypoints/ingest.py"),
    ("parser_agent", "entrypoints/mp_corpus.py"),
    ("normalization_agent", "agent/loop.py"),
    ("normalization_agent", "agent/modes.py"),
    ("normalization_agent", "entrypoints/api.py"),
    ("normalization_agent", "entrypoints/dream_runner.py"),
    ("normalization_agent", "services/runtime.py"),
    ("taxonomy_agent", "agent/loop.py"),
    ("taxonomy_agent", "entrypoints/api.py"),
    ("taxonomy_agent", "entrypoints/cli.py"),
    ("taxonomy_agent", "entrypoints/dream_runner.py"),
    ("taxonomy_agent", "services/analysis.py"),
    ("taxonomy_agent", "services/dream.py"),
    ("taxonomy_agent", "services/ingestion.py"),
    ("taxonomy_agent", "services/runtime.py"),
}

PACKAGES = ("parser_agent", "normalization_agent", "taxonomy_agent")


def _package_root(package: str) -> Path:
    return ROOT / "src" / package / "src" / package


def _relative(path: Path, package: str) -> str:
    return path.relative_to(_package_root(package)).as_posix()


def _module_name(package: str, relative: str) -> str:
    parts = relative.removesuffix(".py").split("/")
    return ".".join([package, *parts])


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return isinstance(test, ast.Name) and test.id == "TYPE_CHECKING"


def _imported_modules(node: ast.AST) -> list[str]:
    """Collect runtime imports; `if TYPE_CHECKING:` blocks never load modules."""
    modules: list[str] = []
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.If) and _is_type_checking(child.test):
            continue
        if isinstance(child, ast.Import):
            modules.extend(alias.name for alias in child.names)
        elif isinstance(child, ast.ImportFrom) and child.module:
            modules.append(child.module)
        modules.extend(_imported_modules(child))
    return modules


def _is_mp_service_import(package: str, module: str) -> bool:
    return module == f"{package}.services.mp" or module.startswith(f"{package}.services.mp.")


def _is_mp_file(relative: str) -> bool:
    parts = Path(relative).parts
    return "mp" in parts or relative in {
        "agent/mp_tools.py",
        "agent/mp_observation.py",
        "entrypoints/mp_corpus.py",
    }


def check_package(package: str) -> list[str]:
    package_root = _package_root(package)
    neutral_roots = {package_root / name for name in ("domain", "engine", "storage")}
    violations: list[str] = []
    for path in package_root.rglob("*.py"):
        relative = _relative(path, package)
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as error:
            violations.append(f"{package}/{relative}: syntax error: {error}")
            continue
        modules = _imported_modules(tree)
        neutral = any(path.is_relative_to(root) for root in neutral_roots)
        for module in modules:
            if neutral and (module == "mp_siem_sdk" or module.startswith("mp_siem_sdk.")):
                violations.append(f"{package}/{relative}: mode-neutral layer imports mp_siem_sdk")
            if neutral and _is_mp_service_import(package, module):
                violations.append(f"{package}/{relative}: mode-neutral layer imports {module}")
            if not neutral and module == "mp_siem_sdk" and not _is_mp_file(relative):
                if (package, relative) not in MP_SDK_ALLOWLIST:
                    violations.append(f"{package}/{relative}: mp_siem_sdk outside an MP module")
            if not neutral and _is_mp_service_import(package, module):
                if not _is_mp_file(relative) and (package, relative) not in MP_SERVICE_IMPORT_ALLOWLIST:
                    violations.append(f"{package}/{relative}: unexpected MP service import")
    return violations


def main() -> int:
    selected = sys.argv[1:] or list(PACKAGES)
    failures: list[str] = []
    for package in selected:
        if package not in PACKAGES:
            failures.append(f"unknown package: {package}")
            continue
        failures.extend(check_package(package))
    if failures:
        print("Mode boundary violations:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("Mode boundaries kept")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
