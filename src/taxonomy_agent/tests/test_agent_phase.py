import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import ValidationError

from taxonomy_agent.agent.loop import run_suggest
from taxonomy_agent.agent.session import TaxonomySession
from taxonomy_agent.agent.tools import build_tools
from taxonomy_agent.domain.models.case import CaseForm
from taxonomy_agent.domain.models.mapping import MappingDefinition, TaxonomyObservation
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.cases import TaxonomyCaseService
from taxonomy_agent.services.research import get_research
from taxonomy_agent.services.runtime import TaxonomyService
from taxonomy_agent.services.workbench import TaxonomyWorkbench


def _inspection(observation: TaxonomyObservation) -> dict:
    return {
        "ok": True,
        "errors": [],
        "parser": {
            "parser_id": observation.parser.parser_id,
            "family": observation.parser.family,
            "description": observation.event_description,
            "parser_release": observation.parser.parser_release,
            "normalization_release": observation.parser.normalization_release,
        },
        "normalization": {
            "ok": True,
            "parser_id": observation.parser.parser_id,
            "normalized": {field.name: field.value for field in observation.normalized},
            "lineage": [field.lineage.model_dump(mode="json") for field in observation.normalized],
            "unused_captures": {item.name: item.value for item in observation.unused_captures},
            "errors": [],
        },
        "field_metadata": [{
            "name": field.name,
            "type": field.type,
            "description": field.description,
        } for field in observation.normalized],
        "observation": observation.model_dump(mode="json"),
    }


def _patch_inspection(monkeypatch, service: TaxonomyService, observation: TaxonomyObservation) -> None:
    monkeypatch.setattr(service, "inspect_normalization", lambda *args, **kwargs: _inspection(observation))


def _response(decision: str, parser_id: str, state_hash: str) -> AIMessage:
    return AIMessage(content=json.dumps({
        "decision": decision,
        "parser_id": parser_id,
        "reason": "The complete mapping passes exact evidence, normalized coverage and MP SIEM validation.",
        "state_hash": state_hash,
        "limitations": [],
        "unused_normalized_reasons": {},
    }))


def test_domain_response_and_case_form_contracts():
    with pytest.raises(ValidationError):
        CaseForm.model_validate({"verdict": "new_mapping"})
    with pytest.raises(ValidationError, match="state_hash"):
        from taxonomy_agent.domain.models.response import TaxonomyResponse
        TaxonomyResponse(decision="new_mapping", parser_id="cisco.test", reason="unproven")
    with pytest.raises(ValidationError, match="limitations"):
        from taxonomy_agent.domain.models.response import TaxonomyResponse
        TaxonomyResponse(decision="blocked", parser_id="cisco.test", reason="missing evidence")


def test_workbench_derives_new_mapping_and_single_submit(
    taxonomy_service: TaxonomyService,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
):
    cases = TaxonomyCaseService(taxonomy_service)
    case = cases.start_case(observation.parser.parser_id, observation.raw_evidence)
    workbench = TaxonomyWorkbench(taxonomy, observation)
    assert workbench.validate()["ok"] is False
    assert workbench.upsert_mapping(definition.model_dump(mode="json"))["ok"] is True
    candidate = workbench.candidate()
    replacement = definition.model_copy(update={
        "unused_normalized_reasons": {
            **definition.unused_normalized_reasons,
            "event_message": "The full message remains upstream because automatic MP SIEM fields are forbidden.",
        },
    })
    replaced = workbench.upsert_mapping(replacement.model_dump(mode="json"))
    assert replaced["ok"] is True
    assert replaced["replaced"] is True
    assert len(workbench.candidate().mappings) == 1
    assert workbench.candidate().content_hash != candidate.content_hash
    candidate = workbench.candidate()
    validation = workbench.validate()
    preview = workbench.preview()
    assert validation["ok"] is True
    assert preview["ok"] is True
    derived = cases.derive_verdict(case, candidate=candidate, observation=observation, validation=validation, preview=preview)
    assert derived["verdict"] == "new_mapping"
    assert "verdict" not in CaseForm.model_fields
    incomplete = cases.submit(
        case["case_id"], candidate=candidate, observation=observation, validation=validation, preview=preview,
    )
    assert incomplete["error"] == "taxonomy_case_form_incomplete"
    assert cases.fill_form(case["case_id"], parser_id=observation.parser.parser_id, reason="Exact evidence passes.")["ok"]
    submitted = cases.submit(
        case["case_id"], candidate=candidate, observation=observation, validation=validation, preview=preview,
    )
    assert submitted["ok"] is True, submitted
    assert submitted["result"]["verdict"] == "new_mapping"
    assert submitted["result"]["draft_id"] is None
    assert submitted["case"]["research_id"] is None
    second = cases.submit(
        case["case_id"], candidate=candidate, observation=observation, validation=validation, preview=preview,
    )
    assert second["error"] == "taxonomy_case_already_submitted"
    status = cases.case_status(case["case_id"], candidate=candidate, observation=observation, validation=validation, preview=preview)
    assert status["workspace"]["verdict"] == "new_mapping"
    assert status["workspace"]["state_hash"] == candidate.content_hash
    assert status["outstanding"] == []


