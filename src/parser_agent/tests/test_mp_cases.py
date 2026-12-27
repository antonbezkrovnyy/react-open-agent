from contextlib import nullcontext
import hashlib

import pytest

from parser_agent.domain import CaseForm
from parser_agent.services.mp import cases as mp_cases


pytestmark = pytest.mark.mp


def case() -> dict:
    return {
        "case_id": "case-1",
        "research_id": 7,
        "raw": "raw",
        "base_release": 2,
        "status": "submitted",
        "created_at": "2026-01-01T00:00:00Z",
        "form": {
            "mp_formula": "TEXT = 'raw'",
            "mp_profile": "mp_siem_28.0",
            "mp_parser_id": "cisco.first",
            "mp_family": "cisco",
            "mp_validated_formula_sha256": hashlib.sha256(b"TEXT = 'raw'").hexdigest(),
            "published_release": 2,
            "submitted_response": {"decision": "new_formula", "parser_id": "cisco.first", "family": "cisco"},
        },
    }


def bind(monkeypatch: pytest.MonkeyPatch, record: dict) -> None:
    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    monkeypatch.setattr(
        mp_cases.runtime,
        "load_active",
        lambda: (_ for _ in ()).throw(AssertionError("Native Registry must not be read")),
    )
    monkeypatch.setattr(mp_cases.runtime, "engine", lambda: None)
    monkeypatch.setattr(mp_cases, "Session", lambda _engine: nullcontext())
    monkeypatch.setattr(mp_cases.case_repository, "list_submitted_cases", lambda _session, limit: [record])
    monkeypatch.setattr(mp_cases.case_repository, "get_case", lambda _session, _case_id: record)


def test_search_is_compact_and_full_read_is_scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    record = case()
    bind(monkeypatch, record)
    found = mp_cases.search_mp_cases(parser_id="cisco.first", family="cisco")
    assert found["ok"] and found["complete"]
    assert found["items"][0]["formula_sha256"]
    assert "formula" not in found["items"][0] and "raw" not in found["items"][0]
    assert found["items"][0]["profile"] == "mp_siem_28.0"

    selected = mp_cases.get_mp_case("case-1", parser_id="cisco.first", family="cisco")
    assert selected["ok"]
    assert selected["formula"] == "TEXT = 'raw'"
    assert selected["raw"] == "raw"
    assert selected["research_id"] == 7


def test_wrong_profile_and_parser_scope_do_not_leak_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    record = case()
    bind(monkeypatch, record)
    assert mp_cases.search_mp_cases(parser_id="other")["items"] == []
    assert mp_cases.get_mp_case("case-1", parser_id="other")["error"] == "case_not_found"

    record["form"]["mp_profile"] = None
    assert mp_cases.search_mp_cases()["items"] == []
    assert mp_cases.get_mp_case("case-1")["error"] == "case_not_found"


def test_legacy_formula_without_profile_remains_valid() -> None:
    form = CaseForm(mp_formula="TEXT = 'raw'")
    assert form.mp_profile is None


@pytest.mark.db
def test_retire_withdraws_submitted_revision_from_candidates(postgres_registry, monkeypatch: pytest.MonkeyPatch) -> None:
    import hashlib

    from parser_agent.domain.models.research import MpParserResponse

    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    started = postgres_registry.start_case("raw")
    formula = "TEXT = 'raw'"
    proof = hashlib.sha256(formula.encode("utf-8")).hexdigest()
    accepted = postgres_registry.fill_case(
        started["case_id"],
        log_description="description",
        reason="reason",
        mp_parser_id="cisco.first",
        mp_family="cisco",
        mp_formula=formula,
        mp_validated_formula_sha256=proof,
    )
    assert accepted["ok"]
    response = MpParserResponse(
        decision="new_formula",
        parser_id="cisco.first",
        family="cisco",
        reason="reason",
        formula_sha256=proof,
    )
    submitted = postgres_registry.mark_case_submitted(started["case_id"], response)
    assert submitted["ok"]
    assert any(item["case_id"] == started["case_id"] for item in mp_cases.validated_candidates())

    retired = postgres_registry.retire_case(started["case_id"], reason="replaced by shape formulas")
    assert retired["ok"]
    assert retired["case"]["status"] == "retired"
    assert not any(item["case_id"] == started["case_id"] for item in mp_cases.validated_candidates())

    again = postgres_registry.retire_case(started["case_id"])
    assert again["error"] == "case_not_retirable"


@pytest.mark.db
def test_profile_is_required_for_new_formula_write(postgres_registry, monkeypatch: pytest.MonkeyPatch) -> None:
    started = postgres_registry.start_case("raw")
    monkeypatch.delenv("MP_SIEM_SDK_PROFILE", raising=False)
    rejected = postgres_registry.fill_case(started["case_id"], mp_formula="TEXT = 'raw'")
    assert rejected["error"] == "mp_sdk_config_invalid:MP_SIEM_SDK_PROFILE"

    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    accepted = postgres_registry.fill_case(started["case_id"], mp_formula="TEXT = 'raw'")
    assert accepted["ok"]
    stored = postgres_registry.get_case(started["case_id"])
    assert stored["form"]["mp_profile"] == "mp_siem_28.0"


@pytest.mark.db
def test_formula_change_invalidates_previous_official_proof(postgres_registry, monkeypatch: pytest.MonkeyPatch) -> None:
    started = postgres_registry.start_case("raw")
    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    accepted = postgres_registry.fill_case(
        started["case_id"],
        mp_formula="TEXT = 'one'",
        mp_validated_formula_sha256="proof-one",
    )
    assert accepted["ok"]
    stored = postgres_registry.get_case(started["case_id"])
    assert stored["form"]["mp_validated_formula_sha256"] == "proof-one"

    changed = postgres_registry.fill_case(started["case_id"], mp_formula="TEXT = 'two'")
    assert changed["ok"]
    stored = postgres_registry.get_case(started["case_id"])
    assert stored["form"]["mp_validated_formula_sha256"] is None

    reproved = postgres_registry.fill_case(
        started["case_id"],
        mp_formula="TEXT = 'two'",
        mp_validated_formula_sha256="proof-two",
    )
    assert reproved["ok"]
    stored = postgres_registry.get_case(started["case_id"])
    assert stored["form"]["mp_validated_formula_sha256"] == "proof-two"
