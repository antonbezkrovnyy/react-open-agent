from taxonomy_agent.agent import tools
from taxonomy_agent.agent.session import TaxonomySession
from taxonomy_agent.domain.models.coordinated import CoordinatedEventPayload
from mp_siem_sdk import MpEvidenceCase, MpValidationReport


def test_mp_tools_validate_formula_and_search_official_reference(monkeypatch, taxonomy, observation, taxonomy_service):
    class FakeSdk:
        def validate(self, formula, evidence, config):
            assert formula.startswith("TEXT =")
            assert len(evidence) == 1
            assert config == {"sdk": "test"}
            return MpValidationReport(ok=True, graph_ok=True, replay_ok=True)

    monkeypatch.setattr(tools, "get_mp_siem_sdk", lambda: FakeSdk())
    monkeypatch.setattr(tools, "config_from_env", lambda: {"sdk": "test"})
    session = TaxonomySession("task", observation.raw_evidence, observation, taxonomy, run_id="test", case_id="case")
    native_registry = {item.name: item for item in tools.build_tools(session, taxonomy_service)}
    assert {"search_mp_siem_reference", "get_mp_siem_reference_page", "validate_mp_formula"}.isdisjoint(native_registry)
    assert {"mp_formula", "coordinated_event"}.isdisjoint(native_registry["set_case"].args)
    assert "mp_formula" not in native_registry["set_case"].description
    assert "mp_formula" not in native_registry["upsert_mapping"].description
    assert native_registry["submit"].return_direct is True
    rejected = native_registry["set_case"].invoke({"case_id": "case", "mp_formula": "TEXT = 'x'"})
    assert rejected["error"] == "invalid_tool_arguments"
    registry = {item.name: item for item in tools.build_tools(session, taxonomy_service, target_mode="mp")}
    rejected = registry["set_case"].func(case_id="case", coordinated_event=CoordinatedEventPayload.model_construct())
    assert rejected["error"] == "invalid_tool_arguments"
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
    } <= set(tools.ERROR_CATALOG)
    coordinated_registry = {item.name: item for item in tools.build_tools(session, taxonomy_service, target_mode="coordinated")}
    assert {"search_mp_siem_reference", "get_mp_siem_reference_page", "validate_mp_formula"} <= set(coordinated_registry)
    assert {"coordinated_event", "mp_formula"} <= set(coordinated_registry["set_case"].args)

    monkeypatch.setenv("MP_SIEM_DOCS_DIR", r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\docs\mp_siem_28.0")
    found = registry["search_mp_siem_reference"].invoke({"query": "csv", "limit": 10})
    assert found["ok"] and any(item["title"] == "csv" for item in found["items"])
