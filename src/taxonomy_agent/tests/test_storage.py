import pytest
from sqlalchemy import inspect

from taxonomy_agent.domain.models.mapping import MappingDefinition
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.research import finish_research, resolve_feedback, start_research
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy
from taxonomy_agent.storage import releases as release_repository
from taxonomy_agent.storage.db import engine
from taxonomy_agent.storage.migrations import migrate
from taxonomy_agent.storage.models import TaxonomyMetadataRecord, TaxonomyReleaseRecord
from taxonomy_agent.storage.db import Session

from conftest import expected_cisco_event


pytestmark = [pytest.mark.mp, pytest.mark.reference_mp_siem_8_0]


EXPECTED_TABLES = {
    "taxonomy_metadata",
    "taxonomy_releases",
    "taxonomy_drafts",
    "taxonomy_semantic_embeddings",
    "taxonomy_cases",
    "taxonomy_research",
    "taxonomy_feedback",
    "taxonomy_traces",
    "taxonomy_analysis_runs",
    "taxonomy_analysis_findings",
    "taxonomy_mp_xp_artifacts",
    "taxonomy_semantic_requirements",
    "taxonomy_factory_releases",
    "taxonomy_factory_drafts",
    "taxonomy_factory_record_states",
    "taxonomy_factory_materializations",
    "taxonomy_dream_runs",
    "taxonomy_dream_artifacts",
    "taxonomy_ingestion_outbox",
    "taxonomy_alembic_version",
}


def test_migration_roundtrip_uses_only_owned_tables():
    target = engine()
    migrate(target)
    assert set(inspect(target).get_table_names()) == EXPECTED_TABLES
    migrate(target, "base")
    assert set(inspect(target).get_table_names()) == {"taxonomy_alembic_version"}
    migrate(target)
    assert set(inspect(target).get_table_names()) == EXPECTED_TABLES
    with target.begin() as connection:
        version = connection.exec_driver_sql("SELECT version_num FROM taxonomy_alembic_version").scalar_one()
    assert version == "0011"


def test_draft_identity_publish_reload_and_monotonic_release(
    taxonomy_service: RuntimeMpTaxonomy,
    candidate: TaxonomySnapshot,
):
    assert taxonomy_service.load_active().version == 0
    saved = taxonomy_service.save_draft(candidate, normalization_release=1)
    assert saved["ok"] is True
    same = taxonomy_service.save_draft(candidate, normalization_release=1)
    other_release = taxonomy_service.save_draft(candidate, normalization_release=0)
    other_base = taxonomy_service.save_draft(candidate, normalization_release=1, base_release=1)
    assert same["draft_id"] == saved["draft_id"]
    assert len({saved["draft_id"], other_release["draft_id"], other_base["draft_id"]}) == 3
    assert taxonomy_service.get_draft(saved["draft_id"])["snapshot"] == candidate
    assert taxonomy_service.drafts()["total"] == 3

    published = taxonomy_service.publish_draft(saved["draft_id"])
    assert published["ok"] is True, published
    assert published["version"] == 1
    assert published["status"] == "published"
    reloaded = RuntimeMpTaxonomy(taxonomy_service.normalization_service, taxonomy="mp_siem_8.0", semantic_mode="lexical").load_active()
    assert reloaded.version == 1
    assert reloaded.content_hash == candidate.content_hash
    assert reloaded.mappings == candidate.mappings
    assert taxonomy_service.load_release(1) == reloaded
    assert taxonomy_service.load_release(0).mappings == []
    assert taxonomy_service.status()["mappings"] == 1
    assert {item["version"] for item in taxonomy_service.releases()["items"]} == {0, 1}

    changed_definition = candidate.mappings[0].model_copy(update={
        "unused_normalized_reasons": {
            **candidate.mappings[0].unused_normalized_reasons,
            "event_message": "The full message is deliberately retained only as upstream evidence.",
        },
    })
    changed = reloaded.model_copy(update={
        "version": 0,
        "mappings": [changed_definition],
        "content_hash": "",
    }).identified()
    second = taxonomy_service.save_draft(changed, normalization_release=1)
    assert taxonomy_service.publish_draft(second["draft_id"])["version"] == 2
    assert taxonomy_service.load_active().version == 2
    with Session(engine()) as session:
        assert session.get(TaxonomyReleaseRecord, 1) is not None
        assert session.get(TaxonomyReleaseRecord, 2) is not None
        assert session.get(TaxonomyMetadataRecord, "active_release").value == "2"


