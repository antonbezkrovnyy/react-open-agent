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

if __name__ == "__main__":
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    sys.exit(main_error_codes(ERROR_CATALOG, Path(__file__).parent.parent / "tests", verbose))
