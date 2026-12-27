from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from normalization_agent.domain.models.case import CaseForm
from normalization_agent.services.mp import cases as mp_cases


def case() -> dict:
    return {
        "case_id": "case-1",
        "research_id": 7,
        "parser_id": "cisco.first",
        "raw": "raw",
        "base_release": 2,
        "parser_release": 3,
        "status": "submitted",
        "created_at": "2026-01-01T00:00:00Z",
        "context": {"timezone": "Europe/Moscow"},
        "form": {"mp_formula": "TEXT = 'raw'", "mp_profile": "mp_siem_28.0"},
    }


def bind(monkeypatch: pytest.MonkeyPatch, record: dict) -> None:
    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    snapshot = SimpleNamespace(parsers=[SimpleNamespace(parser_id="cisco.first", family="cisco")])
    monkeypatch.setattr(mp_cases.parser_registry, "load_active", lambda: snapshot)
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

    selected = mp_cases.get_mp_case("case-1", parser_id="cisco.first", family="cisco")
    assert selected["ok"]
    assert selected["formula"] == "TEXT = 'raw'"
    assert selected["raw"] == "raw"
    assert selected["context"]["timezone"] == "Europe/Moscow"
    assert selected["parser_release"] == 3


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