def test_invalid_exact_evidence_rejects_entire_candidate_without_release(
    taxonomy_service: RuntimeMpTaxonomy,
    candidate: TaxonomySnapshot,
):
    evidence = candidate.mappings[0].evidence[0].model_copy(update={
        "expected_event": {**expected_cisco_event(), "msgid": 106100},
    })
    invalid_definition: MappingDefinition = candidate.mappings[0].model_copy(update={"evidence": [evidence]})
    invalid = candidate.model_copy(update={"mappings": [invalid_definition], "content_hash": ""}).identified()
    saved = taxonomy_service.save_draft(invalid, normalization_release=1)
    result = taxonomy_service.publish_draft(saved["draft_id"])
    assert result["ok"] is False
    assert result["error"] == "taxonomy_validation_failed"
    assert "mapping_evidence_mismatch:0" in result["issues"]
    assert taxonomy_service.load_active().version == 0
    assert taxonomy_service.get_draft(saved["draft_id"])["status"] == "rejected"
    assert taxonomy_service.releases()["total"] == 1


def test_stale_normalization_release_and_stale_base_do_not_publish(
    taxonomy_service: RuntimeMpTaxonomy,
    candidate: TaxonomySnapshot,
):
    stale = taxonomy_service.save_draft(candidate, normalization_release=0)
    result = taxonomy_service.publish_draft(stale["draft_id"])
    assert result["ok"] is False
    assert result["error"] == "stale_normalization_release"
    assert result["expected_normalization_release"] == 0
    assert result["actual_normalization_release"] == 1
    assert taxonomy_service.get_draft(stale["draft_id"])["status"] == "stale"
    assert taxonomy_service.load_active().version == 0

    stale_base = taxonomy_service.save_draft(candidate, normalization_release=1, base_release=1)
    rejected = taxonomy_service.publish_draft(stale_base["draft_id"])
    assert rejected["error"] == "stale_taxonomy_draft"
    assert taxonomy_service.load_active().version == 0


def test_explicit_lexical_publication_does_not_resolve_configured_provider(
    taxonomy_service: RuntimeMpTaxonomy,
    candidate: TaxonomySnapshot,
    monkeypatch,
):
    from taxonomy_agent.services import semantic

    def unexpected_client():
        raise AssertionError("lexical publication must not resolve the provider")

    monkeypatch.setattr(semantic, "embedding_client", unexpected_client)
    saved = taxonomy_service.save_draft(candidate, normalization_release=1)
    assert taxonomy_service.publish_draft(saved["draft_id"])["ok"] is True


def test_release_research_and_feedback_error_emitters(
    taxonomy_service: RuntimeMpTaxonomy,
    taxonomy: TaxonomySnapshot,
):
    with Session(engine()) as session:
        metadata = session.get(TaxonomyMetadataRecord, "active_release")
        session.delete(metadata)
        session.flush()
        with pytest.raises(RuntimeError) as missing_metadata:
            release_repository.load_active(session, taxonomy)
        assert str(missing_metadata.value) == "taxonomy_active_release_metadata_missing"
        session.rollback()

        metadata = session.get(TaxonomyMetadataRecord, "active_release")
        metadata.value = "999"
        with pytest.raises(RuntimeError) as missing_release:
            release_repository.load_active(session, taxonomy)
        assert str(missing_release.value) == "taxonomy_active_release_missing:999"
        session.rollback()

    assert finish_research(999999, {"ok": True})["error"] == "taxonomy_research_not_found"
    started = start_research(
        run_id="run-error-emitter",
        case_id=None,
        parser_id="cisco.106100.first_hit.asa_host",
        base_release=0,
        parser_release=1,
        normalization_release=1,
        task="Cover durable research guards",
        observation={},
    )
    research_id = started["research_id"]
    assert finish_research(research_id, {"ok": True})["ok"] is True
    assert finish_research(research_id, {"ok": True})["error"] == "taxonomy_research_already_finished"
    assert resolve_feedback(999999, "Resolve the existing feedback")["error"] == "taxonomy_feedback_not_found"
    assert resolve_feedback(1, "  ")["error"] == "taxonomy_feedback_resolution_required"


def test_only_version_zero_can_be_saved(taxonomy_service: RuntimeMpTaxonomy, candidate: TaxonomySnapshot):
    result = taxonomy_service.save_draft(candidate.model_copy(update={"version": 1}), normalization_release=1)
    assert result == {"ok": False, "error": "taxonomy_draft_version_must_be_zero"}
    assert taxonomy_service.get_draft("missing") is None
    assert taxonomy_service.publish_draft("missing")["error"] == "taxonomy_draft_not_found"
