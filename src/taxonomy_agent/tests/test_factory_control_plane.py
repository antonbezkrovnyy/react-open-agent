"""Factory control plane, physical scope and deterministic HTTP integration."""

import os

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from taxonomy_agent.config import ApiSettings
from taxonomy_agent.domain.models.factory import (
    FACTORY_CORE_SCHEMA_VERSION,
    FactoryApplicability,
    FactoryCondition,
    FactoryCore,
    FactoryEventType,
    FactoryEventTypeDictionary,
    FactoryInput,
    FactoryMappingDefinition,
    FactoryMappingEvidence,
    FactoryModuleDefinition,
    FactoryModuleField,
    FactoryNegativeModuleEvidence,
    FactoryPositiveModuleEvidence,
    FactoryRegistryDraft,
    FactoryReuseReview,
    FactorySnapshot,
)
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.factory import apply_factory, publish_factory_genesis, validate_factory_genesis
from taxonomy_agent.entrypoints.api import create_app
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy
from taxonomy_agent.storage.db import SCHEMA_READY, engine, engine_for
from taxonomy_agent.storage.migrations import migrate
from taxonomy_agent.storage.models import (
    TaxonomyAnalysisFindingRecord,
    TaxonomyAnalysisRunRecord,
    TaxonomyCaseRecord,
    TaxonomyDraftRecord,
    TaxonomyFactoryDraftRecord,
    TaxonomyFactoryReleaseRecord,
    TaxonomyFeedbackRecord,
    TaxonomyMetadataRecord,
    TaxonomyMpXpArtifactRecord,
    TaxonomyReleaseRecord,
    TaxonomyResearchRecord,
    TaxonomySemanticRequirementRecord,
    TaxonomyTraceRecord,
)

from conftest import expected_cisco_event
from test_runtime import real_normalization_service
from test_factory import (
    RECEIVED,
    RECEIVED_UTC,
    RECORD_ID,
    mapping_case,
    normalized_rule,
    origin_fields,
    origin_module,
)


RAW_REFERENCE = "archive://records/123e4567"


def empty_genesis(observation) -> FactorySnapshot:
    """A complete authored genesis whose expected result comes from executable replay."""
    record = FactoryInput(
        record_id=RECORD_ID,
        tenant_id="tenant-a",
        received_timestamp=RECEIVED,
        raw_reference=RAW_REFERENCE,
        observation=observation,
    )
    fields = [
        FactoryModuleField(
            name=f"data_{item.name}",
            type=item.type,
            description=item.description,
            consumer="Preserve normalized event data in typed module search",
        )
        for item in observation.normalized
    ]
    module = FactoryModuleDefinition(
        name="origin_v1",
        description="Generic normalized event data preserved with exact lineage",
        fields=fields,
        applicability=FactoryApplicability(
            all_of=[FactoryCondition(field="event_action", present=True)],
        ),
        mappings=[normalized_rule(item.name, f"data_{item.name}") for item in observation.normalized],
        positive_evidence=[FactoryPositiveModuleEvidence(input=observation, expected_values={})],
        negative_evidence=[FactoryNegativeModuleEvidence(
            input=observation.model_copy(update={"normalized": []}),
            reason="No normalized evidence means no applicable projection",
        )],
    ).identified()
    definition = FactoryMappingDefinition(
        parser_id=observation.parser.parser_id,
        normalization_release=observation.parser.normalization_release,
        mappings=[normalized_rule("event_action", "event_type")],
        evidence=[FactoryMappingEvidence(
            input=record,
            expected_core=FactoryCore(
                record_id=RECORD_ID,
                tenant_id="tenant-a",
                schema_version=FACTORY_CORE_SCHEMA_VERSION,
                received_timestamp=RECEIVED_UTC,
                raw_reference=RAW_REFERENCE,
                event_modules=[],
            ),
            expected_modules={},
        )],
    )
    replay_snapshot = FactorySnapshot(
        version=1,
        core_schema_version=FACTORY_CORE_SCHEMA_VERSION,
        event_types=FactoryEventTypeDictionary(
            version=1,
            values=[FactoryEventType(
                value="deny",
                description="Denied action fixture",
                module_refs=["origin_v1"],
            )],
        ),
        modules=[module],
        mappings=[definition],
    ).identified()
    execution = apply_factory(replay_snapshot, record)
    assert execution.ok, execution.errors
    applied = execution.result.applied_modules[0]
    module = module.model_copy(update={
        "positive_evidence": [module.positive_evidence[0].model_copy(update={
            "expected_values": applied.values,
        })],
    }).identified()
    mapping = definition.model_copy(update={
        "evidence": [definition.evidence[0].model_copy(update={
            "expected_core": execution.result.core,
            "expected_modules": {applied.name: applied.values},
        })],
    })
    return FactorySnapshot(
        version=0,
        core_schema_version=FACTORY_CORE_SCHEMA_VERSION,
        event_types=replay_snapshot.event_types.model_copy(update={"version": 0}),
        modules=[module],
        mappings=[mapping],
    ).identified()


