"""AST emitter contract for the Normalization public error catalog."""

from pathlib import Path

from normalization_agent.domain import ERROR_CATALOG
from agent_core.error_coverage import duplicate_catalog_codes, scan_source


def test_source_emitters_are_catalogued_and_no_duplicates():
    source = Path(__file__).resolve().parents[1] / "src" / "normalization_agent"
    assert [item for item in scan_source(source, ERROR_CATALOG) if item.code is None] == []
    assert duplicate_catalog_codes(source / "domain" / "models" / "errors.py") == []
