"""Форма наблюдения (Case): деривация вердикта и submit-гейт (DESIGN_case-form).

Без БД — доменные инварианты формы; с БД — протокол через тулы: start →
заполнение → submit, включая unknown и extend с обязательным report.
"""
import pytest
from pydantic import ValidationError

from parser_agent.domain import CaseForm, ObservationCase, ParserResponse, ResearchReport, StructureNode
from tests.examples.cisco_registry import publish_cisco


def test_submitted_status_requires_response():
    with pytest.raises(ValidationError, match="submitted case requires response"):
        ObservationCase(case_id="c1", raw="x", base_release=0, status="submitted")


def test_response_requires_submitted_status():
    form = CaseForm.model_construct(submitted_response=object())
    with pytest.raises(ValidationError, match="response requires submitted status"):
        ObservationCase(case_id="c1", raw="x", base_release=0, status="open", form=form)


def test_fresh_form_is_empty_and_open():
    case = ObservationCase(case_id="c1", raw="x", base_release=3)
    assert case.status == "open"
    assert case.form == CaseForm()


# ── протокол через тулы (БД) ──────────────────────────────────────────────────


@pytest.fixture
def cisco(postgres_registry):
    publish_cisco()
    return postgres_registry


def covered_raw(registry):
    return registry.load_active().parsers[0].evidence[0].raw


def report_matching(parser):
    """Report с output contract, совпадающим с executable record_schema."""
    return ResearchReport(
        essence="Наблюдаемая ASA-запись с известным output contract",
        structure=[
            StructureNode(path="$", format="Одна RAW строка", confidence="observed"),
            *[StructureNode(path=field.source, format="Наблюдаемое значение", confidence="observed")
              for field in parser.record_schema],
        ],
        record_schema=parser.record_schema,
    )


@pytest.mark.acceptance
def test_reuse_flow_derives_decision_from_dispatch(cisco):
    from parser_agent.agent.tools import case_status, set_case, submit

    raw = covered_raw(cisco)
    parser_id = cisco.load_active().parsers[0].parser_id
    started = cisco.start_case(raw)
    case_id = started["case_id"]

    preview = case_status.invoke({"case_id": case_id})
    assert preview["verdict_preview"] == {"decision": "reuse", "parser_id": parser_id, "dispatch_status": "covered"}
    assert set(preview["outstanding"]) == {"log_description", "reason"}
    assert "set_case" in preview["next_action"]

    incomplete = submit.invoke({"case_id": case_id})
    assert incomplete["ok"] is False and incomplete["error"] == "case_form_incomplete"

    filled = set_case.invoke({"case_id": case_id, "log_description": "ASA deny line", "reason": "dispatch covered"})
    assert filled["ok"] is True
    assert filled["outstanding"] == [] and "submit(" in filled["next_action"]
    assert "case" not in filled and filled["workspace"]["base_release"] == 1

    ready = case_status.invoke({"case_id": case_id})
    assert ready["outstanding"] == [] and "submit(" in ready["next_action"]

    done = submit.invoke({"case_id": case_id})
    assert done["ok"] is True and done["submitted"] is True
    assert done["decision"] == "reuse" and done["parser_id"] == parser_id
    assert cisco.case_was_submitted(case_id, ParserResponse.model_validate(done["response"]))

    again = submit.invoke({"case_id": case_id})
    assert again["ok"] is False and again["error"] == "case_already_submitted"


@pytest.mark.acceptance
def test_case_tools_reject_other_case_before_any_side_effect(cisco):
    from parser_agent.agent import tools

    raw = covered_raw(cisco)
    current = cisco.start_case(raw)["case_id"]
    other = cisco.start_case(raw)["case_id"]
    before = cisco.get_case(other)
    calls = [
        (tools.set_case, {"case_id": other, "log_description": "cross-case", "reason": "forbidden"}),
        (tools.case_status, {"case_id": other}),
        (tools.submit, {"case_id": other}),
        (tools.save_draft, {"case_id": other}),
        (tools.preview_draft, {"case_id": other}),
        (tools.remove_components, {"case_id": other, "prune_unused": True}),
        (tools.validate_draft, {"case_id": other}),
        (tools.publish_draft, {"case_id": other}),
    ]
    with tools.bind_observation_case(current):
        for tool, arguments in calls:
            rejected = tool.invoke(arguments)
            assert rejected["ok"] is False, tool.name
            assert rejected["error"] == "case_scope_mismatch", tool.name
            assert rejected["expected_case_id"] == current
        accepted = tools.set_case.invoke({"case_id": current, "log_description": "own case", "reason": "allowed"})
        assert accepted["ok"] is True
    assert cisco.get_case(other) == before
    assert cisco.load_active().version == 1


@pytest.mark.acceptance
def test_unknown_flow_requires_blocking_feedback_before_submit(cisco):
    from parser_agent.agent.tools import feedback, set_case, submit

    raw = "totally unstructured line with no format at all"
    case_id = cisco.start_case(raw)["case_id"]

    preview = cisco.case_status(case_id)
    assert preview["verdict_preview"] == {"decision": "unknown", "parser_id": None, "dispatch_status": "unknown"}

    set_case.invoke({"case_id": case_id, "log_description": "Unrecognised line", "reason": "no parser covers it"})
    blocked = submit.invoke({"case_id": case_id})
    assert blocked["ok"] is False and blocked["error"] == "missing_unknown_feedback"

    reported = feedback.invoke({
        "action": "report", "category": "insufficient_evidence", "summary": "format not covered",
        "evidence": [raw], "blocking": True,
    })
    assert reported["ok"] is True

    done = submit.invoke({"case_id": case_id})
    assert done["ok"] is True and done["decision"] == "unknown" and done["parser_id"] is None


