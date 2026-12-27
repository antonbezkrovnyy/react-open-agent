"""Проверка контракта кодов ошибок (движок — общее ядро agent_core.checks,
зеркало scripts/check_error_codes.py парсера).

Каталог живёт в домене (`domain/models/errors.py`, ERROR_CATALOG) — список
KNOWN_ERROR_CODES строится из него, поэтому рассинхрон «код в коде vs код в
каталоге» закрыт по построению. llm-код без recovery — блокирует; непокрытый
тестами код — предупреждение.

Запуск: uv run python scripts/check_error_codes.py [-v]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.checks import main_error_codes  # noqa: E402

from normalization_agent.domain import ERROR_CATALOG  # noqa: E402
from agent_core.error_coverage import main_error_coverage  # noqa: E402

if __name__ == "__main__":
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    package_root = Path(__file__).parent.parent
    # MP SDK and its provider cardinality guard are external emitters. Their
    # behavioral tests, not the catalog mirror fixture, prove this coverage.
    external_codes = {
        code for code in ERROR_CATALOG if code.startswith(("mp_sdk_", "mp_reference_"))
    } | {"embedding_provider_count_mismatch"}
    local_catalog = {code: spec for code, spec in ERROR_CATALOG.items() if code not in external_codes}
    external_catalog = {code: ERROR_CATALOG[code] for code in external_codes}
    legacy = max(
        main_error_codes(local_catalog, package_root / "tests", verbose),
        main_error_codes(external_catalog, package_root.parent / "mp_siem_sdk" / "tests", verbose),
    )
    coverage = main_error_coverage(
        package_root / "src" / "normalization_agent",
        package_root / "tests",
        package_root / "tmp" / "error_coverage.json",
        ERROR_CATALOG,
    )
    sys.exit(max(legacy, coverage))
