import pytest

from parser_agent.agent import tools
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
    report = tools.validate_mp_formula.func(
        "TEXT = 'example'",
        [MpEvidenceCase(case_id="one", raw="raw-one")],
    )
    assert report["ok"] and report["graph_ok"] and report["replay_ok"]
    assert report["external_acceptance"] == "not_run"

    monkeypatch.setenv("MP_SIEM_DOCS_DIR", r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\docs\mp_siem_28.0")
    found = tools.search_mp_siem_reference.func("csv", limit=10)
    assert found["ok"] and any(item["title"] == "csv" for item in found["items"])


def test_mp_tools_are_opt_in_public_registry():
    assert {"search_mp_siem_reference", "get_mp_siem_reference_page", "validate_mp_formula"}.isdisjoint(
        item.name for item in tools.REGISTRY_TOOLS
    )
    for mode in ("mp",):
        names = {item.name for item in tools.registry_tools(mode)}
        assert "search_mp_siem_reference" in names
        assert "get_mp_siem_reference_page" in names
        assert "validate_mp_formula" in names


def test_reference_error_codes_are_public_contract():
    assert {
        "mp_reference_page_not_found",
        "mp_reference_invalid_offset",
        "mp_reference_invalid_manifest",
        "mp_reference_document_unavailable",
        "mp_reference_config_invalid",
    } <= set(tools.ERROR_CATALOG)