def test_case_derivation_reuse_extend_blocked_and_optimistic_draft_guard(
    taxonomy_service: TaxonomyService,
    candidate: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    saved = taxonomy_service.save_draft(candidate, normalization_release=1)
    assert taxonomy_service.publish_draft(saved["draft_id"])["ok"] is True
    active = taxonomy_service.load_active()
    cases = TaxonomyCaseService(taxonomy_service)
    case = cases.start_case(observation.parser.parser_id, observation.raw_evidence)
    workbench = TaxonomyWorkbench(active, observation)
    validation = workbench.validate()
    preview = workbench.preview()
    assert cases.derive_verdict(
        case, candidate=active, observation=observation, validation=validation, preview=preview,
    )["verdict"] == "reuse"
    changed_definition = active.mappings[0].model_copy(update={
        "unused_normalized_reasons": {
            **active.mappings[0].unused_normalized_reasons,
            "event_message": "Retained upstream because the automatic body target is forbidden by MP SIEM.",
        },
    })
    changed = active.model_copy(update={
        "version": 0, "mappings": [changed_definition], "content_hash": "",
    }).identified()
    changed_workbench = TaxonomyWorkbench(active, observation)
    changed_workbench.work = changed.model_dump(mode="json")
    changed_validation = changed_workbench.validate()
    changed_preview = changed_workbench.preview()
    assert cases.derive_verdict(
        case, candidate=changed, observation=observation, validation=changed_validation, preview=changed_preview,
    )["verdict"] == "extend"
    assert cases.derive_verdict(
        case,
        candidate=changed,
        observation=observation,
        validation={"ok": False, "state_hash": changed.content_hash, "issues": ["mapping_evidence_mismatch:0"]},
        preview=changed_preview,
    )["verdict"] == "blocked"
    assert cases.fill_form(
        case["case_id"], parser_id=observation.parser.parser_id, draft_id=saved["draft_id"],
    )["ok"] is True
    conflict = cases.fill_form(
        case["case_id"],
        parser_id=observation.parser.parser_id,
        reason="concurrent writer",
        expected_draft_id="different-draft",
        check_draft_unchanged=True,
    )
    assert conflict["error"] == "taxonomy_case_draft_changed"
    assert conflict["actual_draft_id"] == saved["draft_id"]


def test_workbench_rejects_mutated_evidence_observation(
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
):
    workbench = TaxonomyWorkbench(taxonomy, observation)
    fields = [
        item.model_copy(update={"description": "invented metadata"})
        if index == 0 else item
        for index, item in enumerate(observation.normalized)
    ]
    changed = observation.model_copy(update={"normalized": fields})
    mutated = definition.model_copy(update={
        "evidence": [definition.evidence[0].model_copy(update={"input": changed})],
    })
    rejected = workbench.upsert_mapping(mutated.model_dump(mode="json"))
    assert rejected["ok"] is False
    assert rejected["error"] == "taxonomy_observation_mismatch"
    assert workbench.definition() is None


def test_tool_surface_full_search_and_compact_invalid_arguments(
    taxonomy_service: TaxonomyService,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    session = TaxonomySession(
        "test", observation.raw_evidence, observation, taxonomy,
        run_id="run-tools", case_id=None, inspection=_inspection(observation),
    )
    tools = {tool.name: tool for tool in build_tools(session, taxonomy_service, include_case_tools=False)}
    assert "save_draft" not in tools
    assert "publish_draft" not in tools
    assert "set_case" not in tools
    assert tools["upsert_mapping"].mutates is True
    assert tools["preview_mapping"].mutates is False
    inspected = tools["inspect_normalization"].invoke({})
    assert inspected["normalization"]["normalized"]["event_action"] == "deny"
    assert inspected["observation"]["normalized"]
    found = tools["search_taxonomy"].invoke({"query": "source endpoint", "mode": "exact", "limit": 1000})
    assert found["ok"] is True
    assert found["indexed"] == 666
    everything = tools["search_taxonomy"].invoke({"query": "", "mode": "exact", "limit": 1000})
    assert everything["indexed"] == 666
    assert len(everything["items"]) == 666
    invalid = tools["get_taxonomy_field"].invoke({})
    assert isinstance(invalid, ToolMessage)
    payload = json.loads(invalid.content)
    assert payload["error"] == "invalid_tool_arguments"
    assert payload["exception_type"] == "ValidationError"
    assert len(payload["invalid_parameters"]) == 1
    assert "validation_errors" not in payload


def test_case_less_fake_model_returns_reasons_without_guessing_case_id(
    taxonomy_service: TaxonomyService,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
    monkeypatch,
):
    _patch_inspection(monkeypatch, taxonomy_service, observation)
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {tool.name: tool for tool in captured["tools"]}
            assert not {"set_case", "case_status", "submit"}.intersection(tools)
            assert tools["upsert_mapping"].invoke({"mapping": definition.model_dump(mode="json")})["ok"]
            validation = tools["validate_draft"].invoke({})
            return {"messages": [_response("new_mapping", observation.parser.parser_id, validation["state_hash"])]}

    def create(model, tools, system_prompt, middleware=None, **_):
        captured["tools"] = tools
        return FakeAgent()

    result = run_suggest(
        taxonomy_service,
        observation.parser.parser_id,
        observation.raw_evidence,
        agent_factory=create,
        model_factory=lambda: object(),
    )
    assert result["ok"] is True, result
    assert result["case"] is None
    assert result["response"]["decision"] == "new_mapping"
    assert result["response"]["reason"]
    assert "draft" not in result


def test_fake_model_end_to_end_submits_saves_without_publish_and_rejects_other_research(
    taxonomy_service: TaxonomyService,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
    monkeypatch,
):
    _patch_inspection(monkeypatch, taxonomy_service, observation)

    def execute(case_id: str, *, foreign_research: bool = False) -> dict:
        captured = {}

        class FakeAgent:
            def invoke(self, payload, config=None):
                tools = {tool.name: tool for tool in captured["tools"]}
                assert tools["upsert_mapping"].invoke({"mapping": definition.model_dump(mode="json")})["ok"]
                assert tools["preview_mapping"].invoke({})["ok"] is True
                validation = tools["validate_draft"].invoke({"detail": "full"})
                assert validation["ok"] is True
                filled = tools["set_case"].invoke({"case_id": case_id, "reason": "Exact evidence passes."})
                if not filled["ok"]:
                    assert filled["error"] == "taxonomy_case_already_submitted", filled
                submitted = tools["submit"].invoke({"case_id": case_id})
                if not submitted["ok"]:
                    assert submitted["error"] in {
                        "taxonomy_case_already_submitted", "taxonomy_case_scope_forbidden",
                    }, submitted
                if foreign_research:
                    attached = TaxonomyCaseService(taxonomy_service).attach_research(case_id, 999999)
                    assert attached["ok"] is True
                return {"messages": [_response("new_mapping", observation.parser.parser_id, validation["state_hash"])]}

        def create(model, tools, system_prompt, middleware=None, **_):
            captured["tools"] = tools
            return FakeAgent()

        return run_suggest(
            taxonomy_service,
            observation.parser.parser_id,
            observation.raw_evidence,
            case_id=case_id,
            allow_save=True,
            agent_factory=create,
            model_factory=lambda: object(),
        )

    winning_case = taxonomy_service.start_case(observation.parser.parser_id, observation.raw_evidence)
    result = execute(winning_case["case_id"])
    assert result["ok"] is True, result
    assert result["case"]["status"] == "submitted"
    assert result["case"]["form"]["submitted_result"]["verdict"] == "new_mapping"
    assert result["case"]["form"]["submitted_result"]["unused_normalized_reasons"]
    assert result["response"]["unused_normalized_reasons"]
    assert result["case"]["research_id"] == result["research_id"]
    assert result["draft"]["draft_id"]
    assert "publish" not in result
    assert taxonomy_service.get_draft(result["draft"]["draft_id"])["status"] == "draft"
    assert taxonomy_service.load_active().version == 0
    assert get_research(result["research_id"])["status"] == "completed"

    losing_case = taxonomy_service.start_case(observation.parser.parser_id, observation.raw_evidence)
    rejected = execute(losing_case["case_id"], foreign_research=True)
    assert rejected["ok"] is False
    assert rejected["error"] == "taxonomy_case_form_incomplete", rejected
    assert rejected["case"]["status"] == "submitted"
    assert rejected["case"]["research_id"] == 999999
    assert "draft" not in rejected
