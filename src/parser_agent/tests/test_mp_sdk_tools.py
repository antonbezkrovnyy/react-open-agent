import pytest
pytest.importorskip("mp_siem_sdk")

from parser_agent.agent import mp_tools, tools
from mp_siem_sdk import MpEvidenceCase, MpValidationReport


pytestmark = pytest.mark.mp


def test_mp_tools_validate_formula_and_search_official_reference(monkeypatch):
    class FakeSdk:
        def validate(self, formula, evidence, config):
            assert formula.startswith("TEXT =")
            assert len(evidence) == 1
            assert config == {"sdk": "test"}
            return MpValidationReport(ok=True, graph_ok=True, replay_ok=True)

    monkeypatch.setattr(mp_tools, "get_mp_siem_sdk", lambda: FakeSdk())
    monkeypatch.setattr(mp_tools, "config_from_env", lambda: {"sdk": "test"})
    report = mp_tools.validate_mp_formula.func(
        "TEXT = 'example'",
        [MpEvidenceCase(case_id="one", raw="raw-one")],
    )
    assert report["ok"] and report["graph_ok"] and report["replay_ok"]
    assert report["external_acceptance"] == "not_run"

    monkeypatch.setenv("MP_SIEM_DOCS_DIR", r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\docs\mp_siem_28.0")
    found = mp_tools.search_mp_siem_reference.func("csv", limit=10)
    assert found["ok"] and any(item["title"] == "csv" for item in found["items"])


def test_successful_validation_attaches_exact_formula_proof(monkeypatch):
    import hashlib
    from mp_siem_sdk import MpCaseResult

    class FakeSdk:
        def validate(self, formula, evidence, config):
            return MpValidationReport(
                ok=True,
                graph_ok=True,
                replay_ok=True,
                cases=[
                    MpCaseResult(
                        case_id="one",
                        ok=True,
                        status="normalized",
                        actual_event={"msgid": "106100", "time": "2023-01-01T00:00:00Z"},
                    ),
                    MpCaseResult(case_id="negative", ok=True, status="rejected"),
                ],
            )

    attached = {}
    monkeypatch.setattr(mp_tools, "get_mp_siem_sdk", lambda: FakeSdk())
    monkeypatch.setattr(mp_tools, "config_from_env", lambda: {"sdk": "test"})
    monkeypatch.setattr(tools.runtime, "get_case", lambda case_id: None)
    monkeypatch.setattr(mp_tools.mp_cases, "fill_form", lambda case_id, **slots: attached.update(slots) or {"ok": True})
    formula = "TEXT = 'example'"
    with tools.bind_observation_case("case-mp"):
        report = mp_tools.validate_mp_formula.func(formula, [
            MpEvidenceCase(case_id="one", raw="raw-one"),
            MpEvidenceCase(case_id="negative", raw="rejected-raw", expect="rejected"),
        ])

    assert report["case_attached"] is True
    assert attached["mp_formula"] == formula
    assert attached["mp_validated_formula_sha256"] == hashlib.sha256(formula.encode("utf-8")).hexdigest()
    assert attached["mp_negative_evidence"] == ["rejected-raw"]


def test_validation_appends_prior_positive_evidence_for_same_parser(monkeypatch):
    from mp_siem_sdk import MpCaseResult

    seen = []

    class FakeSdk:
        def validate(self, formula, evidence, config):
            seen.extend(case.raw for case in evidence)
            return MpValidationReport(
                ok=True,
                graph_ok=True,
                replay_ok=True,
                cases=[MpCaseResult(
                    case_id=case.case_id,
                    ok=True,
                    status="normalized",
                    actual_event={"msgid": "106100", "time": "2023-01-01T00:00:00Z"},
                ) for case in evidence],
            )

    monkeypatch.setattr(mp_tools, "get_mp_siem_sdk", lambda: FakeSdk())
    monkeypatch.setattr(mp_tools, "config_from_env", lambda: {"sdk": "test"})
    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    monkeypatch.setattr(tools.runtime, "get_case", lambda case_id: {
        "case_id": case_id,
        "form": {"mp_parser_id": "cisco.asa"},
    })
    monkeypatch.setattr(mp_tools.mp_cases, "fill_form", lambda case_id, **slots: {"ok": True})
    monkeypatch.setattr(
        mp_tools.mp_cases,
        "evidence_for_parser",
        lambda parser_id, profile, exclude_case_id: [MpEvidenceCase(case_id="prior", raw="raw-old")],
    )

    with tools.bind_observation_case("case-mp"):
        report = mp_tools.validate_mp_formula.func("TEXT = 'example'", [MpEvidenceCase(case_id="new", raw="raw-new")])

    assert seen == ["raw-new", "raw-old"]
    assert report["ok"] is True


def test_validation_rejects_normalization_or_taxonomy_assignments(monkeypatch):
    from mp_siem_sdk import MpCaseResult

    class FakeSdk:
        def validate(self, formula, evidence, config):
            return MpValidationReport(
                ok=True,
                graph_ok=True,
                replay_ok=True,
                cases=[MpCaseResult(case_id="one", ok=True, status="normalized", actual_event={"action": "deny"})],
            )

    monkeypatch.setattr(mp_tools, "get_mp_siem_sdk", lambda: FakeSdk())
    monkeypatch.setattr(mp_tools, "config_from_env", lambda: {"sdk": "test"})
    report = mp_tools.validate_mp_formula.func("TEXT = 'example'", [MpEvidenceCase(case_id="one", raw="raw-one")])
    assert report["error"] == "mp_parser_scope_violation"
    assert report["violations"] == {"one": ["action"]}


def test_xp_only_submit_assembles_response_from_validated_case(monkeypatch):
    import hashlib

    formula = "TEXT = 'raw'"
    formula_hash = hashlib.sha256(formula.encode("utf-8")).hexdigest()
    case = {
        "case_id": "case-mp",
        "raw": "raw",
        "form": {
            "log_description": "Example",
            "reason": "Official replay passed",
            "mp_formula": formula,
            "mp_profile": "mp_siem_28.0",
            "mp_parser_id": "example.raw",
            "mp_family": "example",
            "mp_validated_formula_sha256": formula_hash,
        },
    }
    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    monkeypatch.setattr(tools.runtime, "get_case", lambda case_id: case)
    monkeypatch.setattr(mp_tools.mp_cases, "case_status", lambda case_id: {"outstanding": [], "next_action": "submit"})
    monkeypatch.setattr(mp_tools.mp_cases, "decision", lambda case_id, formula, profile: "new_formula")
    monkeypatch.setattr(tools.runtime, "mark_case_submitted", lambda case_id, response: {"ok": True})
    monkeypatch.setattr(tools.runtime, "list_feedback", lambda *args, **kwargs: [{"blocking": True, "evidence": ["raw"]}])
    monkeypatch.setattr(mp_tools.mp_runtime, "execute_observation", lambda raw, candidate=None: {
        "ok": True,
        "status": "covered",
        "formula_sha256": formula_hash,
    })

    selected = mp_tools._mp_submit_tool()
    accepted = selected.invoke({"case_id": "case-mp"})
    assert accepted["submitted"] is True
    assert accepted["decision"] == "new_formula"
    assert accepted["response"]["formula_sha256"] == formula_hash

    monkeypatch.setattr(mp_tools.mp_cases, "case_status", lambda case_id: {
        "outstanding": ["official_validation"],
        "next_action": "validate_mp_formula",
    })
    rejected = selected.invoke({"case_id": "case-mp"})
    assert rejected["error"] == "mp_formula_validation_required"

    unknown = selected.invoke({"case_id": "case-mp", "unknown": True})
    assert unknown["decision"] == "unknown"
    assert unknown["response"]["parser_id"] is None

    monkeypatch.setattr(mp_tools.mp_cases, "case_status", lambda case_id: {"outstanding": [], "next_action": "submit"})
    monkeypatch.setattr(mp_tools.mp_runtime, "execute_observation", lambda raw, candidate=None: {
        "ok": False,
        "status": "ambiguous",
        "matches": [{"parser_id": "other.parser"}],
    })
    ambiguous = selected.invoke({"case_id": "case-mp"})
    assert ambiguous["error"] == "ambiguous_parser_selection"
    assert ambiguous["matches"] == [{"parser_id": "other.parser"}]


def test_mp_response_decision_invariants_use_catalogued_errors():
    from parser_agent.domain.mp.response import MpParserResponse

    with pytest.raises(ValueError, match="accepted_mp_response_incomplete"):
        MpParserResponse(decision="new_formula", reason="missing proof")
    with pytest.raises(ValueError, match="unknown_mp_response_with_formula"):
        MpParserResponse(decision="unknown", parser_id="example.raw", reason="not proven")
    accepted = MpParserResponse(
        decision="new_formula",
        parser_id="cisco_asa.syslog",
        family="cisco_asa",
        reason="official replay",
        formula_sha256="a" * 64,
    )
    assert accepted.family == "cisco_asa"


def test_mp_tools_are_opt_in_public_registry():
    assert {"search_mp_siem_reference", "get_mp_siem_reference_page", "validate_mp_formula"}.isdisjoint(
        item.name for item in tools.REGISTRY_TOOLS
    )
    names = {item.name for item in tools.registry_tools("mp")}
    assert {"search_mp_siem_reference", "get_mp_siem_reference_page", "validate_mp_formula"} <= names
    assert {"inspect", "execute", "save_draft", "preview_draft", "remove_components", "validate_draft", "publish_draft"}.isdisjoint(names)


def test_reference_error_codes_are_public_contract():
    assert {
        "mp_reference_page_not_found",
        "mp_reference_invalid_offset",
        "mp_reference_invalid_manifest",
        "mp_reference_document_unavailable",
        "mp_reference_config_invalid",
    } <= set(tools.ERROR_CATALOG)
