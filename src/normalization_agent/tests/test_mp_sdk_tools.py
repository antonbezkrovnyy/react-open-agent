from types import SimpleNamespace

import pytest
pytest.importorskip("mp_siem_sdk")

from normalization_agent.agent import mp_tools, tools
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

    monkeypatch.setattr(mp_tools, "get_mp_siem_sdk", lambda: FakeSdk())
    monkeypatch.setattr(mp_tools, "config_from_env", lambda: {"sdk": "test"})
    session = SimpleNamespace(
        parser_id="test.auth",
        target_parser=SimpleNamespace(formula_sha256="a" * 64),
        message="",
        raw="raw",
        work={},
        saved_drafts=set(),
        allow_save=False,
    )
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
    assert "get_mp_parser_formula" in names
    monkeypatch.setattr(
        mp_tools,
        "get_parser_formula",
        lambda parser_id, formula_sha256: {
            "ok": True,
            "parser_id": parser_id,
            "formula_sha256": formula_sha256,
            "formula": "TEXT = 'Parser-owned'",
        },
    )
    parser_formula = registry["get_mp_parser_formula"].invoke({})
    assert parser_formula["formula"] == "TEXT = 'Parser-owned'"
    assert parser_formula["formula_sha256"] == "a" * 64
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


def test_parser_formula_read_verifies_identity_and_bytes(monkeypatch):
    import hashlib
    from normalization_agent.services.mp import parser_formulas

    formula = "TEXT = 'Parser-owned'"
    formula_hash = hashlib.sha256(formula.encode("utf-8")).hexdigest()
    payload = {
        "ok": True,
        "parser_id": "test.auth",
        "formula_sha256": formula_hash,
        "formula": formula,
    }

    class Client:
        status_code = 200
        is_error = False
        payload_override = None

        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, params):
            assert params == {"parser_id": "test.auth"}
            return self

        def json(self):
            return self.payload_override or payload

    class FakeSettings:
        @staticmethod
        def from_env(*args, **kwargs):
            return SimpleNamespace(
                parser_url="http://parser:8800",
                bearer_token=None,
            )

    monkeypatch.setattr(parser_formulas, "Settings", FakeSettings)
    monkeypatch.setattr(parser_formulas.httpx, "Client", Client)
    assert parser_formulas.get_parser_formula("test.auth", formula_hash)["formula"] == formula

    Client.payload_override = {**payload, "formula": "TEXT = 'changed'"}
    mismatched = parser_formulas.get_parser_formula("test.auth", formula_hash)
    assert mismatched["error"] == "mp_parser_formula_mismatch"

    Client.payload_override = payload
    Client.status_code = 404
    missing = parser_formulas.get_parser_formula("test.auth", formula_hash)
    assert missing["error"] == "mp_parser_formula_not_found"

    Client.status_code = 500
    Client.is_error = True
    unavailable = parser_formulas.get_parser_formula("test.auth", formula_hash)
    assert unavailable["error"] == "mp_parser_formula_unavailable"
