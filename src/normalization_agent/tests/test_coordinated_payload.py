"""Coordinated onboarding/reuse payload shape, parser scope and case submit gates."""

from types import SimpleNamespace

import pytest

import normalization_agent.services.parser_registry as parser_registry_shim
from normalization_agent.agent.tools import build_tools
from normalization_agent.domain.models.case import CaseForm, ObservationCase
from normalization_agent.domain.models.coordinated import (
    CaptureReference,
    IpConversion,
    IsoDateTimeConversion,
    SplitAndIndex,
    StringConversion,
    ValueReference,
)
from normalization_agent.services.cases import (
    build_result,
    case_status,
    fill_form,
    get_case,
    mark_submitted,
    start_case,
)
from normalization_agent.services.publication import publish_draft
from normalization_agent.storage.drafts import save_draft
from tests.test_normalization import RAW, runtime_snapshot


@pytest.fixture
def published(monkeypatch, postgres_registry):
    parser_snapshot, snapshot = runtime_snapshot()
    monkeypatch.setattr(parser_registry_shim, "load_active", lambda: parser_snapshot)
    saved = save_draft(snapshot, parser_release=parser_snapshot.version)
    assert publish_draft(saved["draft_id"], parser_snapshot)["ok"] is True
    return parser_snapshot, snapshot


def transformation_payload():
    return [
        StringConversion(output="account_name", source=CaptureReference(path="kv.user"), required=False),
        SplitAndIndex(output="source_text", source=CaptureReference(path="kv.src"), required=False),
        IpConversion(output="source_ip", source=ValueReference(name="source_text"), required=False),
        IsoDateTimeConversion(output="event_time", source=CaptureReference(path="kv.eventTime"), required=True),
    ]


def test_payload_matches_canonical_operations_json_shape_without_cross_package_imports():
    form = CaseForm(coordinated=True, coordinated_payload=transformation_payload())
    dumped = form.model_dump(mode="json")

    assert dumped["coordinated"] is True
    assert dumped["coordinated_payload"] == [
        {
            "kind": "string",
            "output": "account_name",
            "output_type": "string",
            "required": False,
            "source": {"kind": "capture", "path": "kv.user"},
        },
        {
            "kind": "split_and_index",
            "output": "source_text",
            "output_type": "string",
            "required": False,
            "source": {"kind": "capture", "path": "kv.src"},
            "delimiter": "/",
            "index": 0,
            "empty_part": "error",
        },
        {
            "kind": "ip",
            "output": "source_ip",
            "output_type": "ip",
            "required": False,
            "source": {"kind": "value", "name": "source_text"},
            "invalid": "error",
        },
        {
            "kind": "iso_datetime",
            "output": "event_time",
            "output_type": "timestamp",
            "required": True,
            "source": {"kind": "capture", "path": "kv.eventTime"},
            "aware": "preserve_offset",
            "naive": "require_context_timezone",
            "empty": "error",
        },
    ]


def test_payload_is_closed_and_nonempty():
    with pytest.raises(ValueError):
        SplitAndIndex(
            output="bad_delimiter",
            source=CaptureReference(path="kv.src"),
            required=False,
            delimiter=",",
        )
    with pytest.raises(ValueError):
        SplitAndIndex(
            output="bad_index",
            source=CaptureReference(path="kv.src"),
            required=False,
            index=1,
        )
    with pytest.raises(ValueError):
        CaseForm(coordinated=True, coordinated_payload=[])
    with pytest.raises(ValueError, match="kind"):
        CaseForm(coordinated=True, coordinated_payload=[{"kind": "python", "output": "bad"}])


def test_payload_requires_explicit_coordinated_marker():
    with pytest.raises(ValueError, match="coordinated_payload_forbidden"):
        CaseForm(coordinated=False, coordinated_payload=transformation_payload())
    ordinary_mp = CaseForm(coordinated=False, mp_formula="TEXT = 'example'")
    assert ordinary_mp.mp_formula == "TEXT = 'example'"
    assert ordinary_mp.coordinated_payload is None
    with pytest.raises(ValueError, match="coordinated_capture_namespace_forbidden:cef.user"):
        StringConversion(output="account_name", source=CaptureReference(path="cef.user"), required=False)


