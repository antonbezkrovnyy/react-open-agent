import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.errors import GraphRecursionError
from pydantic import ValidationError

from agent_core.limits import check_agent_limits
from taxonomy_agent.agent import TAXONOMY_AGENT_RECURSION_LIMIT
from taxonomy_agent.agent.limits import agent_limits
from taxonomy_agent.agent.loop import run_suggest
from taxonomy_agent.agent.middleware import _error_code
from taxonomy_agent.agent.session import TaxonomySession
from taxonomy_agent.agent.tools import build_tools
from taxonomy_agent.domain.models.case import CaseForm
from taxonomy_agent.domain.models.mapping import MappingDefinition, TaxonomyObservation
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.cases import TaxonomyCaseService
from taxonomy_agent.services.research import get_research
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy
from taxonomy_agent.services.workbench import TaxonomyWorkbench


pytestmark = [pytest.mark.mp, pytest.mark.reference_mp_siem_8_0]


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


def _patch_inspection(monkeypatch, service: RuntimeMpTaxonomy, observation: TaxonomyObservation) -> None:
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


def test_extended_default_research_budget(monkeypatch):
    for name in (
        "TAXONOMY_AGENT_MAX_MODEL_CALLS",
        "TAXONOMY_AGENT_MAX_TOOL_CALLS",
        "TAXONOMY_AGENT_DEADLINE_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    assert TAXONOMY_AGENT_RECURSION_LIMIT == 400
    assert agent_limits() == {
        "max_model_calls": 160,
        "max_tool_calls": 400,
        "deadline_seconds": 3600,
    }


@pytest.mark.parametrize(("override", "expected"), [
    ({"max_model_calls": 0}, "agent_model_call_limit"),
    ({"max_tool_calls": 0}, "agent_tool_call_limit"),
    ({"deadline_seconds": 0}, "agent_deadline_exceeded"),
])
def test_loop_budget_error_emitters(override, expected):
    limits = {"max_model_calls": 10, "max_tool_calls": 10, "deadline_seconds": 3600, **override}
    metrics = {
        "model_calls": 1 if expected == "agent_model_call_limit" else 0,
    }
    tool_calls = 1 if expected == "agent_tool_call_limit" else 0

    with pytest.raises(RuntimeError, match=f"^{expected}$"):
        check_agent_limits(metrics, tool_calls, 0, limits)


def test_tool_error_catalog_emitters(
    taxonomy_service: RuntimeMpTaxonomy,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    session = TaxonomySession(
        "task",
        observation.raw_evidence,
        observation,
        taxonomy,
        run_id="run-tool-errors",
        case_id=None,
    )
    tools = {tool.name: tool for tool in build_tools(session, taxonomy_service)}

    unknown = tools["explain"].invoke({"error_code": "not.a.real.error"})
    assert unknown["error"] == "unknown_error_code"
    assert unknown["recovery"]
    assert _error_code(RuntimeError("unexpected provider failure")) == "tool_execution_failed"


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
    taxonomy_service: RuntimeMpTaxonomy,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
):
    cases = TaxonomyCaseService(taxonomy_service)
    case = cases.start_case(observation.parser.parser_id, observation.raw_evidence)
    workbench = TaxonomyWorkbench(taxonomy, observation)
    empty_validation = workbench.validate()
    assert empty_validation["ok"] is False
    assert empty_validation["issues"] == ["taxonomy_mapping_missing"]
    assert workbench.preview()["error"] == "taxonomy_mapping_missing"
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
    invalid_validation = cases.submit(
        case["case_id"],
        candidate=candidate,
        observation=observation,
        validation={"ok": False, "state_hash": candidate.content_hash},
        preview=preview,
    )
    assert invalid_validation["error"] == "taxonomy_case_validation_required"
    assert cases.fill_form("missing-case", parser_id=observation.parser.parser_id)["error"] == "taxonomy_case_not_found"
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


def test_mp_submit_requires_complete_formula(
    taxonomy_service: RuntimeMpTaxonomy,
    candidate: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    cases = TaxonomyCaseService(taxonomy_service, target_mode="mp")
    case = cases.start_case(observation.parser.parser_id, observation.raw_evidence)
    workbench = TaxonomyWorkbench(candidate, observation)
    validation = workbench.validate()
    preview = workbench.preview()
    assert cases.fill_form(case["case_id"], parser_id=observation.parser.parser_id, reason="Exact evidence passes.")["ok"]
    incomplete = cases.submit(
        case["case_id"], candidate=candidate, observation=observation, validation=validation, preview=preview,
    )
    assert incomplete["error"] == "taxonomy_case_form_incomplete"
    assert incomplete["outstanding"] == ["mp_formula"]
    assert cases.fill_form(
        case["case_id"],
        parser_id=observation.parser.parser_id,
        mp_formula="TEXT = 'example'",
    )["ok"]
    submitted = cases.submit(
        case["case_id"], candidate=candidate, observation=observation, validation=validation, preview=preview,
    )
    assert submitted["ok"] is True, submitted


def test_case_derivation_reuse_extend_blocked_and_optimistic_draft_guard(
    taxonomy_service: RuntimeMpTaxonomy,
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


def test_case_becomes_stale_after_active_publication(
    taxonomy_service: RuntimeMpTaxonomy,
    candidate: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    cases = TaxonomyCaseService(taxonomy_service)
    case = cases.start_case(observation.parser.parser_id, observation.raw_evidence)
    saved = taxonomy_service.save_draft(candidate, normalization_release=1)
    assert taxonomy_service.publish_draft(saved["draft_id"])["ok"] is True

    stale = cases.fill_form(case["case_id"], parser_id=observation.parser.parser_id, reason="Too late")

    assert stale["error"] == "taxonomy_case_stale"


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


def test_workbench_preserves_custom_evidence_and_bounds_mapping_search(
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
):
    workbench = TaxonomyWorkbench(taxonomy, observation)
    custom = definition.model_dump(mode="json")
    custom["evidence"] = [custom["evidence"][0], custom["evidence"][0]]
    assert workbench.upsert_mapping(custom)["ok"] is True
    stored = workbench.definition()
    assert stored is not None
    assert len(stored.evidence) == 2
    assert [case.model_dump(mode="json") for case in stored.evidence] == custom["evidence"]

    for index in range(4):
        other = definition.model_copy(update={
            "parser_id": f"cisco.other{index}.first_hit.asa_host",
            "normalization_release": index + 2,
        })
        workbench.work["mappings"].append(other.model_dump(mode="json"))
    workbench.work["content_hash"] = ""
    scoped = workbench.search_mappings()
    assert scoped["total"] == 1
    limited = workbench.search_mappings(parser_id="", limit=3)
    assert limited["total"] == 5
    assert len(limited["items"]) == 3
    assert limited["truncated"] is True
    assert all("definition" not in item for item in limited["items"])
    full = workbench.search_mappings(parser_id="", limit=3, detail="full")
    assert len(full["items"]) == 3
    assert all("definition" in item for item in full["items"])


def test_workbench_prefers_observation_release_for_definition_and_ranking(
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
):
    workbench = TaxonomyWorkbench(taxonomy, observation)
    assert workbench.upsert_mapping(definition.model_dump(mode="json"))["ok"] is True
    stale = definition.model_copy(update={"normalization_release": 999})
    workbench.work["mappings"].insert(0, stale.model_dump(mode="json"))
    workbench.work["content_hash"] = ""
    current = workbench.definition()
    assert current is not None
    assert current.normalization_release == observation.parser.normalization_release
    found = workbench.search_mappings(detail="full")
    assert found["total"] == 2
    assert found["items"][0]["releases"]["normalization_release"] == observation.parser.normalization_release
    assert found["items"][0]["sources"]


def test_workbench_scope_error_returns_expected_and_actual_taxonomy(
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
):
    workbench = TaxonomyWorkbench(taxonomy, observation)
    rejected = workbench.upsert_mapping(definition.model_copy(update={"taxonomy": "other"}).model_dump(mode="json"))
    assert rejected["error"] == "taxonomy_mapping_scope_forbidden"
    assert rejected["expected_taxonomy"] == taxonomy.taxonomy
    assert rejected["actual_taxonomy"] == "other"


def test_tool_surface_compact_defaults_preserve_full_access(
    taxonomy_service: RuntimeMpTaxonomy,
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
    assert "mapping_skeleton" not in tools
    assert "set_case" not in tools
    assert tools["upsert_mapping"].mutates is True
    assert tools["preview_mapping"].mutates is False

    inspected = tools["inspect_normalization"].invoke({})
    assert set(inspected) == {"schema_version", "ok", "parser", "negative_evidence", "observation"}
    assert inspected["parser"] == _inspection(observation)["parser"]
    assert inspected["negative_evidence"] == []
    compact_observation = inspected["observation"]
    assert set(compact_observation) == {"event_description", "normalized", "unused_captures", "context"}
    assert all(set(field) == {"name", "type", "description", "value", "allowed_values"}
               for field in compact_observation["normalized"])
    assert "lineage" not in json.dumps(compact_observation)
    assert "raw_evidence" not in compact_observation
    with_raw = tools["inspect_normalization"].invoke({"include_raw": True})
    assert with_raw["observation"]["raw_evidence"] == observation.raw_evidence
    full_inspection = tools["inspect_normalization"].invoke({"detail": "full"})
    assert full_inspection["observation"] == observation.model_dump(mode="json")
    assert all("lineage" in field for field in full_inspection["observation"]["normalized"])
    assert full_inspection["normalization"]["normalized"]["event_action"] == "deny"
    assert full_inspection["field_metadata"] == _inspection(observation)["field_metadata"]
    assert full_inspection["negative_evidence"] == []
    compact_size = len(json.dumps(inspected, ensure_ascii=False))
    full_size = len(json.dumps(full_inspection, ensure_ascii=False))
    assert compact_size < full_size * 0.8
    action_metadata = next(item for item in session.inspection["field_metadata"] if item["name"] == "event_action")
    action_metadata["allowed_values"] = ["deny", "permit"]
    with_domain = tools["inspect_normalization"].invoke({})
    action = next(item for item in with_domain["observation"]["normalized"] if item["name"] == "event_action")
    assert action["allowed_values"] == ["deny", "permit"]

    found = tools["search_taxonomy"].invoke({"query": "source endpoint", "mode": "exact", "limit": 1000})
    assert found["ok"] is True
    assert found["indexed"] == 666
    assert all(set(item) == {
        "id", "kind", "name", "description", "description_en", "aliases", "metadata", "score", "exact_score", "semantic_score",
    } for item in found["items"])
    everything = tools["search_taxonomy"].invoke({
        "query": "", "mode": "exact", "limit": 1000, "detail": "full",
    })
    assert everything["indexed"] == 666
    assert len(everything["items"]) == 666
    assert all({"text", "content_hash", "metadata"} <= item.keys() for item in everything["items"])

    compact_guidelines = tools["get_mapping_guidelines"].invoke({})["guidelines"]
    assert compact_guidelines["required_fields"] == [field.name for field in taxonomy.fields if field.required]
    assert len(compact_guidelines["stages"]) == 10
    assert set(compact_guidelines["rules"]) == {
        "automatic", "action_status", "importance", "categories", "actors", "dedicated_targets", "identity",
        "utc", "coverage", "lineage", "fallback", "semantic_review",
    }
    assert "deny of a connection has status=success" in compact_guidelines["rules"]["action_status"]
    assert "warning=medium" in compact_guidelines["rules"]["importance"]
    assert "subject=rule" in compact_guidelines["rules"]["actors"]
    full_guidelines = tools["get_mapping_guidelines"].invoke({"detail": "full"})["guidelines"]
    assert "Шаг 1. Заполнить обязательный каркас" in full_guidelines
    assert "Шаг 10. Проверить итоговое событие" in full_guidelines

    invalid = tools["get_taxonomy_field"].invoke({})
    assert isinstance(invalid, ToolMessage)
    payload = json.loads(invalid.content)
    assert payload["error"] == "invalid_tool_arguments"
    assert payload["exception_type"] == "ValidationError"
    assert len(payload["invalid_parameters"]) == 1
    assert "validation_errors" not in payload


def test_mp_upsert_mapping_exposes_typed_edit_schema(
    taxonomy_service: RuntimeMpTaxonomy,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    session = TaxonomySession(
        "test", observation.raw_evidence, observation, taxonomy,
        run_id="run-schema", case_id=None, inspection=_inspection(observation),
    )
    tools = {tool.name: tool for tool in build_tools(session, taxonomy_service, include_case_tools=False)}
    schema = convert_to_openai_tool(tools["upsert_mapping"])["function"]["parameters"]
    mapping = schema["properties"]["mapping"]
    assert mapping["properties"]["mappings"]["items"]["properties"]["constant"]
    assert mapping["properties"]["mappings"]["items"]["properties"]["source_kind"]
    assert mapping["properties"]["normalization_release"]["anyOf"][0]["type"] == "integer"
    assert mapping["properties"]["taxonomy"]["anyOf"][0]["type"] == "string"
    assert mapping["properties"]["evidence"]["anyOf"][0]["type"] == "array"


def test_upsert_derives_default_evidence_and_preview_compact_omits_lineage(
    taxonomy_service: RuntimeMpTaxonomy,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
):
    session = TaxonomySession(
        "test", observation.raw_evidence, observation, taxonomy,
        run_id="run-injection", case_id=None, inspection=_inspection(observation),
    )
    tools = {tool.name: tool for tool in build_tools(session, taxonomy_service, include_case_tools=False)}
    mapping = definition.model_dump(mode="json")
    del mapping["evidence"]
    assert tools["upsert_mapping"].invoke({"mapping": mapping})["ok"] is True
    stored = session.workbench.definition()
    assert stored is not None
    assert stored.evidence[0].input == observation
    assert stored.evidence[0].expected_event == definition.evidence[0].expected_event

    compact = tools["preview_mapping"].invoke({})
    assert compact["ok"] is True
    assert compact["lineage"] == []
    assert compact["lineage_count"] > 0
    full = tools["preview_mapping"].invoke({"detail": "full"})
    assert full["lineage"]

    found = tools["search_mappings"].invoke({})
    assert found["total"] == 1
    assert len(found["items"]) == 1
    assert set(found["items"][0]) == {
        "parser_id", "releases", "taxonomy", "rules", "evidence", "sources", "targets", "state_hash",
    }
    assert found["items"][0]["parser_id"] == session.parser_id
    assert found["items"][0]["releases"] == {"normalization_release": 1}
    complete = tools["search_mappings"].invoke({"detail": "full", "limit": 1})
    assert len(complete["items"]) == 1
    assert complete["items"][0]["definition"] == stored.model_dump(mode="json")
    for index in range(4):
        other = stored.model_copy(update={"parser_id": f"cisco.other{index}.first_hit.asa_host"})
        session.workbench.work["mappings"].append(other.model_dump(mode="json"))
    session.workbench.work["content_hash"] = ""
    related = tools["search_mappings"].invoke({
        "all_parsers": True, "query": "other first_hit", "detail": "full", "limit": 2,
    })
    assert related["total"] == 4
    assert len(related["items"]) == 2
    assert related["truncated"] is True
    assert all("definition" in item for item in related["items"])
    assert tools["search_mappings"].invoke({})["total"] == 1


def test_taxonomy_collection_tools_are_bounded_and_recover_with_existing_errors(
    taxonomy_service: RuntimeMpTaxonomy,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    session = TaxonomySession(
        "test", observation.raw_evidence, observation, taxonomy,
        run_id="run-limits", case_id=None, inspection=_inspection(observation),
    )
    tools = {tool.name: tool for tool in build_tools(session, taxonomy_service, include_case_tools=False)}

    values = tools["get_taxonomy_values"].invoke({})
    assert values["total"] == 232
    assert len(values["items"]) == 100
    assert values["truncated"] is True
    all_values = tools["get_taxonomy_values"].invoke({"limit": 1000})
    assert len(all_values["items"]) == all_values["total"] == 232
    assert all_values["truncated"] is False
    assert values["items"] == all_values["items"][:100]
    action_values = tools["get_taxonomy_values"].invoke({"field": "action"})
    assert action_values["items"]
    assert action_values["truncated"] is False
    assert all(item["field"] == "action" for item in action_values["items"])

    categories = tools["get_taxonomy_categories"].invoke({})
    assert categories["total"] == 222
    assert len(categories["items"]) == 50
    assert categories["truncated"] is True
    all_categories = tools["get_taxonomy_categories"].invoke({"limit": 1000})
    assert len(all_categories["items"]) == all_categories["total"] == 222
    assert all_categories["truncated"] is False
    assert categories["items"] == all_categories["items"][:50]

    for name in ("get_taxonomy_values", "get_taxonomy_categories"):
        for limit in (0, 1001):
            rejected = tools[name].invoke({"limit": limit})
            assert rejected["error"] == f"invalid_search_limit:{limit}"
            assert rejected["recovery"]


@pytest.mark.parametrize(("mode", "expected"), [
    ("state_hash", "state_hash_mismatch"),
    ("verdict", "taxonomy_case_verdict_mismatch"),
    ("save", "taxonomy_mapping_not_created"),
])
def test_terminal_response_and_save_error_emitters(
    taxonomy_service: RuntimeMpTaxonomy,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
    monkeypatch,
    mode,
    expected,
):
    _patch_inspection(monkeypatch, taxonomy_service, observation)
    captured = {}
    if mode == "save":
        monkeypatch.setattr(
            taxonomy_service,
            "save_draft",
            lambda *args, **kwargs: {"ok": False, "error": "injected_save_failure"},
        )

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {tool.name: tool for tool in captured["tools"]}
            assert tools["upsert_mapping"].invoke({"mapping": definition.model_dump(mode="json")})["ok"]
            validation = tools["validate_draft"].invoke({"detail": "full"})
            assert validation["ok"] is True
            state_hash = "0" * 64 if mode == "state_hash" else validation["state_hash"]
            decision = "reuse" if mode == "verdict" else "new_mapping"
            return {"messages": [_response(decision, observation.parser.parser_id, state_hash)]}

    def create(model, tools, system_prompt, middleware=None, **_):
        captured["tools"] = tools
        return FakeAgent()

    result = run_suggest(
        taxonomy_service,
        observation.parser.parser_id,
        observation.raw_evidence,
        allow_save=mode == "save",
        agent_factory=create,
        model_factory=lambda: object(),
    )

    assert result["ok"] is False
    assert result["error"] == expected


def test_case_less_fake_model_returns_reasons_without_guessing_case_id(
    taxonomy_service: RuntimeMpTaxonomy,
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
    taxonomy_service: RuntimeMpTaxonomy,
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


def test_terminal_submit_requires_no_additional_model_turn(
    taxonomy_service: RuntimeMpTaxonomy,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
    monkeypatch,
):
    _patch_inspection(monkeypatch, taxonomy_service, observation)
    captured = {}
    turns = {"count": 0}

    class FakeAgent:
        def invoke(self, payload, config=None):
            turns["count"] += 1
            tools = {tool.name: tool for tool in captured["tools"]}
            assert tools["upsert_mapping"].invoke({"mapping": definition.model_dump(mode="json")})["ok"]
            assert tools["preview_mapping"].invoke({})["ok"] is True
            validation = tools["validate_draft"].invoke({"detail": "full"})
            assert validation["ok"] is True
            assert tools["set_case"].invoke({
                "case_id": captured["case_id"], "reason": "Exact evidence passes.",
            })["ok"] is True
            submitted = tools["submit"].invoke({"case_id": captured["case_id"]})
            assert submitted["ok"] is True
            call = AIMessage(content="", tool_calls=[{
                "id": "submit-1", "name": "submit", "args": {"case_id": captured["case_id"]},
            }])
            result = ToolMessage(content=json.dumps(submitted), tool_call_id="submit-1", name="submit")
            return {"messages": [*payload["messages"], call, result, AIMessage(content="ignored after submit")]}

    def create(model, tools, system_prompt, middleware=None, **_):
        captured["tools"] = tools
        return FakeAgent()

    case = taxonomy_service.start_case(observation.parser.parser_id, observation.raw_evidence)
    captured["case_id"] = case["case_id"]
    result = run_suggest(
        taxonomy_service,
        observation.parser.parser_id,
        observation.raw_evidence,
        case_id=case["case_id"],
        agent_factory=create,
        model_factory=lambda: object(),
    )
    assert result["ok"] is True, result
    assert turns["count"] == 1
    assert result["response"]["decision"] == "new_mapping"
    assert result["case"]["status"] == "submitted"


def test_recursion_stop_without_terminal_submission_is_catalogued(
    taxonomy_service: RuntimeMpTaxonomy,
    observation: TaxonomyObservation,
    monkeypatch,
):
    _patch_inspection(monkeypatch, taxonomy_service, observation)

    class StoppedAgent:
        checkpointer = None

        def invoke(self, payload, config=None):
            raise GraphRecursionError("stop before any valid submit")

    result = run_suggest(
        taxonomy_service,
        observation.parser.parser_id,
        observation.raw_evidence,
        agent_factory=lambda *args, **kwargs: StoppedAgent(),
        model_factory=lambda: object(),
    )

    assert result["ok"] is False
    assert result["error"] == "agent_recursion_limit"
    assert result["budget"]["exceeded"] is True


def test_recursion_stop_recovers_only_current_validated_terminal_submission(
    taxonomy_service: RuntimeMpTaxonomy,
    observation: TaxonomyObservation,
    definition: MappingDefinition,
    monkeypatch,
):
    _patch_inspection(monkeypatch, taxonomy_service, observation)
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {tool.name: tool for tool in captured["tools"]}
            assert tools["upsert_mapping"].invoke({"mapping": definition.model_dump(mode="json")})["ok"]
            assert tools["preview_mapping"].invoke({})["ok"] is True
            validation = tools["validate_draft"].invoke({"detail": "full"})
            assert validation["ok"] is True
            assert tools["set_case"].invoke({
                "case_id": captured["case_id"],
                "reason": "Exact evidence passes before the graph stop.",
            })["ok"] is True
            assert tools["submit"].invoke({"case_id": captured["case_id"]})["ok"] is True
            raise GraphRecursionError("stop after terminal submit")

    def create(model, tools, system_prompt, middleware=None, **_):
        captured["tools"] = tools
        return FakeAgent()

    case = taxonomy_service.start_case(observation.parser.parser_id, observation.raw_evidence)
    captured["case_id"] = case["case_id"]
    result = run_suggest(
        taxonomy_service,
        observation.parser.parser_id,
        observation.raw_evidence,
        case_id=case["case_id"],
        agent_factory=create,
        model_factory=lambda: object(),
        recursion_limit=1,
    )
    assert result["ok"] is True, result
    assert result["error"] is None
    assert result["budget"]["exceeded"] is True
    assert result["response"]["decision"] == "new_mapping"
    assert result["case"]["status"] == "submitted"
    assert result["case"]["research_id"] == result["research_id"]
    assert taxonomy_service.feedback("open")["items"] == []
