from types import SimpleNamespace

import pytest

from normalization_agent.agent import tools
from normalization_agent.domain import ERROR_CATALOG
from mp_siem_sdk import MpEvidenceCase, MpValidationReport


pytestmark = pytest.mark.mp


def test_mp_tools_validate_formula_and_search_official_reference(monkeypatch):
    class FakeSdk:
        def validate(self, formula, evidence, config):
            assert formula.startswith("TEXT =")
            assert len(evidence) == 1
            assert config == {"sdk": "test"}
            return MpValidationReport(ok=True, graph_ok=True, replay_ok=True)

    monkeypatch.setattr(tools, "get_mp_siem_sdk", lambda: FakeSdk())
    monkeypatch.setattr(tools, "config_from_env", lambda: {"sdk": "test"})
    session = SimpleNamespace(parser_id="test.auth", message="", raw="raw", work={}, saved_drafts=set(), allow_save=False)
    registry = {item.name: item for item in tools.build_tools(session, target_mode="mp")}
    report = registry["validate_mp_formula"].invoke({
        "formula": "TEXT = 'example'",
        "evidence": [MpEvidenceCase(case_id="one", raw="raw-one")],
    })
    assert report["ok"] and report["graph_ok"] and report["replay_ok"]

    names = set(registry)
    assert "search_mp_siem_reference" in names
    assert "get_mp_siem_reference_page" in names
    assert "validate_mp_formula" in names
    assert {
        "mp_reference_page_not_found",
        "mp_reference_invalid_offset",
        "mp_reference_invalid_manifest",
        "mp_reference_document_unavailable",
        "mp_reference_config_invalid",
    } <= set(ERROR_CATALOG)

    monkeypatch.setenv("MP_SIEM_DOCS_DIR", r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\docs\mp_siem_28.0")
    found = registry["search_mp_siem_reference"].invoke({"query": "csv", "limit": 10})
    assert found["ok"] and any(item["title"] == "csv" for item in found["items"])
