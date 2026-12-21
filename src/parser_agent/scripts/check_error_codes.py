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


SDK_TESTED_CODES = {
    "mp_reference_query_empty",
    "mp_reference_unavailable",
    "mp_reference_document_too_large",
    "mp_reference_document_changed",
    "mp_reference_document_invalid",
    "mp_reference_invalid_page",
    "mp_reference_config_invalid",
    "mp_reference_document_unavailable",
    "mp_sdk_filesystem_failed",
    "embedding_provider_count_mismatch",
    "mp_sdk_config_invalid",
    "mp_sdk_event_mismatch",
    "mp_sdk_expected_normalized",
    "mp_sdk_expected_rejection",
    "mp_sdk_invalid_output",
    "mp_sdk_process_failed",
    "mp_sdk_rcc_failed",
    "mp_sdk_timeout",
}


if __name__ == "__main__":
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    package_root = Path(__file__).parent.parent
    # These codes are emitted by the independent SDK package. Pin them in its
    # behavioral tests instead of duplicating fake SDK failures in parser tests.
    sdk_catalog = {code: ERROR_CATALOG[code] for code in SDK_TESTED_CODES}
    local_catalog = {code: spec for code, spec in ERROR_CATALOG.items() if code not in SDK_TESTED_CODES}
    legacy = max(
        main_error_codes(local_catalog, package_root / "tests", verbose),
        main_error_codes(sdk_catalog, package_root.parent / "mp_siem_sdk" / "tests", verbose),
    )
    coverage = main_error_coverage(
        package_root / "src" / "parser_agent",
        package_root / "tests",
        package_root / "tmp" / "error_coverage.json",
    )
    sys.exit(max(legacy, coverage))
