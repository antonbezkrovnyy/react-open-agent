"""Public Factory research error emitters and publication failure gates."""

import pytest
from langchain_core.messages import AIMessage
from taxonomy_agent.agent.factory_session import FactorySession
from taxonomy_agent.domain.models.errors import explain_error
from taxonomy_agent.domain.models.factory_research import FactoryResponse
from taxonomy_agent.agent.factory_loop import run_factory_loop
from taxonomy_agent.agent.factory_tools import build_factory_tools
from taxonomy_agent.domain.models.factory import (
    FactoryApplicability,
    FactoryCondition,
    FactoryModuleReuseReview,
    FactoryReuseReview,
)
from taxonomy_agent.domain.models.mapping import UnusedCapture
from taxonomy_agent.engine.factory import apply_factory
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_cases import FactoryCaseService
from taxonomy_agent.services.authoring import AuthoringNativeTaxonomy

from test_factory import make_record, make_snapshot, normalized_rule, origin_fields
from test_factory_control_plane import rich_genesis


def ready_case(factory, record, *, case_id="case-1", base=None, fill_reason=True, validate=True):
    session = FactorySession("task", record, base, run_id="run-1", case_id=case_id)
    valid_snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    execution = apply_factory(valid_snapshot, record)
    origin = next(item for item in valid_snapshot.modules if item.name == "origin_v1")
    assert session.workbench.upsert_module(origin)["ok"] is True
    event_type = valid_snapshot.event_types.values[0].model_copy(update={"module_refs": ["origin_v1"]})
    review = FactoryReuseReview(
        value=event_type.value,
        considered=["scheduled_task"],
        reason="The evidence is a backup job, not an operating-system task.",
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
    if validate:
        assert validation["ok"] and preview["ok"]
    cases = FactoryCaseService(factory)
    cases.start_case(record, base, case_id=case_id)
    cases.attach_research(case_id, 1)
    if fill_reason:
        cases.fill_form(case_id, parser_id=record.observation.parser.parser_id, reason="Exact normalized evidence")
    return session, cases, validation, preview


def test_load_active_caches_until_active_version_changes(normalization_service, observation):
    """Releases are immutable: repeat loads reuse the cached snapshot; a new active version reloads."""
    from taxonomy_agent.storage import factory as factory_storage
    from taxonomy_agent.storage.db import session_scope
    from taxonomy_agent.storage.models import TaxonomyMetadataRecord
    from test_factory_control_plane import empty_genesis

    factory = RuntimeNativeTaxonomy(normalization_service)
    assert factory.load_active() is None

    published = factory.publish_genesis(empty_genesis(observation))
    assert published["ok"] is True, published
    first = factory.load_active()
    assert first is not None and first.version >= 1
    assert factory.load_active() is first

    # The API constructs the runtime service per request; the process-wide cache
    # must serve a fresh instance from the same database without reloading.
    assert RuntimeNativeTaxonomy(normalization_service).load_active() is first

    # Another process publishes the next release directly through durable storage;
    # the metadata version moves, so the next load must reload and observe it.
    second = first.model_copy(update={"version": first.version + 1}).identified()
    with session_scope() as session:
        factory_storage.insert_release(session, second)
        metadata = session.get(TaxonomyMetadataRecord, "factory_active_release", with_for_update=True)
        metadata.value = str(second.version)
        session.flush()
    active = factory.load_active()
    assert active is not None and active.version == second.version


@pytest.mark.parametrize("blocked_response", [False, True])
def test_response_verdict_mismatch_is_catalogued(normalization_service, blocked_response):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session, cases, validation, preview = ready_case(factory, record)
    response = FactoryResponse(
        decision="reuse",
        parser_id=record.observation.parser.parser_id,
        reason="Deliberately incorrect verdict",
        state_hash=validation["state_hash"],
    )

    class WrongVerdictAgent:
        def __init__(self):
            self.submitted = False

        def invoke(self, payload, config):
            if not self.submitted:
                tools = {tool.name: tool for tool in build_factory_tools(session, factory)}
                submitted = tools["submit_factory_case"].invoke({})
                assert submitted["ok"] is True, submitted
                self.submitted = True
            actual_decision = cases.get_case("case-1")["form"]["submitted_result"]["verdict"]
            wrong_response = response.model_copy(update={
                "decision": "blocked" if blocked_response else (
                    "new_mapping" if actual_decision == "extend" else "extend"
                ),
            })
            return {"messages": [*payload["messages"], AIMessage(content=wrong_response.model_dump_json())]}

    result = run_factory_loop(
        factory,
        cases,
        session,
        research_id=1,
        runtime_run_id=None,
        trajectory=None,
        agent_factory=lambda model, **kwargs: WrongVerdictAgent(),
        model_factory=lambda: object(),
    )

    assert result["ok"] is False
    assert result["error"] == "factory_case_verdict_mismatch"
    assert explain_error(result["error"]).recovery


def test_equals_applicability_also_has_controller_derived_negative_case(tmp_path, monkeypatch, normalization_service):
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")
    origin = next(item for item in make_snapshot().modules if item.name == "origin_v1")
    origin = origin.model_copy(update={
        "applicability": FactoryApplicability(
            all_of=[FactoryCondition(field="event_source", equals="192.0.2.1")],
        ),
    })

    accepted = session.workbench.upsert_module(origin)

    assert accepted["ok"] is True, accepted
    negative = session.candidate().modules[0].negative_evidence[0]
    assert all(item.name != "event_source" for item in negative.input.normalized)


def test_new_module_requires_real_reuse_review():
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")
    origin = next(item for item in make_snapshot().modules if item.name == "origin_v1")
    assert session.workbench.upsert_module(origin)["ok"] is True
    additional = origin.model_copy(update={
        "name": "subject_v1",
        "aliases": [],
        "fields": [field.model_copy(update={"aliases": []}) for field in origin.fields],
        "content_hash": "",
    }).identified()

    missing = session.workbench.upsert_module(additional)
    unknown = session.workbench.upsert_module(
        additional,
        reuse_review=FactoryModuleReuseReview(
            name="subject_v1",
            considered=["missing_module"],
            reason="No existing module has the required subject semantics.",
        ),
    )
    accepted = session.workbench.upsert_module(
        additional,
        reuse_review=FactoryModuleReuseReview(
            name="subject_v1",
            considered=["origin_v1"],
            reason="Origin describes the log emitter, not the account subject, so a generic subject module is required.",
        ),
    )

    assert missing["error"] == "factory_module_reuse_review_required"
    assert unknown["unknown_considered"] == ["missing_module"]
    assert accepted["ok"] is True
    assert session.workbench.draft().module_reuse_reviews[0].name == "subject_v1"


def test_semantic_input_request_requires_exact_unused_capture():
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    record = record.model_copy(update={
        "observation": record.observation.model_copy(update={
            "unused_captures": [UnusedCapture(name="cef_version", value="0")],
        }),
    })
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")

    invalid = session.request_semantic_input("CEF format version", "string", "cef_version")
    missing = session.request_semantic_input("cef.format.version", "string", "missing")
    accepted = session.request_semantic_input("cef.format.version", "string", "cef_version")
    duplicate = session.request_semantic_input("cef.format.version", "string", "cef_version")
    conflict = session.request_semantic_input("cef.format.version", "integer", "cef_version")

    assert invalid["error"] == "factory_semantic_capability_invalid"
    assert missing["error"] == "taxonomy_semantic_input_not_proven"
    assert accepted["ok"] is True
    contract = accepted["capability"]["expected_contract"]
    assert contract["type"] == "string" and contract["source_capture"] == "$.cef_version"
    assert accepted["capability"]["evidence"] == [{
        "raw": record.observation.raw_evidence,
        "value": "0",
        "source_value": "0",
        "context": record.observation.context.model_dump(mode="json"),
    }]
    assert duplicate["unchanged"] is True
    assert conflict["error"] == "requirement_conflict"
    assert len(session.semantic_capabilities) == 1


def test_semantic_input_request_uses_exact_lineage_capture_and_canonical_expected_value():
    record = make_record({"event_severity": ("integer", 6), **origin_fields()})
    normalized = record.observation.normalized[0].model_copy(update={
        "lineage": record.observation.normalized[0].lineage.model_copy(update={
            "source_values": {"$.severity": "6"},
        }),
    })
    record = record.model_copy(update={
        "observation": record.observation.model_copy(update={
            "normalized": [normalized, *record.observation.normalized[1:]],
            "unused_captures": [],
        }),
    })
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")

    accepted = session.request_semantic_input(
        "cef.severity.label",
        "string",
        "severity",
        expected_value="info",
    )
    duplicate = session.request_semantic_input(
        "cef.severity.label",
        "string",
        "severity",
        expected_value="info",
    )

    assert accepted["ok"] is True, accepted
    assert accepted["capability"]["expected_contract"]["source_capture"] == "$.severity"
    assert accepted["capability"]["evidence"] == [{
        "raw": record.observation.raw_evidence,
        "value": "info",
        "source_value": "6",
        "context": record.observation.context.model_dump(mode="json"),
    }]
    assert duplicate["unchanged"] is True
    assert len(session.semantic_capabilities) == 1


def test_semantic_input_domain_declaration_preserves_normalized_value_and_source_type():
    record = make_record({"event_severity": ("integer", 6), **origin_fields()})
    normalized = record.observation.normalized[0].model_copy(update={
        "lineage": record.observation.normalized[0].lineage.model_copy(update={
            "source_values": {"$.severity": "6"},
        }),
    })
    record = record.model_copy(update={
        "observation": record.observation.model_copy(update={
            "normalized": [normalized, *record.observation.normalized[1:]],
            "unused_captures": [],
        }),
    })
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")

    accepted = session.request_semantic_input(
        "cef.severity.domain",
        "integer",
        "severity",
        allowed_values=list(range(11)),
    )
    duplicate = session.request_semantic_input(
        "cef.severity.domain",
        "integer",
        "severity",
        allowed_values=list(range(11)),
    )

    assert accepted["ok"] is True, accepted
    assert accepted["capability"]["expected_contract"]["allowed_values"] == list(range(11))
    assert accepted["capability"]["evidence"] == [{
        "raw": record.observation.raw_evidence,
        "value": 6,
        "source_value": "6",
        "context": record.observation.context.model_dump(mode="json"),
    }]
    assert duplicate["unchanged"] is True
    assert len(session.semantic_capabilities) == 1


def test_semantic_input_request_supports_cancellation_and_rejects_synonym_duplicates():
    record = make_record({"event_severity": ("integer", 6), **origin_fields()})
    normalized = record.observation.normalized[0].model_copy(update={
        "lineage": record.observation.normalized[0].lineage.model_copy(update={
            "source_values": {"$.severity": "6"},
        }),
    })
    record = record.model_copy(update={
        "observation": record.observation.model_copy(update={
            "normalized": [normalized, *record.observation.normalized[1:]],
            "unused_captures": [],
        }),
    })
    session = FactorySession("task", record, None, run_id="run-1", case_id="case-1")
    first = session.request_semantic_input(
        "cef.severity.label",
        "string",
        "severity",
        expected_value="informational",
    )
    assert first["ok"] is True

    synonym = session.request_semantic_input(
        "core.severity.label",
        "string",
        "severity",
        expected_value="informational",
    )
    assert synonym["error"] == "requirement_conflict"
    assert synonym["existing_capability"] == "cef.severity.label"

    cancelled = session.cancel_semantic_input("cef.severity.label")
    assert cancelled["ok"] is True
    corrected = session.request_semantic_input(
        "core.severity.label",
        "string",
        "severity",
        expected_value="info",
    )
    assert corrected["ok"] is True
    assert [item.semantic_capability for item in session.semantic_capabilities] == ["core.severity.label"]
    assert session.cancel_semantic_input("missing")["error"] == "requirement_not_found"


def test_legacy_mapping_without_unused_reasons_keeps_content_identity():
    snapshot = make_snapshot()
    dumped = snapshot.mappings[0].model_dump(mode="json")

    assert dumped["unused_normalized_reasons"] is None
    assert snapshot.compute_content_hash() == snapshot.content_hash
    with_reasons = snapshot.mappings[0].model_copy(update={"unused_normalized_reasons": {}})
    assert with_reasons.unused_normalized_reasons == {}
    assert with_reasons.model_dump(mode="json")["unused_normalized_reasons"] == {}


def test_distinct_value_requires_emission_and_unused_reason_needs_exact_duplicate(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({
        "event_kind": ("string", "backup_job"),
        "unique_fact": ("string", "unique-value"),
        **origin_fields(),
    })
    session, _, _, _ = ready_case(factory, record, validate=False)

    rejected = session.validate()
    assert rejected["ok"] is False
    assert "factory_unused_normalized_reasons_required:unique_fact" in rejected["issues"]

    definition = session.candidate().mappings[0].model_copy(update={
        "unused_normalized_reasons": {
            "unique_fact": "This unique value is transport metadata already preserved in normalized evidence, not a separate projection.",
        },
    })
    assert session.workbench.upsert_mapping(definition)["ok"] is True
    assert "factory_unused_normalized_reasons_required:unique_fact" in session.validate()["issues"]

    duplicated_record = make_record({
        "event_kind": ("string", "backup_job"),
        "event_kind_alias": ("string", "backup_job"),
        **origin_fields(),
    })
    duplicated, _, _, _ = ready_case(factory, duplicated_record, case_id="case-duplicate", validate=False)
    definition = duplicated.candidate().mappings[0].model_copy(update={
        "unused_normalized_reasons": {
            "event_kind_alias": "event_kind emits the exact same string value, so this is an exact duplicate.",
        },
    })
    assert duplicated.workbench.upsert_mapping(definition)["ok"] is True
    assert duplicated.validate()["ok"] is True


def test_reuse_review_and_case_form_errors(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session, cases, validation, preview = ready_case(factory, record)

    without_review = session.workbench.upsert_event_type(
        make_snapshot().event_types.values[1],
    )
    assert without_review["error"] == "factory_reuse_review_required"

    rejected = cases.submit(
        "case-1",
        candidate=session.candidate(),
        validation={"ok": False, "state_hash": session.candidate_hash()},
        preview=preview,
    )
    assert rejected["error"] == "factory_case_validation_required"


def test_case_reason_is_required_before_submit(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session, cases, validation, preview = ready_case(factory, record, fill_reason=False)

    rejected = cases.submit("case-1", candidate=session.candidate(), validation=validation, preview=preview)

    assert rejected["error"] == "factory_case_form_incomplete"


def test_submitted_hash_change_and_publication_failures(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session, cases, validation, preview = ready_case(factory, record)
    assert cases.submit("case-1", candidate=session.candidate(), validation=validation, preview=preview)["ok"]

    changed_type = make_snapshot().event_types.values[1].model_copy(update={"module_refs": ["origin_v1"]})
    review = FactoryReuseReview(
        value=changed_type.value,
        considered=["backup"],
        reason="The evidence is a scheduled task rather than a backup job.",
    )
    assert session.workbench.upsert_event_type(changed_type, reuse_review=review)["ok"] is True
    assert session.validate()["ok"] is True
    changed = AuthoringNativeTaxonomy(factory).finalize(session, allow_save=True, allow_publish=True)
    assert changed["error"] == "factory_case_draft_changed"


def test_publish_and_replay_errors(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session, cases, validation, preview = ready_case(factory, record)
    assert cases.submit("case-1", candidate=session.candidate(), validation=validation, preview=preview)["ok"]

    monkeypatch.setattr(factory, "publish_genesis", lambda candidate: {"ok": False, "error": "injected"})
    unpublished = AuthoringNativeTaxonomy(factory).finalize(session, allow_save=True, allow_publish=True)
    assert unpublished["error"] == "factory_release_not_published"

    monkeypatch.setattr(factory, "publish_genesis", lambda candidate: RuntimeNativeTaxonomy.publish_genesis(factory, candidate))
    failed_execution = apply_factory(make_snapshot(), record).model_copy(update={
        "ok": False,
        "errors": ["injected_replay_failure"],
    })
    monkeypatch.setattr("taxonomy_agent.services.authoring.apply_factory", lambda active, record: failed_execution)
    replay = AuthoringNativeTaxonomy(factory).finalize(session, allow_save=True, allow_publish=True)
    assert replay["error"] == "factory_replay_failed"


def test_genesis_save_only_does_not_publish(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    session, cases, validation, preview = ready_case(factory, record)
    assert cases.submit("case-1", candidate=session.candidate(), validation=validation, preview=preview)["ok"]

    rejected = AuthoringNativeTaxonomy(factory).finalize(session, allow_save=True, allow_publish=False)

    assert rejected["error"] == "publish_requires_save"
    assert factory.load_active() is None


def test_draft_save_failure_does_not_publish(tmp_path, monkeypatch, normalization_service):
    factory = RuntimeNativeTaxonomy(normalization_service)
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    published = factory.publish_genesis(rich_genesis())
    assert published["ok"] is True, published
    active = factory.load_active()
    session, cases, validation, preview = ready_case(factory, record, base=active)
    additional = make_snapshot().event_types.values[1].model_copy(update={"module_refs": ["origin_v1"]})
    review = FactoryReuseReview(
        value=additional.value,
        considered=["backup"],
        reason="The evidence is a scheduled task rather than a backup job.",
    )
    assert session.workbench.upsert_event_type(additional, reuse_review=review)["ok"] is True
    validation = session.validate()
    preview = session.preview()
    assert cases.submit("case-1", candidate=session.candidate(), validation=validation, preview=preview)["ok"]

    monkeypatch.setattr(factory, "save_draft", lambda draft: {"ok": False, "error": "injected"})
    rejected = AuthoringNativeTaxonomy(factory).finalize(session, allow_save=True, allow_publish=True)

    assert rejected["error"] == "factory_mapping_not_created"
    assert factory.load_active().version == 1
