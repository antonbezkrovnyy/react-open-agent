"""Case-form наблюдения: вердикт выводит код (normalize + diff), форма знает только слоты."""
from datetime import datetime
from types import SimpleNamespace

import pytest

import normalization_agent.services.parser_registry as parser_registry_shim
from normalization_agent.agent.tools import build_tools
from normalization_agent.domain.models.registry import FieldDefinition
from normalization_agent.services.cases import (
    attach_draft,
    build_result,
    case_status,
    case_was_submitted,
    cleanup_stale_cases,
    derive_verdict,
    fill_form,
    get_case,
    mark_submitted,
    start_case,
)
from normalization_agent.services.publication import publish_draft
from normalization_agent.storage.drafts import save_draft
from tests.test_normalization import RAW, runtime_snapshot


def publish_initial(parser_snapshot, snapshot):
    saved = save_draft(snapshot, parser_release=parser_snapshot.version)
    assert publish_draft(saved["draft_id"], parser_snapshot)["ok"] is True


@pytest.fixture
def published(monkeypatch, postgres_registry):
    parser_snapshot, snapshot = runtime_snapshot()
    monkeypatch.setattr(parser_registry_shim, "load_active", lambda: parser_snapshot)
    publish_initial(parser_snapshot, snapshot)
    return parser_snapshot, snapshot


def test_reuse_verdict_guidance_and_submission(published):
    case = start_case("test.auth", RAW)
    assert case["status"] == "open"
    assert datetime.fromisoformat(case["context"]["reference_time"]).utcoffset() is not None
    assert case["base_release"] == 1
    assert derive_verdict(case)["verdict"] == "reuse"

    status = case_status(case["case_id"])
    assert status["outstanding"] == ["reason"]
    assert status["next_action"].startswith("set_case")

    filled = fill_form(case["case_id"], reason="Active release покрывает строку")["case"]
    assert filled["status"] == "open"
    assert case_status(case["case_id"])["next_action"].startswith("submit")

    result = build_result(filled)
    assert result.verdict == "reuse"
    assert result.normalized
    assert result.field_metadata
    for name, meta in result.field_metadata.items():
        assert meta.type
        assert meta.description
    assert mark_submitted(case["case_id"], result)["case"]["status"] == "submitted"
    assert case_was_submitted(case["case_id"], result)
    assert mark_submitted(case["case_id"], result)["error"] == "case_already_submitted"
    assert fill_form(case["case_id"], reason="задним числом")["error"] == "case_already_submitted"


def test_invalid_changed_candidate_derives_blocked_instead_of_profile_verdict(published):
    parser_snapshot, snapshot = published
    case = start_case("test.auth", RAW)
    transform = snapshot.transforms[0]
    invalid_transform = transform.model_copy(update={
        "negative_examples": [
            transform.negative_examples[0].model_copy(update={"error": "invented_error"}),
        ],
    })
    candidate = snapshot.model_copy(update={
        "transforms": [invalid_transform],
    })

    verdict = derive_verdict(
        case,
        candidate=candidate,
        active=snapshot,
        parser_snapshot=parser_snapshot,
    )

    assert verdict["verdict"] == "blocked", verdict


def test_blocked_without_work_then_new_profile_with_draft(published):
    parser_snapshot, snapshot = published
    case = start_case("test.missing", RAW)
    verdict = derive_verdict(case)
    assert verdict["verdict"] == "blocked"
    assert "parser_not_found" in verdict["normalize_errors"]

    saved = save_draft(snapshot, parser_release=parser_snapshot.version)
    attached = attach_draft(case["case_id"], saved["draft_id"])["case"]
    # профиля не было ни в base, ни в active: наблюдение просит новый profile
    assert derive_verdict(attached)["verdict"] == "new_profile"


def test_extend_when_base_profile_exists(published):
    parser_snapshot, snapshot = published
    case = start_case("test.auth", RAW)
    extended = snapshot.model_copy(update={
        "normalization_fields": [
            *snapshot.normalization_fields,
            FieldDefinition(name="extra_field", description="Extra observation", type="string"),
        ],
    }).identified()
    saved = save_draft(extended, parser_release=parser_snapshot.version)
    unsaved_case = start_case("test.auth", RAW)
    assert derive_verdict(unsaved_case, candidate=extended)["verdict"] == "extend"
    assert unsaved_case["form"]["draft_id"] is None
    attached = attach_draft(case["case_id"], saved["draft_id"])["case"]

    assert derive_verdict(attached)["verdict"] == "extend"
    # extend требует черновик — он приложен; ждём только reason
    assert case_status(case["case_id"])["outstanding"] == ["reason"]

    result = build_result(attached)
    assert result.verdict == "extend"
    assert result.draft_id == saved["draft_id"]
    assert mark_submitted(case["case_id"], result)["ok"] is True