@pytest.mark.acceptance
def test_extend_flow_derives_extend_and_requires_report(cisco):
    from parser_agent.agent.tools import save_draft, set_case, submit

    snapshot = cisco.load_active()
    raw = snapshot.parsers[0].evidence[0].raw
    parser = snapshot.parsers[0]
    case_id = cisco.start_case(raw)["case_id"]

    revised = parser.model_copy(update={"description": "Extended after the case started"})
    saved = save_draft.invoke({"parsers": [revised.model_dump(mode="json")], "case_id": case_id})
    assert saved["ok"] is True and saved["case_attached"] is True
    published = cisco.publish_draft(saved["draft_id"])
    assert published["ok"] is True

    preview = cisco.case_status(case_id)
    assert preview["verdict_preview"]["decision"] == "extend"
    assert "report" in preview["outstanding"]

    set_case.invoke({"case_id": case_id, "log_description": "ASA deny line", "reason": "branch extended"})
    without_report = submit.invoke({"case_id": case_id})
    assert without_report["error"] == "case_form_incomplete" and "report" in without_report["outstanding"]

    set_case.invoke({"case_id": case_id, "report": report_matching(parser).model_dump(mode="json")})
    done = submit.invoke({"case_id": case_id})
    assert done["ok"] is True and done["decision"] == "extend" and done["parser_id"] == parser.parser_id

    stored = cisco.get_case(case_id)
    assert stored["status"] == "submitted"
    assert stored["form"]["draft_id"] == saved["draft_id"]
    assert stored["form"]["submitted_response"]["decision"] == "extend"


@pytest.mark.acceptance
def test_report_section_repairs_schema_mismatch_without_resent_report(cisco):
    """Секция report_record_schema чинит output contract точечно (фаза 4-lite):
    гейт называет расходящиеся поля, ретрай не переотправляет весь отчёт."""
    from parser_agent.agent.tools import set_case, submit

    parser = cisco.load_active().parsers[0]
    case_id = cisco.start_case(parser.evidence[0].raw)["case_id"]
    broken = report_matching(parser)
    dropped = broken.record_schema[-1]
    broken = broken.model_copy(update={"record_schema": broken.record_schema[:-1]})

    set_case.invoke({"case_id": case_id, "log_description": "ASA deny line", "reason": "contract check"})
    set_case.invoke({"case_id": case_id, "report": broken.model_dump(mode="json")})
    rejected = submit.invoke({"case_id": case_id})
    assert rejected["ok"] is False and rejected["error"] == "research_schema_mismatch"
    assert rejected["details"] == {"missing": [dropped.name], "extra": [], "conflicting": []}

    repaired = set_case.invoke({
        "case_id": case_id,
        "report_record_schema": [item.model_dump(mode="json") for item in parser.record_schema],
    })
    assert repaired["ok"] is True
    stored = cisco.get_case(case_id)
    assert stored["form"]["report"]["essence"] == broken.essence  # merge: остальные секции целы

    done = submit.invoke({"case_id": case_id})
    assert done["ok"] is True and done["decision"] == "reuse"


@pytest.mark.acceptance
def test_report_section_without_report_is_rejected(cisco):
    from parser_agent.agent.tools import set_case

    parser = cisco.load_active().parsers[0]
    case_id = cisco.start_case(parser.evidence[0].raw)["case_id"]
    orphan = set_case.invoke({
        "case_id": case_id,
        "report_record_schema": [item.model_dump(mode="json") for item in parser.record_schema],
    })
    assert orphan["ok"] is False and orphan["error"] == "report_section_without_report"


@pytest.mark.acceptance
def test_coordinated_formula_is_required_alongside_extraction(cisco):
    from parser_agent.agent.tools import case_status, set_case

    raw = covered_raw(cisco)
    case_id = cisco.start_case(raw)["case_id"]
    set_case.invoke({
        "case_id": case_id,
        "log_description": "Covered observation",
        "reason": "coordinated reuse",
        "coordinated": True,
    })
    outstanding = case_status.invoke({"case_id": case_id})["outstanding"]
    assert "coordinated_extraction" in outstanding
    assert "mp_formula" in outstanding

    set_case.invoke({"case_id": case_id, "mp_formula": "TEXT = 'example'"})
    outstanding = case_status.invoke({"case_id": case_id})["outstanding"]
    assert "coordinated_extraction" in outstanding
    assert "mp_formula" not in outstanding
    assert cisco.get_case(case_id)["form"]["mp_formula"] == "TEXT = 'example'"

    assert set_case.invoke({"case_id": case_id, "coordinated": False})["ok"]
    ordinary = cisco.get_case(case_id)["form"]
    assert ordinary["coordinated_extraction"] is None
    assert ordinary["mp_formula"] == "TEXT = 'example'"


@pytest.mark.acceptance
def test_form_tools_reject_missing_and_unknown_case(cisco):
    from parser_agent.agent.tools import case_status, set_case, submit

    for tool in (case_status, set_case, submit):
        arguments = {"case_id": "missing-case"}
        if tool is set_case:
            arguments["reason"] = "noop"
        result = tool.invoke(arguments)
        assert result["ok"] is False and result["error"] == "case_not_found"
