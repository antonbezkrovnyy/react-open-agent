from taxonomy_agent.agent import tools
from taxonomy_agent.agent.session import TaxonomySession
from mp_siem_sdk import MpEvidenceCase, MpValidationReport


def test_mp_tools_validate_formula_and_search_official_reference(monkeypatch, taxonomy, observation, taxonomy_service):
    class FakeSdk:
        def validate(self, formula, evidence, config):
            assert formula.startswith("TEXT =")
            assert len(evidence) == 1
            assert config == {"sdk": "test"}
            return MpValidationReport(ok=True, graph_ok=True, replay_ok=True)

    monkeypatch.setattr(tools, "MpSiemSdk", FakeSdk)
    monkeypatch.setattr(tools, "config_from_env", lambda: {"sdk": "test"})
    session = TaxonomySession("task", observation.raw_evidence, observation, taxonomy, run_id="test", case_id="case")
    registry = {item.name: item for item in tools.build_tools(session, taxonomy_service)}
    report = registry["validate_mp_formula"].invoke({
        "formula": "TEXT = 'example'",
        "evidence": [MpEvidenceCase(case_id="one", raw="raw-one")],
    })
    assert report["ok"] and report["graph_ok"] and report["replay_ok"]

    names = set(registry)
    assert "search_mp_siem_reference" in names
    assert "validate_mp_formula" in names

    monkeypatch.setenv("MP_SIEM_DOCS_DIR", r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\docs\mp_siem_28.0")
    found = registry["search_mp_siem_reference"].invoke({"query": "csv", "limit": 10})
    assert found["ok"] and any(item["title"] == "csv" for item in found["items"])
