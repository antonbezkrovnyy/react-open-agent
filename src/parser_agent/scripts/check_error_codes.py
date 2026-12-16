"""Проверка контракта кодов ошибок (движок — общее ядро agent_core.checks).

Проверка двунаправленная: catalog → tests (agent_core.checks) и AST emitters →
catalog (scripts/error_coverage.py). llm-код без recovery и неизвестный эмитент —
блокируют; непокрытый тестами код из каталога — предупреждение.

Запуск: python scripts/check_error_codes.py [-v]  (или: just error-codes)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.checks import main_error_codes  # noqa: E402

from parser_agent.domain import ERROR_CATALOG  # noqa: E402
from error_coverage import main_error_coverage  # noqa: E402

if __name__ == "__main__":
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    package_root = Path(__file__).parent.parent
    legacy = main_error_codes(ERROR_CATALOG, package_root / "tests", verbose)
    coverage = main_error_coverage(
        package_root / "src" / "parser_agent",
        package_root / "tests",
        package_root / "tmp" / "error_coverage.json",
    )
    sys.exit(max(legacy, coverage))