def test_form_errors_are_codes(published):
    assert fill_form("absent-case", reason="x")["error"] == "case_not_found"
    case = start_case("test.auth", RAW)
    assert attach_draft(case["case_id"], "absent-draft")["error"] == "normalization_draft_not_found"


def test_case_tools_are_not_exposed_without_explicit_case_binding():
    session = SimpleNamespace(parser_id="test.auth", message="", raw=RAW, work={})
    names = {item.name for item in build_tools(session, include_case_tools=False)}
    assert {"set_case", "case_status", "submit"}.isdisjoint(names)
    default_names = {item.name for item in build_tools(session)}
    assert {"set_case", "case_status", "submit"} <= default_names


@pytest.mark.parametrize("target_mode", ["native", "mp"])
def test_case_tools_reject_other_parser_and_raw_before_any_side_effect(published, target_mode):
    _, snapshot = published
    bound = start_case("test.auth", RAW)
    other_parser = start_case("test.other", RAW)
    other_raw = start_case("test.auth", "Failed 22 host1")
    session = SimpleNamespace(
        parser_id="test.auth",
        message="",
        raw=RAW,
        work={},
        case_id=bound["case_id"],
        saved_drafts=set(),
        latest_saved_draft_id=None,
        allow_save=True,
        candidate=lambda: snapshot,
    )
    tools = {item.name: item for item in build_tools(session, target_mode=target_mode)}

    for wrong in (other_parser, other_raw):
        for name in ("set_case", "case_status", "submit"):
            arguments = {"case_id": wrong["case_id"]}
            if name == "set_case":
                arguments["reason"] = "must not write to another observation"
            rejected = tools[name].invoke(arguments)
            assert rejected["error"] == "case_scope_mismatch"
            assert rejected["expected_case_id"] == bound["case_id"]
            stored = get_case(wrong["case_id"])
            assert stored["status"] == "open"
            assert stored["form"]["reason"] is None
            assert stored["form"]["draft_id"] is None
    assert session.saved_drafts == set()
    assert tools["case_status"].invoke({"case_id": bound["case_id"]})["ok"] is True


def test_case_tools_drive_form_to_submission(published):
    case = start_case("test.auth", RAW)
    tools = {
        item.name: item
        for item in build_tools(SimpleNamespace(
            parser_id="test.auth", message="", raw=RAW, work={}, saved_drafts=set(), allow_save=False,
            case_id=case["case_id"],
            preview=lambda raw, context: {"ok": True, "unused_captures": {"host": "host1"}},
        ))
    }

    incomplete = tools["submit"].invoke({"case_id": case["case_id"]})
    assert incomplete["error"] == "case_form_incomplete"
    assert incomplete["outstanding"] == ["reason"]

    status = tools["case_status"].invoke({"case_id": case["case_id"]})
    assert status["ok"] and status["filled"]["reason"] is False

    filled = tools["set_case"].invoke({"case_id": case["case_id"], "reason": "release covers the row"})
    assert filled["ok"]
    rejected = tools["submit"].invoke({"case_id": case["case_id"]})
    assert rejected["error"] == "case_form_incomplete"
    assert rejected["missing_reasons"] == ["host"]
    assert "unused_capture_reasons" in rejected["recovery"]
    assert "not standalone" in rejected["recovery"]
    assert get_case(case["case_id"])["status"] == "open"

    tools["set_case"].invoke({
        "case_id": case["case_id"],
        "unused_capture_reasons": {"host": "Peer hostname is not required by this normalized profile"},
    })
    done = tools["submit"].invoke({"case_id": case["case_id"]})
    assert done["ok"] and done["case"]["status"] == "submitted"
    # конверт ToolResult доходит до модели тул-результатом
    assert done["schema_version"] == "1.0"
    assert done["case"]["form"]["submitted_result"]["verdict"] == "reuse"


def test_submit_takes_session_draft_and_derives_extend(published):
    parser_snapshot, snapshot = published
    extended = snapshot.model_copy(update={
        "normalization_fields": [
            *snapshot.normalization_fields,
            FieldDefinition(name="extra_field", description="Extra observation", type="string"),
        ],
    }).identified()
    saved = save_draft(extended, parser_release=parser_snapshot.version)
    case = start_case("test.auth", RAW)
    # черновик есть у сессии, но allow_save=False: submit берёт сохранённое, не экономит права
    session = SimpleNamespace(
        parser_id="test.auth", message="", raw=RAW, work={}, case_id=case["case_id"],
        saved_drafts={saved["draft_id"]}, latest_saved_draft_id=saved["draft_id"], allow_save=False,
        candidate=lambda: extended,
    )
    tools = {item.name: item for item in build_tools(session)}
    tools["set_case"].invoke({
        "case_id": case["case_id"], "reason": "profile needs the new field",
        "unused_capture_reasons": {"host": "Peer hostname is not required by this normalized profile"},
    })

    done = tools["submit"].invoke({"case_id": case["case_id"]})
    assert done["ok"] and done["case"]["status"] == "submitted"
    result = done["case"]["form"]["submitted_result"]
    assert result["verdict"] == "extend"
    assert result["draft_id"] == saved["draft_id"]