def rich_genesis() -> FactorySnapshot:
    evidence = mapping_case(
        {"event_kind": ("string", "backup_job"), **origin_fields()},
        ["backup"],
        {"origin_v1": {"origin_fqdn": "edge.example.com", "origin_ip": "192.0.2.10"}},
    )
    mapping = FactoryMappingDefinition(
        parser_id="acme.events",
        normalization_release=11,
        mappings=[normalized_rule("event_kind", "event_type")],
        evidence=[evidence],
    )
    return FactorySnapshot(
        version=0,
        core_schema_version=FACTORY_CORE_SCHEMA_VERSION,
        event_types=FactoryEventTypeDictionary(
            version=0,
            values=[FactoryEventType(
                value="backup",
                description="Proven backup event",
                aliases=["backup_job"],
                module_refs=["origin_v1"],
            )],
        ),
        modules=[origin_module()],
        mappings=[mapping],
    ).identified()


def test_genesis_requires_exact_initial_type_alias_and_module_reference_replay():
    snapshot = rich_genesis()

    assert validate_factory_genesis(snapshot) == []
    published = publish_factory_genesis(snapshot)
    assert published.ok, published.errors
    assert published.release is not None
    assert published.release.version == 1
    assert published.release.event_types.version == 1
    assert not any("factory_dictionary_reuse_required" in error for error in published.errors)

    unproven_mapping = snapshot.mappings[0].model_copy(update={"evidence": [mapping_case({}, [])]})
    unproven = snapshot.model_copy(update={"mappings": [unproven_mapping], "content_hash": ""}).identified()
    unproven_errors = validate_factory_genesis(unproven)
    assert "factory_dictionary_evidence_required:backup" in unproven_errors
    assert "factory_dictionary_alias_evidence_required:backup:backup_job" in unproven_errors
    assert "factory_module_reference_evidence_required:backup:origin_v1" in unproven_errors

    canonical_mapping = snapshot.mappings[0].model_copy(update={
        "evidence": [mapping_case(
            {"event_kind": ("string", "backup"), **origin_fields()},
            ["backup"],
            {"origin_v1": {"origin_fqdn": "edge.example.com", "origin_ip": "192.0.2.10"}},
        )],
    })
    canonical = snapshot.model_copy(update={
        "mappings": [canonical_mapping],
        "content_hash": "",
    }).identified()
    canonical_errors = validate_factory_genesis(canonical)
    assert "factory_dictionary_alias_evidence_required:backup:backup_job" in canonical_errors

    no_origin_mapping = snapshot.mappings[0].model_copy(update={
        "evidence": [mapping_case({"event_kind": ("string", "backup_job")}, ["backup"])],
    })
    no_origin = snapshot.model_copy(update={"mappings": [no_origin_mapping], "content_hash": ""}).identified()
    assert validate_factory_genesis(no_origin) == [
        "factory_module_reference_evidence_required:backup:origin_v1",
    ]


