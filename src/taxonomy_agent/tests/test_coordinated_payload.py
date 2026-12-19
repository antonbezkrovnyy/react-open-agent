"""Neutral coordinated event payload, scoped case requirements and 28.0 prompt guidance."""

import pytest

from taxonomy_agent.agent.prompts import prompt_hash, system_prompt
from taxonomy_agent.domain.models.case import CaseForm
from taxonomy_agent.domain.models.coordinated import COORDINATED_RUBACKUP_PARSER_ID, CoordinatedEventPayload
from taxonomy_agent.services.cases import TaxonomyCaseService
from conftest import PARSER_ID


def event() -> CoordinatedEventPayload:
    return CoordinatedEventPayload(
        event_kind="pool_group_deleted",
        actor="account",
        account_name="account_name",
        operation="delete",
        object_kind="pool_group",
        result="success",
        product="Astra RuBackup",
        source_category="backup_server",
        importance="informational",
        event_source="event_source",
        source_ip="source_ip",
        event_time="event_time",
    )


def test_neutral_event_payload_is_closed_and_has_no_mp_assignments():
    payload = event().model_dump(mode="json")
    assert payload["operation"] == "delete"
    assert payload["source_category"] == "backup_server"
    assert "action" not in payload
    assert "object" not in payload
    assert "event_src.vendor" not in payload
    with pytest.raises(ValueError):
        CoordinatedEventPayload(**{**payload, "action": "remove"})


def test_coordinated_event_is_required_only_for_scoped_case(taxonomy_service, taxonomy):
    cases = TaxonomyCaseService(taxonomy_service, target_mode="coordinated")
    case = {"parser_id": COORDINATED_RUBACKUP_PARSER_ID}
    verdict = {"verdict": "new_mapping"}

    _, outstanding = cases._progress(case, CaseForm(), taxonomy, None, verdict)
    assert "coordinated_event" in outstanding
    assert "mp_formula" in outstanding

    filled, outstanding = cases._progress(
        case,
        CaseForm(reason="Neutral event facts reviewed", coordinated_event=event(), mp_formula="TEXT = 'example'"),
        taxonomy,
        None,
        verdict,
    )
    assert filled["coordinated_event"] is True
    assert outstanding == []


def test_coordinated_event_rejects_other_parser_scope(taxonomy_service):
    cases = TaxonomyCaseService(taxonomy_service)
    case = cases.start_case(PARSER_ID, "raw")
    rejected = cases.fill_form(
        case["case_id"],
        parser_id=PARSER_ID,
        coordinated_event=event(),
    )
    assert rejected["ok"] is False
    assert rejected["error"] == "taxonomy_coordinated_scope_forbidden"

    accepted = cases.fill_form(case["case_id"], parser_id=PARSER_ID, mp_formula="TEXT = 'example'")
    assert accepted["ok"] is True
    assert accepted["case"]["form"]["mp_formula"] == "TEXT = 'example'"


def test_28_prompt_changes_only_reference_dependent_guidance():
    legacy = system_prompt()
    selected = system_prompt("mp_siem_28.0")
    assert "all 666 documents" in legacy
    assert "datafield1..10" in legacy
    assert "all 923 documents" in selected
    assert "datafield1..20" in selected
    assert "all 666 documents" not in selected
    assert "datafield1..10" not in selected
    assert prompt_hash(legacy) != prompt_hash(selected)
