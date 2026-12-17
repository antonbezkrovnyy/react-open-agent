"""Parser-specific wrapper for the shared agent_core error coverage mechanism."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.error_coverage import (  # noqa: E402
    Emission,
    duplicate_catalog_codes,
    main_error_coverage as _main_error_coverage,
    scan_source,
    write_coverage,
)
from parser_agent.domain import ERROR_CATALOG  # noqa: E402

__all__ = [
    "Emission",
    "duplicate_catalog_codes",
    "scan_source",
    "write_coverage",
    "main_error_coverage",
]


def main_error_coverage(source_root: Path, tests_root: Path, output: Path, catalog: dict = ERROR_CATALOG) -> int:
    return _main_error_coverage(source_root, tests_root, output, catalog)


if __name__ == "__main__":
    package_root = Path(__file__).resolve().parents[1]
    sys.exit(main_error_coverage(
        package_root / "src" / "parser_agent",
        package_root / "tests",
        package_root / "tmp" / "error_coverage.json",
    ))