def test_empty_factory_has_no_snapshot_and_genesis_evidence_failure_publishes_nothing(
    tmp_path,
    monkeypatch,
    normalization_service,
    observation,
):
    service = RuntimeNativeTaxonomy(normalization_service)

    assert service.load_active() is None
    assert service.load_release(0) is None
    assert service.status()["release"] is None
    assert service.releases() == {"ok": True, "items": [], "total": 0}

    valid = empty_genesis(observation)
    wrong_evidence = valid.mappings[0].evidence[0].model_copy(update={
        "expected_core": valid.mappings[0].evidence[0].expected_core.model_copy(update={"message": "invented"}),
    })
    wrong_mapping = valid.mappings[0].model_copy(update={"evidence": [wrong_evidence]})
    invalid = valid.model_copy(update={"mappings": [wrong_mapping], "content_hash": ""}).identified()

    rejected = service.publish_genesis(invalid)

    assert rejected["ok"] is False
    assert rejected["error"] == "factory_validation_failed"
    assert "factory_mapping_evidence_mismatch" in rejected["issues"][0]
    assert service.load_active() is None
    assert service.releases()["total"] == 0

    published = service.publish_genesis(valid)
    assert published["ok"] is True, published
    assert published["version"] == 1
    assert service.load_active() == valid.model_copy(update={
        "version": 1,
        "event_types": valid.event_types.model_copy(update={"version": 1}),
    }).identified()
    assert service.publish_genesis(valid)["error"] == "factory_genesis_already_published"


def test_subsequent_factory_draft_roundtrip_uses_exact_base_and_pure_evolution_gates(
    tmp_path,
    monkeypatch,
    normalization_service,
):
    service = RuntimeNativeTaxonomy(normalization_service)
    genesis = rich_genesis()
    assert service.publish_genesis(genesis)["ok"] is True
    active = service.load_active()
    assert active is not None

    new_type = FactoryEventType(value="configuration_change", description="Distinct configuration mutation")
    candidate = active.model_copy(update={
        "version": 0,
        "event_types": active.event_types.model_copy(update={
            "version": 0,
            "values": [*active.event_types.values, new_type],
        }),
        "mappings": [active.mappings[0].model_copy(update={
            "evidence": [
                *active.mappings[0].evidence,
                mapping_case({"event_kind": ("string", "configuration_change")}, ["configuration_change"]),
            ],
        })],
        "content_hash": "",
    }).identified()
    draft = FactoryRegistryDraft(
        base_factory_release=active.version,
        base_factory_content_hash=active.content_hash,
        candidate=candidate,
        reuse_reviews=[FactoryReuseReview(
            value="configuration_change",
            considered=["backup"],
            reason="Configuration mutation is not a backup job event",
        )],
    )

    saved = service.save_draft(draft)
    assert saved["ok"] is True, saved
    stored = service.get_draft(saved["draft_id"])
    assert stored is not None
    assert stored["draft"] == draft
    assert stored["base_content_hash"] == active.content_hash

    published = service.publish_draft(saved["draft_id"])
    assert published["ok"] is True, published
    assert published["version"] == 2
    assert service.publish_draft(saved["draft_id"]) == published | {"draft_id": saved["draft_id"]}
    reloaded = service.load_active()
    assert reloaded is not None and reloaded.version == 2
    assert reloaded.content_hash == candidate.content_hash
    assert service.load_release(1) == active
    assert service.releases()["total"] == 2
    assert service.get_draft(saved["draft_id"])["status"] == "published"

    stale = service.save_draft(draft.model_copy(update={"base_factory_release": 99}))
    assert stale["ok"] is False
    assert stale["error"].startswith("factory_stale_draft:99:")
    assert service.drafts()["total"] == 1
    assert service.publish_draft("missing")["error"] == "factory_draft_not_found"


def test_factory_publication_rechecks_active_version_and_hash_after_save(
    tmp_path,
    monkeypatch,
    normalization_service,
    observation,
):
    service = RuntimeNativeTaxonomy(normalization_service)
    assert service.publish_genesis(empty_genesis(observation))["ok"] is True
    active = service.load_active()
    assert active is not None

    def candidate_with(modules):
        return active.model_copy(update={
            "version": 0,
            "event_types": active.event_types.model_copy(update={"version": 0}),
            "modules": modules,
            "content_hash": "",
        }).identified()

    first = FactoryRegistryDraft(
        base_factory_release=active.version,
        base_factory_content_hash=active.content_hash,
        candidate=candidate_with(active.modules),
        reuse_reviews=[],
    )
    changed_origin = active.modules[0].model_copy(update={
        "description": "Model-authored origin with an evidence-preserving clarified boundary",
    })
    second = FactoryRegistryDraft(
        base_factory_release=active.version,
        base_factory_content_hash=active.content_hash,
        candidate=candidate_with([changed_origin]),
        reuse_reviews=[],
    )
    first_saved = service.save_draft(first)
    second_saved = service.save_draft(second)
    assert first_saved["draft_id"] != second_saved["draft_id"]
    assert service.publish_draft(second_saved["draft_id"])["version"] == 2

    stale = service.publish_draft(first_saved["draft_id"])

    assert stale["ok"] is False
    assert stale["error"] == "factory_validation_failed"
    assert stale["issues"][0].startswith("factory_stale_draft:1:")
    assert service.get_draft(first_saved["draft_id"])["status"] == "stale"
    assert service.load_active().version == 2
    assert service.load_active().content_hash == second.candidate.content_hash
    assert service.load_release(3) is None