def test_legacy_case_json_gets_non_coordinated_defaults():
    legacy = ObservationCase.model_validate({
        "case_id": "legacy-case",
        "parser_id": "test.auth",
        "raw": RAW,
        "base_release": 0,
        "parser_release": 0,
        "status": "open",
        "context": {},
        "form": {"reason": "legacy reason"},
    })
    assert legacy.form.coordinated is False
    assert legacy.form.coordinated_payload is None
    assert legacy.form.reason == "legacy reason"


def test_coordinated_submit_requires_payload_and_preserves_verdict(published):
    case = start_case("test.auth", RAW)
    filled = fill_form(
        case["case_id"],
        reason="Coordinated reuse",
        coordinated=True,
        parser_scope="test.auth",
    )
    assert filled["ok"] is True

    status = case_status(case["case_id"])
    assert status["outstanding"] == ["coordinated_payload", "mp_formula"]
    assert status["filled"]["coordinated_payload"] is False
    assert status["next_action"] == f"set_case(case_id='{case['case_id']}', coordinated_payload=...)"
    assert status["verdict_preview"]["verdict"] == "reuse"

    result = build_result(get_case(case["case_id"]))
    assert result.verdict == "reuse"
    incomplete = mark_submitted(case["case_id"], result)
    assert incomplete["error"] == "coordinated_payload_required"
    assert incomplete["outstanding"] == ["coordinated_payload"]

    completed = fill_form(
        case["case_id"],
        coordinated_payload=transformation_payload(),
        mp_formula="TEXT = 'example'",
        parser_scope="test.auth",
    )
    assert completed["ok"] is True
    assert case_status(case["case_id"])["outstanding"] == []
    submitted = mark_submitted(case["case_id"], build_result(get_case(case["case_id"])))
    assert submitted["ok"] is True
    assert submitted["case"]["form"]["submitted_result"]["verdict"] == "reuse"
    assert len(submitted["case"]["form"]["coordinated_payload"]) == 4


def test_set_case_scope_and_tool_submit_gates(published):
    case = start_case("test.auth", RAW)
    session = SimpleNamespace(
        parser_id="test.auth",
        message="",
        raw=RAW,
        work={},
        case_id=case["case_id"],
        saved_drafts=set(),
        allow_save=False,
    )
    tools = {item.name: item for item in build_tools(session, target_mode="coordinated")}

    tools["set_case"].invoke({"case_id": case["case_id"], "reason": "Coordinated reuse", "coordinated": True})
    incomplete = tools["submit"].invoke({"case_id": case["case_id"]})
    assert incomplete["error"] == "case_form_incomplete"
    assert incomplete["outstanding"] == ["coordinated_payload", "mp_formula"]

    tools["set_case"].invoke({"case_id": case["case_id"], "coordinated": False})
    ordinary_formula = tools["set_case"].invoke({"case_id": case["case_id"], "mp_formula": "TEXT = 'example'"})
    assert ordinary_formula["ok"] is True
    unmarked = tools["set_case"].invoke({
        "case_id": case["case_id"],
        "coordinated_payload": [item.model_dump(mode="json") for item in transformation_payload()],
    })
    assert unmarked.get("error") == "coordinated_payload_forbidden"

    wrong_case = start_case("test.other", RAW)
    wrong_scope = tools["set_case"].invoke({
        "case_id": wrong_case["case_id"],
        "coordinated": True,
        "coordinated_payload": [item.model_dump(mode="json") for item in transformation_payload()],
    })
    assert wrong_scope["error"] == "case_scope_mismatch"
    assert wrong_scope["expected_case_id"] == case["case_id"]
    assert get_case(wrong_case["case_id"])["form"]["coordinated"] is False

    accepted = tools["set_case"].invoke({
        "case_id": case["case_id"],
        "coordinated": True,
        "coordinated_payload": [item.model_dump(mode="json") for item in transformation_payload()],
        "mp_formula": "TEXT = 'example'",
    })
    assert accepted["ok"] is True
    done = tools["submit"].invoke({"case_id": case["case_id"]})
    assert done["ok"] is True
    assert done["case"]["form"]["submitted_result"]["verdict"] == "reuse"
    assert len(done["case"]["form"]["coordinated_payload"]) == 4


def test_ordinary_case_does_not_gain_coordinated_outstanding(published):
    case = start_case("test.auth", RAW)
    filled = fill_form(case["case_id"], reason="Ordinary reuse")
    assert filled["case"]["form"]["coordinated"] is False
    assert filled["case"]["form"]["coordinated_payload"] is None
    status = case_status(case["case_id"])
    assert status["outstanding"] == []
    assert "coordinated_payload" not in status["filled"]
