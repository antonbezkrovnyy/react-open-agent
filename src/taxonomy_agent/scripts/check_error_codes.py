"""Check taxonomy catalog recovery, behavioral literals and AST emitter coverage."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.checks import main_error_codes  # noqa: E402
from error_coverage import main_error_coverage  # noqa: E402
from taxonomy_agent.domain import ERROR_CATALOG  # noqa: E402


# Check these independent SDK emitters against the SDK suite, without counting
# taxonomy catalog-list fixtures as behavioral coverage. Additional SDK boundary
# regressions live in taxonomy tests because this change does not modify the SDK.
SDK_EMITTER_TEST_CODES = {
    "mp_reference_query_empty",
    "mp_reference_unavailable",
    "mp_reference_page_not_found",
    "mp_reference_invalid_offset",
    "mp_reference_invalid_manifest",
    "mp_reference_document_unavailable",
    "mp_reference_config_invalid",
    "mp_reference_document_changed",
    "mp_sdk_config_invalid",
    "mp_sdk_process_failed",
    "mp_sdk_rcc_failed",
    "mp_sdk_expected_normalized",
    "mp_sdk_expected_rejection",
    "mp_sdk_event_mismatch",
    "mp_sdk_invalid_output",
    "mp_sdk_timeout",
    "embedding_provider_invalid_vector",
    "embedding_provider_returned_zero_vector",
}


if __name__ == "__main__":
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    package_root = Path(__file__).parent.parent
    sdk_catalog = {code: ERROR_CATALOG[code] for code in SDK_EMITTER_TEST_CODES}
    local_catalog = {code: spec for code, spec in ERROR_CATALOG.items() if code not in SDK_EMITTER_TEST_CODES}
    behavioral = max(
        main_error_codes(local_catalog, package_root / "tests", verbose),
        main_error_codes(sdk_catalog, package_root.parent / "mp_siem_sdk" / "tests", verbose),
    )
    coverage = main_error_coverage(
        package_root / "src" / "taxonomy_agent",
        package_root / "tests",
        package_root / "tmp" / "error_coverage.json",
        ERROR_CATALOG,
    )
    sys.exit(max(behavioral, coverage))