def test_nonempty_mp_scope_rejects_factory_writes_and_preserves_mp_reads(
    taxonomy_service,
    candidate: TaxonomySnapshot,
    normalization_result,
    observation,
    replay_data,
    field_metadata,
):
    pending_factory = RuntimeNativeTaxonomy(taxonomy_service.normalization_service)
    saved = taxonomy_service.save_draft(candidate, normalization_release=1)
    assert taxonomy_service.publish_draft(saved["draft_id"])["ok"] is True

    with pytest.raises(ValueError, match="config_mode_mismatch:expected=factory:actual=mp"):
        pending_factory.publish_genesis(empty_genesis(observation))

    normalization = real_normalization_service(replay_data, field_metadata)
    with pytest.raises(ValueError, match="config_mode_mismatch:expected=factory:actual=mp"):
        RuntimeNativeTaxonomy(normalization)

    runtime = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", semantic_mode="lexical")
    mapped = runtime.map_normalized(
        normalization_result,
        parser_release=1,
        normalization_release=1,
    )
    assert mapped.ok and mapped.event == expected_cisco_event()
    assert taxonomy_service.load_active().version == 1
    with Session(engine()) as session:
        assert session.scalars(select(TaxonomyFactoryReleaseRecord)).all() == []
        assert session.scalars(select(TaxonomyFactoryDraftRecord)).all() == []


def test_factory_active_content_prevents_existing_and_new_mp_service_writes(
    tmp_path,
    monkeypatch,
    normalization_service,
    observation,
    candidate: TaxonomySnapshot,
):
    existing_mp = RuntimeMpTaxonomy(normalization_service, taxonomy="mp_siem_8.0", semantic_mode="lexical")
    factory = RuntimeNativeTaxonomy(normalization_service)
    assert factory.publish_genesis(empty_genesis(observation))["ok"] is True

    with pytest.raises(ValueError, match="config_mode_mismatch:expected=mp:actual=factory"):
        existing_mp.load_active()
    with pytest.raises(ValueError, match="config_mode_mismatch:expected=mp:actual=factory"):
        existing_mp.save_draft(candidate, normalization_release=1)
    with pytest.raises(ValueError, match="config_mode_mismatch:expected=mp:actual=factory"):
        RuntimeMpTaxonomy(normalization_service, taxonomy="mp_siem_8.0", semantic_mode="lexical")

    with Session(engine()) as session:
        assert session.scalars(select(TaxonomyReleaseRecord)).all() == []
        assert session.scalars(select(TaxonomyDraftRecord)).all() == []
        assert len(session.scalars(select(TaxonomyFactoryReleaseRecord)).all()) == 1


def test_nonempty_mp_0006_upgrade_preserves_release_and_mapping_reads(
    tmp_path,
    monkeypatch,
    normalization_service,
    normalization_result,
    candidate: TaxonomySnapshot,
    replay_data,
    field_metadata,
):
    url = os.environ["TAXONOMY_DATABASE_URL"]
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", url)
    target = create_engine(url)
    migrate(target, "0006")
    release = candidate.model_copy(update={"version": 1}).identified()
    with Session(target) as session:
        session.add(TaxonomyReleaseRecord(
            version=1,
            content_hash=release.content_hash,
            normalization_release=1,
            payload=release.model_dump(mode="json"),
            created_at="2026-12-22T00:00:00+00:00",
        ))
        metadata = session.get(TaxonomyMetadataRecord, "active_release")
        assert metadata is not None
        metadata.value = "1"
        session.commit()
    assert "taxonomy_factory_releases" not in inspect(target).get_table_names()

    migrate(target)
    SCHEMA_READY.discard(url)
    normalization = real_normalization_service(replay_data, field_metadata)
    service = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", semantic_mode="lexical")

    assert service.load_active() == release
    mapped = service.map_normalized(normalization_result, parser_release=1, normalization_release=1)
    assert mapped.ok and mapped.event == expected_cisco_event()
    with pytest.raises(ValueError, match="config_mode_mismatch:expected=factory:actual=mp"):
        RuntimeNativeTaxonomy(normalization)
    with Session(target) as session:
        assert session.scalars(select(TaxonomyFactoryReleaseRecord)).all() == []
        assert session.scalars(select(TaxonomyFactoryDraftRecord)).all() == []
    target.dispose()
    engine_for(url).dispose()
    SCHEMA_READY.discard(os.environ["TAXONOMY_DATABASE_URL"])


