"""Factory workbench and controller publication gates without LLM calls."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from factory_projection_fixtures import normalization_for
from taxonomy_agent.agent.factory_loop import run_factory_loop
from taxonomy_agent.agent.factory_session import FactorySession
from taxonomy_agent.agent.factory_tools import build_factory_tools
from taxonomy_agent.config import ApiSettings
from taxonomy_agent.entrypoints.api import create_app
from taxonomy_agent.domain.models.factory import FactoryReuseReview
from taxonomy_agent.domain.models.mapping import UnusedCapture
from taxonomy_agent.engine.factory import apply_factory
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_cases import FactoryCaseService
from taxonomy_agent.services.authoring import AuthoringNativeTaxonomy

from test_factory import make_record, make_snapshot, normalized_rule, origin_fields



def test_factory_mutation_tools_expose_nested_provider_json_schemas():
    session = FactorySession("task", None, None, run_id="run-schema", case_id="case-schema")
    tools = {tool.name: tool for tool in build_factory_tools(session, object())}

    def parameters(name: str) -> dict:
        return convert_to_openai_tool(tools[name])["function"]["parameters"]

    module = parameters("upsert_factory_module")
    module_definition = module["properties"]["definition"]
    assert module_definition["properties"]["mappings"]["items"]["properties"]["constant"]
    assert module_definition["properties"]["fields"]["items"]["properties"]["consumer"]
    optional = module_definition["properties"]["fields"]["items"]["properties"]["required"]
    assert optional["default"] is True
    assert "missing normalized source" in optional["description"]
    assert module_definition["properties"]["applicability"]["properties"]["all_of"]
    assert "negative_reason" in module_definition["required"]
    assert module["properties"]["reuse_review"]["anyOf"][0]["properties"]["name"]

    event_type = parameters("upsert_factory_event_type")
    assert event_type["properties"]["definition"]["properties"]["value"]
    assert event_type["properties"]["definition"]["properties"]["module_refs"]
    assert event_type["properties"]["reuse_review"]["anyOf"][0]["properties"]["value"]

    mapping = parameters("upsert_factory_mapping")["properties"]["definition"]
    constant = mapping["properties"]["mappings"]["items"]["properties"]["constant"]
    assert "not source or value" in constant["description"]
    assert mapping["properties"]["expected_core"]["properties"]["schema_version"]["enum"] == [1, 2]
    assert mapping["properties"]["expected_core"]["properties"]["event_severity"]
    assert "parser_id" not in mapping["required"]
    assert "normalization_release" not in mapping["required"]

    semantic = parameters("request_factory_semantic_input")["properties"]
    domain = semantic["allowed_values"]
    assert domain["anyOf"][0]["type"] == "array"
    assert "closed domain" in domain["description"]
    assert parameters("get_factory_candidate")["properties"]["detail"]["default"] == "compact"


def test_factory_validation_error_contains_valid_example_and_preview_has_recovery():
    session = FactorySession("task", None, None, run_id="run-recovery", case_id="case-recovery")
    tools = {tool.name: tool for tool in build_factory_tools(session, object())}

    rejected = tools["upsert_factory_mapping"].invoke({"definition": {}})
    payload = json.loads(rejected.content)
    assert payload["error"] == "invalid_tool_arguments"
    example_rule = payload["valid_example"]["definition"]["mappings"][0]
    assert example_rule == {
        "target": "event_type",
        "source_kind": "constant",
        "constant": "resource_deleted",
    }

    preview = tools["preview_factory"].invoke({})
    assert preview["ok"] is False
    assert preview["error"] == "factory_required_module_missing:origin_v1"
    assert "origin_v1" in preview["recovery"]


def test_empty_workbench_requires_origin_then_publishes_genesis_and_replay(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    valid_snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    execution = apply_factory(valid_snapshot, record)
    assert execution.ok
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")

    initial = session.validate()
    assert initial["ok"] is False and initial["issues"] == ["factory_required_module_missing:origin_v1"]

    origin = next(item for item in valid_snapshot.modules if item.name == "origin_v1")
    assert session.workbench.upsert_module(origin)["ok"] is True
    event_type = valid_snapshot.event_types.values[0].model_copy(update={"module_refs": ["origin_v1"]})
    review = FactoryReuseReview(
        value=event_type.value,
        considered=["scheduled_task"],
        reason="The evidence is a completed backup job, not an operating-system scheduled task.",
    )
    assert session.workbench.upsert_event_type(event_type, reuse_review=review)["ok"] is True
    mapping = valid_snapshot.mappings[0].model_copy(update={
        "evidence": [valid_snapshot.mappings[0].evidence[0].model_copy(update={
            "input": record,
            "expected_core": execution.result.core,
            "expected_modules": {
                item.name: item.values for item in execution.result.applied_modules if item.name == "origin_v1"
            },
        })],
    })
    assert session.workbench.upsert_mapping(mapping)["ok"] is True
    validation = session.validate()
    preview = session.preview()
    assert validation["ok"] is True, validation
    assert preview["ok"] is True, preview

    cases = FactoryCaseService(factory)
    cases.start_case(record, None, case_id="case-1")
    cases.fill_form("case-1", parser_id=record.observation.parser.parser_id, reason="Exact normalized backup evidence")
    cases.attach_research("case-1", 1)
    submitted = cases.submit("case-1", candidate=session.candidate(), validation=validation, preview=preview)
    assert submitted["ok"] is True, submitted

    finalized = AuthoringNativeTaxonomy(factory).finalize(session, allow_save=True, allow_publish=True)

    assert finalized["ok"] is True, finalized
    assert finalized["publish"]["version"] == 1
    assert finalized["replay"]["ok"] is True
    assert factory.load_active().version == 1


def test_finalize_rejects_unsubmitted_candidate_without_publication(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")

    rejected = AuthoringNativeTaxonomy(factory).finalize(session, allow_save=True, allow_publish=True)

    assert rejected["ok"] is False
    assert factory.load_active() is None


def test_factory_mapping_edit_binds_scope_and_rejects_mismatch(normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    valid_snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    execution = apply_factory(valid_snapshot, record)
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")
    tools = {tool.name: tool for tool in build_factory_tools(session, factory)}
    origin = next(item for item in valid_snapshot.modules if item.name == "origin_v1")
    assert session.workbench.upsert_module(origin)["ok"] is True
    mapping = valid_snapshot.mappings[0].model_dump(
        mode="json",
        exclude={"evidence", "parser_id", "normalization_release"},
    )
    expected = {
        "expected_core": execution.result.core.model_dump(mode="json"),
        "expected_modules": {
            item.name: item.values
            for item in execution.result.applied_modules
            if item.name == "origin_v1"
        },
    }

    wrong = tools["upsert_factory_mapping"].invoke({
        "definition": {**mapping, **expected, "parser_id": "other.parser"},
    })
    assert wrong["ok"] is False
    assert wrong["error"] == "factory_mapping_conflict"

    accepted = tools["upsert_factory_mapping"].invoke({"definition": {**mapping, **expected}})
    assert accepted["ok"] is True, accepted


def test_factory_candidate_compact_omits_stored_evidence(normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    valid_snapshot = make_snapshot()
    other = valid_snapshot.mappings[0].model_copy(update={"parser_id": "other.parser"})
    base = valid_snapshot.model_copy(update={"mappings": [*valid_snapshot.mappings, other], "content_hash": ""}).identified()
    session = FactorySession("task", record, base, run_id="run-compact", case_id="case-compact")
    tools = {tool.name: tool for tool in build_factory_tools(session, factory)}

    compact = tools["get_factory_candidate"].invoke({})
    full = tools["get_factory_candidate"].invoke({"detail": "full"})

    assert compact["ok"] is True and compact["detail"] == "compact"
    assert len(compact["candidate"]["mappings"]) == 2
    assert all("positive_evidence" not in module for module in compact["candidate"]["modules"])
    assert all("negative_evidence" not in module for module in compact["candidate"]["modules"])
    assert all("evidence" not in mapping for mapping in compact["candidate"]["mappings"])
    assert full["detail"] == "full"
    assert all("positive_evidence" not in module for module in full["candidate"]["modules"])
    assert all("negative_evidence" not in module for module in full["candidate"]["modules"])
    assert len(full["candidate"]["mappings"]) == 1
    assert full["candidate"]["mappings"][0]["parser_id"] == record.observation.parser.parser_id
    assert full["candidate"]["mappings"][0]["evidence"]


def test_factory_mapping_edit_replaces_stale_releases_only_for_scoped_parser(normalization_service):
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    valid_snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    stale = valid_snapshot.mappings[0].model_copy(update={"normalization_release": 10})
    other = stale.model_copy(update={"parser_id": "other.parser"})
    base = valid_snapshot.model_copy(update={"mappings": [stale, other], "content_hash": ""}).identified()
    session = FactorySession("task", record, base, run_id="run-stale", case_id="case-stale")

    accepted = session.workbench.upsert_mapping(valid_snapshot.mappings[0])

    assert accepted["ok"] is True, accepted
    mappings = session.candidate().mappings
    assert [(item.parser_id, item.normalization_release) for item in mappings] == [
        ("other.parser", 10),
        (record.observation.parser.parser_id, 11),
    ]


def test_provider_exception_recovers_partial_history(monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session = FactorySession("task", record, make_snapshot(), run_id="run-provider", case_id="case-provider")
    cases = FactoryCaseService(factory)
    cases.start_case(record, None, case_id="case-provider")
    cases.attach_research("case-provider", 1)
    recovered = []

    class FailingAgent:
        def invoke(self, payload, config):
            raise RuntimeError("provider context failure")

    monkeypatch.setattr(
        "taxonomy_agent.agent.factory_loop.recover_partial_messages",
        lambda agent, config, trajectory: recovered.append(config),
    )

    with pytest.raises(RuntimeError, match="provider context failure"):
        run_factory_loop(
            factory,
            cases,
            session,
            research_id=1,
            runtime_run_id=None,
            trajectory=None,
            agent_factory=lambda model, **kwargs: FailingAgent(),
            model_factory=lambda: object(),
        )

    assert len(recovered) == 1 and recovered[0]["recursion_limit"] == 400


def test_tool_loop_uses_code_derived_submit_instead_of_terminal_model_json(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    valid_snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    execution = apply_factory(valid_snapshot, record)
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")
    cases = FactoryCaseService(factory)
    cases.start_case(record, None, case_id="case-1")
    cases.attach_research("case-1", 1)

    class ToolsAgent:
        def invoke(self, payload, config):
            tools = {tool.name: tool for tool in payload_tools}
            for name, arguments in (
                ("inspect_factory_observation", {}),
                ("upsert_factory_module", {
                    "definition": {
                        **next(
                            item for item in valid_snapshot.modules if item.name == "origin_v1"
                        ).model_dump(
                            mode="json",
                            exclude={"content_hash", "positive_evidence", "negative_evidence"},
                        ),
                        "expected_values": next(
                            item for item in valid_snapshot.modules if item.name == "origin_v1"
                        ).positive_evidence[0].expected_values,
                        "negative_reason": next(
                            item for item in valid_snapshot.modules if item.name == "origin_v1"
                        ).negative_evidence[0].reason,
                    },
                }),
                ("upsert_factory_event_type", {
                    "definition": valid_snapshot.event_types.values[0].model_copy(update={
                        "module_refs": ["origin_v1"],
                    }).model_dump(mode="json"),
                    "reuse_review": {
                        "value": "backup",
                        "considered": ["scheduled_task"],
                        "reason": "The evidence is a backup job, not an operating-system task.",
                    },
                }),
                ("upsert_factory_mapping", {
                    "definition": {
                        **valid_snapshot.mappings[0].model_dump(mode="json", exclude={"evidence"}),
                        "expected_core": execution.result.core.model_dump(mode="json"),
                        "expected_modules": {
                            item.name: item.values
                            for item in execution.result.applied_modules
                            if item.name == "origin_v1"
                        },
                    },
                }),
                ("preview_factory", {}),
                ("validate_factory", {}),
                ("set_factory_case", {"reason": "Exact normalized backup evidence"}),
                ("submit_factory_case", {}),
            ):
                result = tools[name].invoke(arguments)
                assert result.get("ok") is True, (name, result)
            assert cases.get_case("case-1")["form"]["submitted_result"] is not None
            return {"messages": [*payload["messages"], AIMessage(content="Submitted; no terminal JSON required.")]}

    payload_tools = None

    def make_agent(model, *, tools, system_prompt, middleware):
        nonlocal payload_tools
        payload_tools = tools
        return ToolsAgent()

    loop = run_factory_loop(factory, cases, session, research_id=1, runtime_run_id=None, agent_factory=make_agent,
                            model_factory=lambda: object(), trajectory=None)

    assert loop["ok"] is True, loop
    assert loop["recovered_terminal"] is True
    assert loop["response"]["decision"] == "new_mapping"
    finalized = AuthoringNativeTaxonomy(factory).finalize(session, allow_save=True, allow_publish=True)
    assert finalized["ok"] is True, finalized
    assert factory.load_active().version == 1


def test_agent_semantic_request_skips_terminal_and_publication(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    record = record.model_copy(update={
        "observation": record.observation.model_copy(update={
            "unused_captures": [UnusedCapture(name="cef_version", value="0")],
        }),
    })
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")
    cases = FactoryCaseService(factory)
    cases.start_case(record, None, case_id="case-1")
    cases.attach_research("case-1", 1)

    class RequestAgent:
        def invoke(self, payload, config):
            result = request_tool.invoke({
                "semantic_capability": "cef.format.version",
                "expected_type": "string",
                "capture_name": "cef_version",
            })
            assert result["ok"] is True, result
            return {"messages": [*payload["messages"], AIMessage(content="Requirement queued")]}

    request_tool = None

    def make_agent(model, *, tools, system_prompt, middleware):
        nonlocal request_tool
        request_tool = next(tool for tool in tools if tool.name == "request_factory_semantic_input")
        return RequestAgent()

    loop = run_factory_loop(
        factory,
        cases,
        session,
        research_id=1,
        runtime_run_id=None,
        agent_factory=make_agent,
        model_factory=lambda: object(),
        trajectory=None,
    )

    assert loop["ok"] is False and loop["error"] == "factory_semantic_input_required"
    assert loop["capabilities"][0]["evidence"][0]["value"] == "0"
    assert loop["case"]["status"] == "open"
    assert factory.load_active() is None


def test_invalid_terminal_without_submit_preserves_schema_diagnostics(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")
    cases = FactoryCaseService(factory)
    cases.start_case(record, None, case_id="case-1")
    cases.attach_research("case-1", 1)

    class InvalidAgent:
        def invoke(self, payload, config):
            return {"messages": [*payload["messages"], AIMessage(content='{"decision":"new_mapping"')]}

    loop = run_factory_loop(
        factory,
        cases,
        session,
        research_id=1,
        runtime_run_id=None,
        agent_factory=lambda model, **kwargs: InvalidAgent(),
        model_factory=lambda: object(),
        trajectory=None,
    )

    assert loop["ok"] is False and loop["error"] == "invalid_structured_response"
    assert len(loop["completion_diagnostics"]) == 3
    assert loop["completion_diagnostics"][0]["content_preview"] == '{"decision":"new_mapping"'
    assert loop["completion_diagnostics"][0]["validation_errors"]
    assert loop["case"]["status"] == "open"
    assert factory.load_active() is None


def test_factory_research_http_replays_mapping_and_requires_record_metadata(tmp_path, monkeypatch):
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    calls = []

    class ReplayFactory:
        def status(self):
            return {"ok": True, "release": snapshot.version}

        def load_active(self):
            return snapshot

        def map_normalized(self, normalization, **kwargs):
            calls.append(kwargs)
            return apply_factory(snapshot, record)

    def runner(normalization, **kwargs):
        return {"ok": True, "case": {"case_id": "case-1"}, "research_id": 1}

    monkeypatch.setattr(
        "taxonomy_agent.entrypoints.api.trace_service.save_from_file",
        lambda **kwargs: {"trace_id": kwargs["trace_id"]},
    )
    payload = {
        "normalization": normalization_for(record).model_dump(mode="json"),
        "record_id": str(record.record_id),
        "tenant_id": str(record.tenant_id),
        "received_timestamp": record.received_timestamp.isoformat(),
        "raw_reference": record.raw_reference,
        "parser_release": record.observation.parser.parser_release,
        "normalization_release": record.observation.parser.normalization_release,
    }
    with TestClient(create_app(
        ApiSettings(mode="factory", trace_dir=str(tmp_path)),
        taxonomy_service=ReplayFactory(),
        factory_research_runner=runner,
    )) as client:
        response = client.post("/v1/research", json=payload)
        missing = client.post("/v1/research", json={
            **payload,
            "record_id": None,
        })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["mapping"]["ok"] is True
    assert body["mapping"]["result"]["core"]["record_id"] == str(record.record_id)
    assert body["case_id"] == "case-1"
    assert body["research_id"] == 1
    assert body["active_release"] == snapshot.version
    assert body["open_feedback"] == 0
    assert body["trace_id"]
    assert calls[0]["record_id"] == record.record_id
    assert calls[0]["tenant_id"] == record.tenant_id
    assert missing.json()["error"] == "factory_record_metadata_required"
    assert len(calls) == 1


def test_factory_semantic_request_uses_shared_requirement_orchestration(tmp_path, monkeypatch):
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    captured = {}

    class RequirementFactory:
        def __init__(self):
            self.normalization_service = SimpleNamespace(
                normalize=lambda parser_id, raw, context: normalization_for(record),
            )

        def status(self):
            return {"ok": True, "release": snapshot.version}

        def load_active(self):
            return snapshot

        def map_normalized(self, normalization, **kwargs):
            captured.setdefault("map_calls", []).append(kwargs)
            return apply_factory(snapshot, record)

    def runner(normalization, **kwargs):
        return {
            "ok": False,
            "error": "factory_semantic_input_required",
            "research_id": 1,
            "case": {"case_id": "initial-case"},
            "capabilities": [{
                "semantic_capability": "cef.format.version",
                "expected_contract": {"type": "string", "source_capture": "$.cef_version"},
                "evidence": [{"raw": record.observation.raw_evidence, "value": "0"}],
            }],
        }

    def create(requirement):
        captured["requirement"] = requirement
        identified = requirement.identified()
        return {"ok": True, "requirement": identified.model_dump(mode="json")}

    def execute(requirement_id, **kwargs):
        captured["execute"] = {"requirement_id": requirement_id, **kwargs}
        requirement = captured["requirement"].identified().model_copy(update={
            "status": "succeeded",
            "parser_release": 7,
            "normalization_release": 11,
            "taxonomy_release": snapshot.version,
            "checkpoint": {"case_id": "factory-case", "research_id": 2},
        })
        return {"ok": True, "requirement": requirement.model_dump(mode="json")}

    monkeypatch.setattr("taxonomy_agent.entrypoints.api.requirement_service.create_requirement", create)
    monkeypatch.setattr("taxonomy_agent.entrypoints.api.requirement_service.execute_requirement", execute)
    trace_statuses = []
    monkeypatch.setattr(
        "taxonomy_agent.entrypoints.api.trace_service.save_from_file",
        lambda **kwargs: trace_statuses.append(kwargs["status"]) or {"trace_id": kwargs["trace_id"]},
    )
    payload = {
        "normalization": normalization_for(record).model_dump(mode="json"),
        "record_id": str(record.record_id),
        "tenant_id": str(record.tenant_id),
        "received_timestamp": record.received_timestamp.isoformat(),
        "raw_reference": record.raw_reference,
        "parser_release": 7,
        "normalization_release": 11,
    }
    with TestClient(create_app(
        ApiSettings(mode="factory", trace_dir=str(tmp_path)),
        taxonomy_service=RequirementFactory(),
        factory_research_runner=runner,
    )) as client:
        response = client.post("/v1/research", json=payload, headers={"X-Runtime-Run-Id": "f" * 32})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["requirement_id"]
    assert body["decision"] == "semantic_requirement"
    assert body["active_release"] == snapshot.version
    assert body["case_id"] == "factory-case"
    assert captured["requirement"].factory_record is not None
    assert captured["requirement"].factory_record.record_id == record.record_id
    assert captured["execute"]["expected_revision"] == 0
    assert captured["map_calls"][0]["normalization_release"] == 11
    assert trace_statuses[0] == "running", trace_statuses
    assert trace_statuses[-1] == "succeeded", trace_statuses

    pending_statuses = []
    monkeypatch.setattr(
        "taxonomy_agent.entrypoints.api.trace_service.save_from_file",
        lambda **kwargs: pending_statuses.append(kwargs["status"]) or {"trace_id": kwargs["trace_id"]},
    )
    monkeypatch.setattr(
        "taxonomy_agent.entrypoints.api.requirement_service.execute_requirement",
        lambda requirement_id, **kwargs: {
            "ok": False,
            "error": "normalization_requirement_pending",
            "requirement": {"requirement_id": requirement_id, "status": "waiting_normalization"},
        },
    )
    with TestClient(create_app(
        ApiSettings(mode="factory", trace_dir=str(tmp_path)),
        taxonomy_service=RequirementFactory(),
        factory_research_runner=runner,
    )) as client:
        pending = client.post("/v1/research", json=payload)
    assert pending.json()["error"] == "normalization_requirement_pending"
    assert pending_statuses == ["running"]

    failed_statuses = []
    monkeypatch.setattr(
        "taxonomy_agent.entrypoints.api.trace_service.save_from_file",
        lambda **kwargs: failed_statuses.append(kwargs["status"]) or {"trace_id": kwargs["trace_id"]},
    )
    monkeypatch.setattr(
        "taxonomy_agent.entrypoints.api.requirement_service.execute_requirement",
        lambda requirement_id, **kwargs: {
            "ok": False,
            "error": "requirement_research_failed",
            "requirement": {"requirement_id": requirement_id, "status": "failed"},
        },
    )
    with TestClient(create_app(
        ApiSettings(mode="factory", trace_dir=str(tmp_path)),
        taxonomy_service=RequirementFactory(),
        factory_research_runner=runner,
    )) as client:
        failed = client.post("/v1/research", json=payload)
    assert failed.json()["error"] == "requirement_research_failed"
    assert failed_statuses == ["running", "failed"]
