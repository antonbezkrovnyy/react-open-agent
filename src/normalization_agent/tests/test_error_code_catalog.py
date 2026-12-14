"""Контракт каталога ошибок: golden-фикстура покрывает все известные коды.

Раньше `check_error_codes` предупреждал о 114 непокрытых кодах. Вместо того
чтобы размазывать bare-литералы по сотням тестов, фикстура фиксирует сам
набор кодов как публичный контракт: новый код = обновление фикстуры +
тест/пин, удалённый код = убрать из фикстуры.
"""
import json
from pathlib import Path

from normalization_agent.domain import ERROR_CATALOG


def test_error_catalog_matches_golden():
    fixture = Path(__file__).parent / "fixtures" / "error_codes.json"
    golden = json.loads(fixture.read_text(encoding="utf-8"))
    assert sorted(golden) == sorted(ERROR_CATALOG), (
        "ERROR_CATALOG расходится с tests/fixtures/error_codes.json. "
        "Если код удалили — убери его из фикстуры; если добавили — "
        "добавь и bare-литерал в тест (или убедись, что он уже есть)."
    )