def test_factory_http_map_builds_typed_input_and_research_never_starts_mp_work(
    tmp_path,
    monkeypatch,
    normalization_result,
    observation,
    replay_data,
    field_metadata,
):
    normalization = real_normalization_service(replay_data, field_metadata)
    service = RuntimeNativeTaxonomy(normalization)
    settings = ApiSettings(trace_dir=str(tmp_path / "traces"))
    request = {
        "record_id": str(RECORD_ID),
        "tenant_id": "tenant-a",
        "received_timestamp": RECEIVED.isoformat(),
        "raw_reference": RAW_REFERENCE,
        "normalization": normalization_result.model_dump(mode="json"),
        "parser_release": 1,
        "normalization_release": 1,
    }
    with TestClient(create_app(
        settings,
        taxonomy_service=service,
        research_runner=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("MP research must not run")),
    )) as client:
        before = client.post("/v1/map", json=request)
        assert before.status_code == 200, before.text
        assert before.json()["ok"] is False
        assert before.json()["errors"] == ["factory_active_release_missing"]
        assert before.json()["result"]["core"]["record_id"] == str(RECORD_ID)
        assert "event" not in before.json()

        assert service.publish_genesis(empty_genesis(observation))["ok"] is True
        mapped = client.post("/v1/map", json=request)
        research = client.post("/v1/research", json={
            "normalization": normalization_result.model_dump(mode="json"),
            "parser_release": 1,
            "normalization_release": 1,
            "context": {},
        })
        config = client.get("/v1/config")

    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["ok"] is True, mapped.json()
    assert mapped.json()["result"]["core"] == {
        "record_id": str(RECORD_ID),
        "tenant_id": "tenant-a",
        "schema_version": 2,
        "received_timestamp": "2024-01-02T00:04:05Z",
        "raw_reference": RAW_REFERENCE,
        "event_timestamp": None,
        "event_type": ["deny"],
        "event_modules": ["origin_v1"],
        "event_severity": None,
        "message": None,
    }
    assert mapped.json()["result"]["releases"]["factory_release"] == 1
    applied = mapped.json()["result"]["applied_modules"]
    assert len(applied) == 1 and applied[0]["name"] == "origin_v1"
    assert len(applied[0]["values"]) == len(observation.normalized)
    assert "event" not in mapped.json()
    assert research.json()["error"] == "factory_record_metadata_required"
    assert not list((tmp_path / "traces").glob("*.jsonl"))
    assert config.json()["settings"]["mode"] == "factory"
    assert "taxonomy" not in config.json()["settings"]
    with Session(engine()) as session:
        assert session.scalars(select(TaxonomyCaseRecord)).all() == []
        assert session.scalars(select(TaxonomyResearchRecord)).all() == []