def test_submit_rejects_attached_candidate_mismatch(published):
    parser_snapshot, snapshot = published
    extended = snapshot.model_copy(update={
        "normalization_fields": [
            *snapshot.normalization_fields,
            FieldDefinition(name="attached_field", description="Attached candidate field", type="string"),
        ],
    }).identified()
    saved = save_draft(extended, parser_release=parser_snapshot.version)
    case = start_case("test.auth", RAW)
    attach_draft(case["case_id"], saved["draft_id"])
    session = SimpleNamespace(
        parser_id="test.auth", message="", raw=RAW, work={}, case_id=case["case_id"],
        saved_drafts=set(), allow_save=False, candidate=lambda: snapshot,
    )
    tools = {item.name: item for item in build_tools(session)}
    tools["set_case"].invoke({
        "case_id": case["case_id"], "reason": "must use one candidate",
        "unused_capture_reasons": {"host": "Peer hostname is not required by this normalized profile"},
    })

    rejected = tools["submit"].invoke({"case_id": case["case_id"]})
    assert rejected["error"] == "case_draft_changed"
    assert rejected["expected_candidate_hash"] == extended.content_hash()
    assert rejected["actual_candidate_hash"] == snapshot.content_hash()
    assert get_case(case["case_id"])["status"] == "open"


def test_submit_uses_unsaved_candidate_without_save_permission(published):
    parser_snapshot, snapshot = published
    extended = snapshot.model_copy(update={
        "normalization_fields": [
            *snapshot.normalization_fields,
            FieldDefinition(name="unsaved_field", description="Controller-only candidate field", type="string"),
        ],
    }).identified()
    case = start_case("test.auth", RAW)
    session = SimpleNamespace(
        parser_id="test.auth", message="", raw=RAW, work={}, case_id=case["case_id"],
        saved_drafts=set(), allow_save=False, candidate=lambda: extended,
    )
    tools = {item.name: item for item in build_tools(session)}
    tools["set_case"].invoke({
        "case_id": case["case_id"], "reason": "validate candidate without saving",
        "unused_capture_reasons": {"host": "Peer hostname is not required by this normalized profile"},
    })

    done = tools["submit"].invoke({"case_id": case["case_id"]})
    assert done["ok"] and done["case"]["status"] == "submitted"
    result = done["case"]["form"]["submitted_result"]
    assert result["verdict"] == "extend"
    assert result["draft_id"] is None
    assert result["normalized"]


def test_cleanup_stale_cases_closes_forgotten_observations(published):
    parser_snapshot, snapshot = published
    case = start_case("test.auth", RAW)
    # база наблюдения ещё текущая: GC не трогает
    assert cleanup_stale_cases() == {"ok": True, "closed": 0}

    extended = snapshot.model_copy(update={
        "normalization_fields": [
            *snapshot.normalization_fields,
            FieldDefinition(name="stale_guard", description="GC observation field", type="string"),
        ],
    }).identified()
    saved = save_draft(extended, parser_release=parser_snapshot.version)
    assert publish_draft(saved["draft_id"], parser_snapshot)["ok"] is True

    # active release ушёл вперёд: забытое open-наблюдение закрывается, как stale-draft
    assert cleanup_stale_cases() == {"ok": True, "closed": 1}
    closed = get_case(case["case_id"])
    assert closed["status"] == "stale"
    assert fill_form(case["case_id"], reason="задним числом")["error"] == "case_stale"

    fresh = start_case("test.auth", RAW)
    assert cleanup_stale_cases() == {"ok": True, "closed": 0}
    assert fresh["base_release"] == 2
    assert get_case(fresh["case_id"])["status"] == "open"


@pytest.mark.mp
def test_mp_formula_profile_is_controller_owned(published, monkeypatch: pytest.MonkeyPatch) -> None:
    from normalization_agent.services.mp import cases as mp_cases

    case = start_case("test.auth", RAW)
    monkeypatch.delenv("MP_SIEM_SDK_PROFILE", raising=False)
    rejected = mp_cases.fill_form(case["case_id"], mp_formula="TEXT = 'raw'")
    assert rejected["error"] == "mp_sdk_config_invalid:MP_SIEM_SDK_PROFILE"

    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    accepted = mp_cases.fill_form(case["case_id"], mp_formula="TEXT = 'raw'")
    assert accepted["ok"]
    stored = get_case(case["case_id"])
    assert stored["form"]["mp_profile"] == "mp_siem_28.0"
