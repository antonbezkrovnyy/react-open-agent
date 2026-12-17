"""Check catalog recovery and bare-literal test coverage for public errors."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.checks import main_error_codes  # noqa: E402
from taxonomy_agent.domain import ERROR_CATALOG  # noqa: E402


if __name__ == "__main__":
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    package_root = Path(__file__).parent.parent
    sys.exit(main_error_codes(ERROR_CATALOG, package_root / "tests", verbose))
