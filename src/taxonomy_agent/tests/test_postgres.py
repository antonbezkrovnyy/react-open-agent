"""PostgreSQL integration; run sequentially against disposable parser_test only."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import os
from threading import Barrier

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.factory import FactoryRegistryDraft
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.mp import publication
from taxonomy_agent.services.cases import TaxonomyCaseService
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.mp.artifacts import (
    get_mp_artifact,
    list_latest_mp_formulas,
    store_unchanged_mp_artifact,
)
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy
from taxonomy_agent.services.workbench import TaxonomyWorkbench
from taxonomy_agent.storage import cases as case_repository
from taxonomy_agent.storage import ingestion as ingestion_repository
from taxonomy_agent.storage import semantic_index
from taxonomy_agent.storage.db import SCHEMA_READY, engine, engine_for, session_scope
from taxonomy_agent.storage.migrations import migrate
from taxonomy_agent.storage.models import TaxonomyMetadataRecord, TaxonomyReleaseRecord

from conftest import PARSER_ID, expected_cisco_event
from test_factory_control_plane import empty_genesis
from test_mp_artifacts import FORMULA, GRAPH, make_artifact
from test_runtime import real_normalization_service
from test_runtime_28 import candidate_28
from test_semantic_storage import PersistentFakeEmbeddings


pytestmark = pytest.mark.db

TAXONOMY_TABLES = (
    "taxonomy_dream_artifacts",
    "taxonomy_dream_runs",
    "taxonomy_ingestion_outbox",
    "taxonomy_feedback",
    "taxonomy_research",
    "taxonomy_analysis_findings",
    "taxonomy_analysis_runs",
    "taxonomy_mp_xp_artifacts",
    "taxonomy_semantic_requirements",
    "taxonomy_factory_materializations",
    "taxonomy_factory_record_states",
    "taxonomy_factory_drafts",
    "taxonomy_factory_releases",
    "taxonomy_traces",
    "taxonomy_cases",
    "taxonomy_semantic_embeddings",
    "taxonomy_drafts",
    "taxonomy_releases",
    "taxonomy_metadata",
    "taxonomy_alembic_version",
)


def _drop_taxonomy_tables(target) -> None:
    with target.begin() as connection:
        for table in TAXONOMY_TABLES:
            connection.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")


@pytest.fixture
def postgres_database(monkeypatch):
    url = os.getenv("TAXONOMY_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("TAXONOMY_DATABASE_URL must point to disposable PostgreSQL parser_test")
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", url)
    target = create_engine(url)
    _drop_taxonomy_tables(target)
    SCHEMA_READY.discard(url)
    migrate(target)
    yield target
    SCHEMA_READY.discard(url)
    _drop_taxonomy_tables(target)
    engine_for(url).dispose()
    target.dispose()


@pytest.mark.mp
@pytest.mark.reference_mp_siem_8_0
def test_postgres_migration_publication_and_runtime_map_roundtrip(
    postgres_database,
    replay_data,
    field_metadata,
    candidate: TaxonomySnapshot,
    observation,
):
    target = postgres_database
    assert "taxonomy_alembic_version" in inspect(target).get_table_names()
    normalization = real_normalization_service(replay_data, field_metadata)
    service = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", embedding_model="postgres-live", semantic_mode="lexical")
    context = {"reference_time": "2023-02-12T13:00:30+03:00"}

    missing = service.map_raw(PARSER_ID, replay_data["raw"], context)
    assert missing.ok is False
    assert missing.errors == [f"taxonomy_mapping_not_found:{PARSER_ID}:1"]

    saved = service.save_draft(candidate, normalization_release=1)
    published = service.publish_draft(saved["draft_id"], mp_artifact=make_artifact(observation))
    assert published["ok"] is True, published
    assert published["version"] == 1
    stored_artifact = get_mp_artifact(published["mp_artifact"]["artifact_id"])
    assert stored_artifact is not None
    assert stored_artifact.formula == FORMULA and stored_artifact.graph == GRAPH
    store_unchanged_mp_artifact(make_artifact(observation), taxonomy_release=0)
    latest_formulas = list_latest_mp_formulas()
    assert len(latest_formulas) == 1
    assert latest_formulas[0]["artifact_id"] == published["mp_artifact"]["artifact_id"]
    assert latest_formulas[0]["taxonomy_release"] == 1
    assert latest_formulas[0]["formula"] == FORMULA.decode("utf-8")
    result = service.map_raw(PARSER_ID, replay_data["raw"], context)
    assert result.ok is True, result.errors
    assert result.event == expected_cisco_event()
    assert {item.field for item in result.lineage} == set(result.event)

    reloaded = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", embedding_model="postgres-live", semantic_mode="lexical")
    replayed = reloaded.map_raw(PARSER_ID, replay_data["raw"], context)
    assert replayed == result
    assert reloaded.load_active().mappings == candidate.mappings

    migrate(target, "base")
    remaining = set(inspect(target).get_table_names())
    assert not remaining.intersection({
        "taxonomy_metadata",
        "taxonomy_releases",
        "taxonomy_drafts",
        "taxonomy_semantic_embeddings",
        "taxonomy_cases",
        "taxonomy_research",
        "taxonomy_feedback",
    })
    SCHEMA_READY.discard(os.environ["TAXONOMY_DATABASE_URL"])


@pytest.mark.mp
@pytest.mark.reference_mp_siem_8_0
def test_postgres_concurrent_duplicate_submit_has_one_winner(
    postgres_database,
    normalization_service,
    taxonomy,
    observation,
    definition,
    monkeypatch,
):
    service = RuntimeMpTaxonomy(normalization_service, taxonomy="mp_siem_8.0", embedding_model="postgres-submit", semantic_mode="lexical")
    cases = TaxonomyCaseService(service)
    case = cases.start_case(observation.parser.parser_id, observation.raw_evidence)
    workbench = TaxonomyWorkbench(taxonomy, observation)
    assert workbench.upsert_mapping(definition.model_dump(mode="json"))["ok"] is True
    candidate = workbench.candidate()
    validation = workbench.validate()
    preview = workbench.preview()
    assert validation["ok"] is True and preview["ok"] is True
    assert cases.fill_form(
        case["case_id"],
        parser_id=observation.parser.parser_id,
        reason="Exact evidence passes under the concurrent-submit regression.",
    )["ok"] is True

    rendezvous = Barrier(2)
    original_get_case = case_repository.get_case

    def synchronized_get_case(session, case_id, *, for_update=False):
        if for_update:
            rendezvous.wait(timeout=30)
        return original_get_case(session, case_id, for_update=for_update)

    monkeypatch.setattr(case_repository, "get_case", synchronized_get_case)

    def submit():
        return cases.submit(
            case["case_id"],
            candidate=candidate,
            observation=observation,
            validation=validation,
            preview=preview,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit) for _ in range(2)]
        results = [future.result() for future in futures]

    winners = [result for result in results if result.get("ok") is True]
    losers = [result for result in results if result.get("ok") is not True]
    assert len(winners) == 1 and len(losers) == 1
    assert winners[0]["result"]["verdict"] == "new_mapping"
    assert losers[0]["error"] == "taxonomy_case_already_submitted"
    stored = cases.get_case(case["case_id"])
    assert stored["status"] == "submitted"
    assert stored["form"]["submitted_result"]["state_hash"] == candidate.content_hash


@pytest.mark.mp
@pytest.mark.reference_mp_siem_8_0
def test_postgres_concurrent_duplicate_publish_preserves_committed_report(
    postgres_database,
    normalization_service,
    candidate: TaxonomySnapshot,
    monkeypatch,
):
    service = RuntimeMpTaxonomy(normalization_service, taxonomy="mp_siem_8.0", embedding_model="postgres-publish", semantic_mode="lexical")
    saved = service.save_draft(candidate, normalization_release=1)
    rendezvous = Barrier(2)
    original_validation = publication._validation_issues

    def synchronized_validation(snapshot, normalization_release):
        issues = original_validation(snapshot, normalization_release)
        rendezvous.wait(timeout=30)
        return issues

    monkeypatch.setattr(publication, "_validation_issues", synchronized_validation)
    # Deliberately bypass only the process-local shortcut: PostgreSQL row locks
    # must serialize independent publishers after both early reads completed.
    monkeypatch.setattr(publication, "PUBLICATION_LOCK", nullcontext())

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(service.publish_draft, saved["draft_id"]) for _ in range(2)]
        results = [future.result() for future in futures]

    assert all(result.get("ok") is True for result in results), results
    assert {result["version"] for result in results} == {1}
    assert {result["status"] for result in results} == {"published"}
    assert results[0]["semantic_index"] == results[1]["semantic_index"]
    stored = service.get_draft(saved["draft_id"])
    assert stored["status"] == "published"
    assert stored["report"]["version"] == 1
    assert service.releases()["total"] == 2  # bundled version zero plus one committed release


@pytest.mark.mp
@pytest.mark.reference_mp_siem_8_0
def test_postgres_provider_failure_rolls_back_release_draft_metadata_and_vectors(
    postgres_database,
    normalization_service,
    candidate: TaxonomySnapshot,
):
    model = "postgres-rollback"
    healthy_client = PersistentFakeEmbeddings()
    service = RuntimeMpTaxonomy(
        normalization_service,
        taxonomy="mp_siem_8.0",
        embedding_client=healthy_client,
        embedding_model=model,
        semantic_mode="auto",
    )
    first = service.save_draft(candidate, normalization_release=1)
    assert service.publish_draft(first["draft_id"])["version"] == 1
    active = service.load_active()
    changed_fields = [
        field.model_copy(update={"description": f"{field.description} PostgreSQL rollback regression."})
        if index < 65 else field
        for index, field in enumerate(active.fields)
    ]
    changed = active.model_copy(update={
        "version": 0,
        "fields": changed_fields,
        "content_hash": "",
    }).identified()

    with Session(engine()) as session:
        before_vectors = sorted(
            (record.document_id, record.content_hash, tuple(record.vector))
            for record in semantic_index.all_embeddings(session, model)
        )
        before_state = semantic_index.index_state(session, model)
    assert len(before_vectors) == 666 and before_state

    second = service.save_draft(changed, normalization_release=1)
    failing_client = PersistentFakeEmbeddings(fail_after_batches=1)
    failing = RuntimeMpTaxonomy(
        normalization_service,
        taxonomy="mp_siem_8.0",
        embedding_client=failing_client,
        embedding_model=model,
        semantic_mode="auto",
    )
    failed = failing.publish_draft(second["draft_id"])
    assert failed["ok"] is False
    assert failed["error"] == "semantic_index_failed"
    assert failed["semantic_index"]["error"] == "RuntimeError"
    assert failing_client.batch_calls == 2  # 65 changed documents: one committed-looking batch, then provider failure.

    with Session(engine()) as session:
        after_vectors = sorted(
            (record.document_id, record.content_hash, tuple(record.vector))
            for record in semantic_index.all_embeddings(session, model)
        )
        assert after_vectors == before_vectors
        assert semantic_index.index_state(session, model) == before_state
        assert session.get(TaxonomyReleaseRecord, 2) is None
        assert session.get(TaxonomyMetadataRecord, "active_release").value == "1"
    assert failing.get_draft(second["draft_id"])["status"] == "draft"
    assert failing.get_draft(second["draft_id"])["report"] == {}
    assert service.get_draft(first["draft_id"])["status"] == "published"
    assert failing.load_active().version == 1

    retried = service.publish_draft(second["draft_id"])
    assert retried["ok"] is True, retried
    assert retried["version"] == 2
    assert service.load_active().content_hash == changed.content_hash
    assert service.get_draft(second["draft_id"])["status"] == "published"


def test_postgres_cross_reference_scope_rejects_load_save_publish_and_map(
    postgres_database,
    replay_data,
    field_metadata,
    candidate: TaxonomySnapshot,
):
    normalization = real_normalization_service(replay_data, field_metadata)
    legacy = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", embedding_model="postgres-scope", semantic_mode="lexical")
    modern = RuntimeMpTaxonomy(
        normalization,
        taxonomy="mp_siem_28.0",
        embedding_model="postgres-scope",
        semantic_mode="lexical",
    )
    saved = modern.save_draft(candidate_28(candidate), normalization_release=1)
    assert modern.publish_draft(saved["draft_id"])["version"] == 1

    wrong_save = legacy.save_draft(candidate_28(candidate), normalization_release=1)
    assert wrong_save["ok"] is False
    assert wrong_save["error"].startswith("taxonomy_reference_scope_mismatch")
    wrong_publish = legacy.publish_draft(saved["draft_id"])
    assert wrong_publish["ok"] is False
    assert wrong_publish["error"].startswith("taxonomy_reference_scope_mismatch")
    with pytest.raises(ValueError, match="taxonomy_reference_scope_mismatch"):
        legacy.load_active()
    with pytest.raises(ValueError, match="taxonomy_reference_scope_mismatch"):
        legacy.load_release(1)
    with pytest.raises(ValueError, match="taxonomy_reference_scope_mismatch"):
        legacy.map_raw(PARSER_ID, replay_data["raw"])

    assert modern.load_active().version == 1
    assert modern.get_draft(saved["draft_id"])["status"] == "published"
    mapped = modern.map_raw(PARSER_ID, replay_data["raw"])
    assert mapped.ok is True, mapped.errors
    assert mapped.event == expected_cisco_event()


def test_postgres_outbox_concurrent_claim_has_one_owner(postgres_database, normalization_result):
    with session_scope() as session:
        queued = ingestion_repository.enqueue(
            session, "mp", normalization_result, parser_release=1, normalization_release=1,
            trace_path="tmp/taxonomy_ingestion/postgres-race",
        )

    def claim():
        with session_scope() as session:
            return ingestion_repository.claim_next(session, ingestion_id=queued["ingestion_id"], lease_seconds=60)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: claim(), range(2)))
    winners = [item for item in results if item is not None]
    assert len(winners) == 1
    winner = winners[0]
    assert winner["attempts"] == 1 and winner["lease_owner"]
    with session_scope() as session:
        finished = ingestion_repository.mark_finished(
            session, queued["ingestion_id"], "covered", lease_owner=winner["lease_owner"], attempts=1,
            response={"mapping": {"ok": True}},
        )
        stored = ingestion_repository.get(session, queued["ingestion_id"])
    assert finished is not None and finished["status"] == "covered"
    assert stored is not None and stored["lease_owner"] is None


@pytest.mark.native
@pytest.mark.cross_agent
@pytest.mark.baseline
def test_postgres_factory_jsonb_genesis_draft_execution_and_downgrade(
    postgres_database,
    normalization_service,
    observation,
):
    target = postgres_database
    service = RuntimeNativeTaxonomy(normalization_service)
    genesis = empty_genesis(observation)

    published = service.publish_genesis(genesis)
    assert published["ok"] is True, published
    active = service.load_active()
    assert active is not None and active.version == 1
    assert service.load_release(1) == active
    for table in ("taxonomy_factory_releases", "taxonomy_factory_drafts"):
        payload = next(column for column in inspect(target).get_columns(table) if column["name"] == "payload")
        assert isinstance(payload["type"], JSONB)

    record = active.mappings[0].evidence[0].input
    executed = service.map(record)
    assert executed.ok, executed.errors
    assert executed.result.core == active.mappings[0].evidence[0].expected_core
    assert executed.result.releases.factory_content_hash == active.content_hash

    candidate = active.model_copy(update={
        "version": 0,
        "event_types": active.event_types.model_copy(update={"version": 0}),
        "content_hash": "",
    }).identified()
    draft = FactoryRegistryDraft(
        base_factory_release=active.version,
        base_factory_content_hash=active.content_hash,
        candidate=candidate,
        reuse_reviews=[],
    )
    saved = service.save_draft(draft)
    assert saved["ok"] is True, saved
    evolved = service.publish_draft(saved["draft_id"])
    assert evolved["ok"] is True, evolved
    assert evolved["version"] == 2
    assert service.get_draft(saved["draft_id"])["draft"] == draft
    assert service.load_active().version == 2

    with target.begin() as connection:
        stored_payload = connection.exec_driver_sql(
            "SELECT payload FROM taxonomy_factory_drafts WHERE draft_id = %(draft_id)s",
            {"draft_id": saved["draft_id"]},
        ).scalar_one()
    assert stored_payload == draft.model_dump(mode="json")

    migrate(target, "base")
    remaining = set(inspect(target).get_table_names())
    assert "taxonomy_factory_releases" not in remaining
    assert "taxonomy_factory_drafts" not in remaining
    assert "taxonomy_releases" not in remaining
    SCHEMA_READY.discard(os.environ["TAXONOMY_DATABASE_URL"])