def test_factory_rejects_mp_only_artifact_routes_before_store_writes(
    tmp_path,
    monkeypatch,
    normalization_service,
    normalization_result,
):
    service = RuntimeNativeTaxonomy(normalization_service)
    map_payload = {
        "normalization": normalization_result.model_dump(mode="json"),
        "parser_release": 1,
        "normalization_release": 1,
    }
    requirement_payload = {
        "causation_ids": [],
        "parser_id": "custom.event",
        "semantic_capability": "source.ip",
        "expected_contract": {"type": "ip"},
        "evidence": [{"raw": "raw message", "value": "192.0.2.10"}],
        "base_parser_release": 0,
        "base_normalization_release": 0,
        "base_taxonomy_release": 0,
    }
    requests = [
        ("GET", "/v1/mp-artifacts", None),
        ("GET", "/v1/mp-artifacts", None),
        ("GET", "/v1/mp-artifacts/latest-formulas", None),
        ("GET", "/v1/mp-artifacts/missing", None),
        ("GET", "/v1/mp-artifacts/missing/formula.xp", None),
        ("GET", "/v1/mp-artifacts/missing/formulas_graph.json", None),
        ("GET", "/v1/mp-artifacts/missing/validation.json", None),
        ("GET", "/v1/mp-artifacts/missing/package.zip", None),
    ]

    with TestClient(create_app(ApiSettings(), taxonomy_service=service)) as client:
        for method, path, payload in requests:
            response = client.request(method, path, json=payload)
            assert response.status_code == 409, (method, path, response.text)
            assert response.json() == {
                "detail": {"error": "config_mode_mismatch:expected=mp:actual=factory"},
            }, (method, path)

        for path in ("/health/live", "/health/ready", "/v1/registry/summary", "/v1/config", "/v1/traces", "/v1/feedback"):
            response = client.get(path)
            assert response.status_code == 200, (path, response.text)
            assert response.json()["ok"] is True
        requirements = client.get("/v1/requirements")
        discover = client.post("/v1/requirements/discover", json=map_payload)
        created = client.post("/v1/requirements", json=requirement_payload)
        research = client.post("/v1/research", json={**map_payload, "context": {}})

    assert requirements.status_code == 200 and requirements.json()["total"] == 0
    assert discover.json()["error"] == "factory_record_metadata_required"
    assert created.json()["error"] == "factory_record_metadata_required"
    assert research.status_code == 200
    assert research.json()["error"] == "factory_record_metadata_required"
    with Session(engine()) as session:
        for model in (
            TaxonomyCaseRecord,
            TaxonomyDraftRecord,
            TaxonomyResearchRecord,
            TaxonomySemanticRequirementRecord,
            TaxonomyMpXpArtifactRecord,
            TaxonomyAnalysisRunRecord,
            TaxonomyAnalysisFindingRecord,
            TaxonomyTraceRecord,
            TaxonomyFeedbackRecord,
            TaxonomyFactoryDraftRecord,
            TaxonomyFactoryReleaseRecord,
        ):
            assert session.scalars(select(model)).all() == [], model.__name__


def test_api_mode_defaults_to_factory_and_rejects_mp_controller_before_runtime():
    settings = ApiSettings()
    assert settings.mode == "factory"
    assert settings.target_mode == "native"
    mapping_only = ApiSettings(mode="mp", target_mode="native")
    assert mapping_only.mode == "mp"
    assert mapping_only.target_mode == "native"
    with pytest.raises(ValidationError) as missing_target:
        ApiSettings(mode="mp")
    assert "config_mode_mismatch:mode=mp:target_mode=required" in str(missing_target.value)

    with pytest.raises(ValidationError) as raised:
        ApiSettings(mode="factory", target_mode="mp")
    assert "config_mode_mismatch" in str(raised.value)
    assert "config_mode_mismatch:mode=factory:target_mode=mp" in str(raised.value)

    invalid = ApiSettings(mode="factory").model_copy(update={"target_mode": "mp"})
    with pytest.raises(ValueError, match="config_mode_mismatch:mode=factory:target_mode=mp"):
        create_app(invalid)

    missing = ApiSettings(mode="mp", target_mode="native").model_copy(update={"target_mode": None})
    with pytest.raises(ValueError, match="config_mode_mismatch:mode=mp:target_mode=required"):
        create_app(missing)


def test_mp_api_requires_explicit_reference_while_factory_does_not(monkeypatch):
    monkeypatch.delenv("TAXONOMY_REFERENCE", raising=False)
    with pytest.raises(ValidationError) as raised:
        ApiSettings(mode="mp", target_mode="mp")
    assert "taxonomy_reference_required" in str(raised.value)
    native = ApiSettings()
    assert native.mode == "factory" and native.taxonomy is None
    assert "taxonomy" not in native.public_dict()
    assert ApiSettings(mode="mp", target_mode="mp", taxonomy="mp_siem_28.0").selected_taxonomy == "mp_siem_28.0"


def test_iceberg_backend_requires_complete_service_owned_configuration():
    with pytest.raises(ValidationError) as raised:
        ApiSettings(factory_projection_backend="iceberg", factory_iceberg_credential="")
    assert "factory_iceberg_config_invalid" in str(raised.value)
