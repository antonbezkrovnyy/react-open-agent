"""Static guardrail for Native and MP mode boundaries.

Enforced today:

1. domain/engine/storage stay mode-neutral: no mp_siem_sdk, no services.mp and no
   MP domain/engine imports; no mode branches inside neutral layers;
2. MP SDK and MP service imports may only appear in MP modules or modules that
   are explicitly listed as transitional seams;
3. MP domain/engine contracts outside MP files need an explicit documented seam
   entry (D-P4 in docs/refactoring/DECISIONS.md).

Transitive module-level SDK loading is verified separately by a subprocess test
("native entrypoints do not raise mp_siem_sdk in sys.modules") — the AST scan
cannot see import chains.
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
# MP domain/engine contract types used as data shapes in shared layers — conscious
# seams documented in DATA_CONTRACTS.md / DECISIONS.md (D-P4). Composition roots
# assemble both modes and may import MP domain lazily.
MP_DOMAIN_IMPORT_ALLOWLIST = {
    ("parser_agent", "agent/loop.py"),
    ("parser_agent", "agent/prompts/__init__.py"),
    ("normalization_agent", "engine/parser_contract.py"),
    ("normalization_agent", "entrypoints/api.py"),
    ("normalization_agent", "services/publication.py"),
    ("normalization_agent", "services/runtime_base.py"),
    ("normalization_agent", "services/workbench.py"),
    ("taxonomy_agent", "entrypoints/api.py"),
}
# Conscious mode branches inside neutral layers:
# - parser storage/ingestion keeps the legacy migration-0009 dedup identity (removal
#   belongs to S13, D-P4);
# - taxonomy storage/scope is the physical "one database — one active registry"
#   preflight guard (config_mode_mismatch), not mode execution.
MODE_BRANCH_ALLOWLIST = {
    ("parser_agent", "storage/ingestion.py"),
    ("taxonomy_agent", "storage/scope.py"),
}

PACKAGES = ("parser_agent", "normalization_agent", "taxonomy_agent")
MODE_LITERALS = frozenset({"mp", "native", "factory"})


def _package_root(package: str) -> Path:
    return ROOT / "src" / package / "src" / package


def _relative(path: Path, package: str) -> str:
    return path.relative_to(_package_root(package)).as_posix()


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


def _is_mp_domain_import(package: str, module: str) -> bool:
    for layer in ("domain", "engine"):
        prefix = f"{package}.{layer}.mp"
        if module == prefix or module.startswith(prefix + "."):
            return True
    return False


def _is_mp_file(relative: str) -> bool:
    parts = Path(relative).parts
    return "mp" in parts or relative in {
        "agent/mp_tools.py",
        "agent/mp_observation.py",
        "entrypoints/mp_corpus.py",
    }


def _mode_branches(tree: ast.AST) -> list[tuple[int, str]]:
    """Direct comparisons against mode literals on mode-named values in neutral code."""

    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        sides = [node.left, *node.comparators]
        for index, side in enumerate(sides):
            other = sides[1 - index] if len(sides) == 2 else None
            if not isinstance(side, ast.Constant) or side.value not in MODE_LITERALS:
                continue
            if not isinstance(other, ast.Name | ast.Attribute):
                continue
            name = other.attr if isinstance(other, ast.Attribute) else other.id
            if "mode" in name.lower():
                hits.append((node.lineno, name))
    return hits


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
        is_mp = _is_mp_file(relative)
        neutral = any(path.is_relative_to(root) for root in neutral_roots) and not is_mp
        if neutral and (package, relative) not in MODE_BRANCH_ALLOWLIST:
            for lineno, name in _mode_branches(tree):
                violations.append(
                    f"{package}/{relative}:{lineno}: mode branch on '{name}' in a mode-neutral layer",
                )
        for module in modules:
            if is_mp:
                continue
            if neutral and (module == "mp_siem_sdk" or module.startswith("mp_siem_sdk.")):
                violations.append(f"{package}/{relative}: mode-neutral layer imports mp_siem_sdk")
            if neutral and _is_mp_service_import(package, module):
                violations.append(f"{package}/{relative}: mode-neutral layer imports {module}")
            if neutral and _is_mp_domain_import(package, module):
                if (package, relative) not in MP_DOMAIN_IMPORT_ALLOWLIST:
                    violations.append(f"{package}/{relative}: mode-neutral layer imports {module}")
            if not neutral and module == "mp_siem_sdk" and not _is_mp_file(relative):
                if (package, relative) not in MP_SDK_ALLOWLIST:
                    violations.append(f"{package}/{relative}: mp_siem_sdk outside an MP module")
            if not neutral and _is_mp_service_import(package, module):
                if not _is_mp_file(relative) and (package, relative) not in MP_SERVICE_IMPORT_ALLOWLIST:
                    violations.append(f"{package}/{relative}: unexpected MP service import")
            if not neutral and _is_mp_domain_import(package, module):
                if not _is_mp_file(relative) and (package, relative) not in MP_DOMAIN_IMPORT_ALLOWLIST:
                    violations.append(f"{package}/{relative}: MP domain import outside an MP module")
    return violations


def _self_test() -> list[str]:
    """Negative cases: the scanner must catch intentionally planted violations."""

    failures: list[str] = []

    def scan_snippet(source: str, relative: str, package: str = "taxonomy_agent") -> list[str]:
        tree = ast.parse(source)
        violations: list[str] = []
        modules = _imported_modules(tree)
        is_mp = _is_mp_file(relative)
        neutral = relative.split("/")[0] in {"domain", "engine", "storage"} and not is_mp
        for module in modules:
            if is_mp:
                continue
            if neutral and (module == "mp_siem_sdk" or module.startswith("mp_siem_sdk.")):
                violations.append("sdk-in-neutral")
            if neutral and _is_mp_service_import(package, module):
                violations.append("service-in-neutral")
            if neutral and _is_mp_domain_import(package, module):
                violations.append("domain-in-neutral")
        if neutral and (package, relative) not in MODE_BRANCH_ALLOWLIST:
            for _lineno, _name in _mode_branches(tree):
                violations.append("mode-branch-in-neutral")
        return violations

    cases = [
        ("storage/x.py", "from mp_siem_sdk import client", ["sdk-in-neutral"]),
        ("storage/x.py", "from taxonomy_agent.services.mp import runtime", ["service-in-neutral"]),
        ("storage/x.py", "from taxonomy_agent.domain.mp.artifact import MpXpArtifact", ["domain-in-neutral"]),
        ("storage/x.py", 'if target_mode == "mp":\n    pass\n', ["mode-branch-in-neutral"]),
        ("services/mp/x.py", "from mp_siem_sdk import client", []),
        ("storage/mp/x.py", "from taxonomy_agent.domain.mp.artifact import MpXpArtifact", []),
        ("engine/x.py", 'if target_mode != "native":\n    pass\n', ["mode-branch-in-neutral"]),
        ("engine/x.py", 'if payload == "mp":\n    pass\n', []),
    ]
    for relative, source, expected in cases:
        actual = scan_snippet(source, relative)
        if actual != expected:
            failures.append(f"self-test {relative}: expected {expected}, got {actual}")
    return failures


def main() -> int:
    selected = sys.argv[1:] or list(PACKAGES)
    failures: list[str] = []
    if "--self-test" in selected:
        selected = [argument for argument in selected if argument != "--self-test"]
        failures.extend(_self_test())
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
