"""Check public error recovery, test literals and AST emitter catalog coverage."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.checks import main_error_codes  # noqa: E402
from agent_core.error_coverage import main_error_coverage  # noqa: E402
from rule_orchestration.domain import ERROR_CATALOG  # noqa: E402


if __name__ == "__main__":
    package_root = Path(__file__).parent.parent
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    failed = main_error_codes(ERROR_CATALOG, package_root / "tests", verbose)
    failed |= main_error_coverage(
        package_root / "src" / "rule_orchestration",
        package_root / "tests",
        package_root / "tmp" / "error_coverage.json",
        ERROR_CATALOG,
    )
    sys.exit(failed)
