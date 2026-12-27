"""Typed Taxonomy outbox admission, deterministic coverage, retry and lease fencing."""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from taxonomy_agent.services import ingestion as ingestion_service
from taxonomy_agent.services.ingestion import PermanentIngestionError
from taxonomy_agent.services.mp import ingestion as mp_ingestion_service
from taxonomy_agent.storage import ingestion as outbox
from taxonomy_agent.storage.db import session_scope, utc_datetime
from taxonomy_agent.storage.models import TaxonomyIngestionRecord
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy
from test_factory_control_plane import empty_genesis
from test_runtime import real_normalization_service


@pytest.mark.mp
@pytest.mark.reference_mp_siem_8_0
def test_covered_observation_deduplicates_and_never_calls_llm(
    taxonomy_service, candidate, normalization_result, replay_data, field_metadata, monkeypatch,
):
    taxonomy_service = RuntimeMpTaxonomy(
        real_normalization_service(replay_data, field_metadata), taxonomy="mp_siem_8.0",
        embedding_model="test-embeddings", semantic_mode="lexical",
    )
    assert taxonomy_service.publish_draft(
        taxonomy_service.save_draft(candidate, normalization_release=1)["draft_id"],
    )["ok"] is True

    def unexpected_research(*args, **kwargs):
        raise AssertionError("covered taxonomy ingestion must not invoke LLM research")

    active = taxonomy_service.load_active()
    assert [item.parser_id for item in active.mappings] == [normalization_result.parser_id]
    direct = taxonomy_service.map_normalized(normalization_result, parser_release=1, normalization_release=1)
    assert direct.ok, direct.errors
    monkeypatch.setattr(mp_ingestion_service.AuthoringMpTaxonomy, "research", unexpected_research)
    queued = ingestion_service.enqueue_normalized(normalization_result, mode="mp", service=taxonomy_service)
    duplicate = ingestion_service.enqueue_normalized(normalization_result, mode="mp", service=taxonomy_service)
    assert duplicate["ingestion_id"] == queued["ingestion_id"]
    assert duplicate["deduplicated"] is True
    report = ingestion_service.process_pending(
        1, ingestion_id=queued["ingestion_id"], service_factory=lambda mode: taxonomy_service,
    )
    assert report["processed"][0]["status"] == "covered", report["processed"][0]["error"]
    assert report["ok"] is True, report
    assert report["processed"][0]["response"]["mapping"]["ok"] is True
    assert ingestion_service.get_ingestion(queued["ingestion_id"])["attempts"] == 1
    assert ingestion_service.list_ingestion(status="covered", mode="mp")[0]["ingestion_id"] == queued["ingestion_id"]


@pytest.mark.native
def test_native_covered_observation_uses_factory_without_llm(
    tmp_path, monkeypatch, normalization_result, observation, replay_data, field_metadata,
):
    service = ingestion_service.RuntimeNativeTaxonomy(real_normalization_service(replay_data, field_metadata))
    assert service.publish_genesis(empty_genesis(observation))["ok"] is True
    metadata = {
        "record_id": "00000000-0000-0000-0000-000000000001",
        "tenant_id": "00000000-0000-0000-0000-000000000002",
        "received_timestamp": "2026-01-01T00:00:00+00:00",
        "raw_reference": "raw/1",
    }
    queued = ingestion_service.enqueue_normalized(
        normalization_result, mode="native", factory_record=metadata, service=service,
    )
    report = ingestion_service.process_pending(
        1, ingestion_id=queued["ingestion_id"], service_factory=lambda mode: service,
    )
    assert report["ok"] is True, report["processed"][0]["error"]
    assert report["processed"][0]["status"] == "covered"
    assert report["processed"][0]["response"]["mapping"]["ok"] is True


@pytest.mark.mp
@pytest.mark.reference_mp_siem_8_0
def test_admission_validation_backpressure_and_stale_pins(taxonomy_service, normalization_result):
    with pytest.raises(ValueError, match="taxonomy_ingestion_invalid_input"):
        ingestion_service.enqueue_normalized(
            normalization_result.model_copy(update={"ok": False, "errors": ["normalization_failed"]}),
            mode="mp", service=taxonomy_service,
        )
    with pytest.raises(ValueError, match="taxonomy_ingestion_mode_invalid"):
        outbox.identity("other", normalization_result, 1, 1)
    with pytest.raises(ValueError, match="taxonomy_reference_required"):
        ingestion_service._service("mp")
    with pytest.raises(ValueError, match="taxonomy_reference_required"):
        ingestion_service.process_pending(mode="mp")
    with pytest.raises(ValueError, match="taxonomy_ingestion_factory_metadata_invalid"):
        ingestion_service._factory_metadata("bad", "bad", "bad", "")
    with pytest.raises(RuntimeError, match="taxonomy_ingestion_backpressure"):
        ingestion_service.enqueue_normalized(
            normalization_result, mode="mp", service=taxonomy_service, max_pending=0,
        )
    record = {
        "parser_release": 0,
        "normalization_release": 0,
        "normalized": normalization_result.model_dump(mode="json"),
    }
    with pytest.raises(PermanentIngestionError, match="stale_taxonomy_ingestion_evidence"):
        ingestion_service._check_pins(taxonomy_service, record)


@pytest.mark.mp
@pytest.mark.reference_mp_siem_8_0
def test_expired_claim_recovers_and_stale_owner_cannot_finish(taxonomy_service, normalization_result):
    queued = ingestion_service.enqueue_normalized(normalization_result, mode="mp", service=taxonomy_service)
    with session_scope() as session:
        claimed = outbox.claim_next(session, ingestion_id=queued["ingestion_id"], lease_seconds=60)
        assert claimed is not None
        record = session.get(TaxonomyIngestionRecord, queued["ingestion_id"])
        assert record is not None
        record.lease_expires_at = utc_datetime() - timedelta(seconds=1)
    with session_scope() as session:
        assert outbox.mark_finished(
            session, claimed["ingestion_id"], "covered", lease_owner=claimed["lease_owner"], attempts=1,
        ) is None
        recovered = outbox.recover_stale(session, max_attempts=2)
    assert [item["ingestion_id"] for item in recovered] == [queued["ingestion_id"]]
    stored = ingestion_service.get_ingestion(queued["ingestion_id"])
    assert stored["status"] == "failed"
    assert stored["error"] == "taxonomy_ingestion_lease_expired"
    with pytest.raises(RuntimeError, match="taxonomy_ingestion_lease_lost"):
        ingestion_service._finish(claimed, "covered")


def test_incomplete_research_and_failed_native_replay_are_not_success(taxonomy_service, normalization_result, monkeypatch):
    with pytest.raises(RuntimeError, match="taxonomy_ingestion_research_incomplete"):
        mp_ingestion_service.publish_mp_candidate(
            taxonomy_service, {}, normalization_result, {"case": {}}, SimpleNamespace(fence=lambda: None),
        )

    class IncompleteFactoryAuthoring:
        def __init__(self, service):
            pass

        def research_normalized(self, *args, **kwargs):
            return {"ok": True, "research_id": 1, "case": {"case_id": "case"}}

    class FailedFactory:
        def map_normalized(self, *args, **kwargs):
            return SimpleNamespace(ok=False, model_dump=lambda mode: {"ok": False})

    monkeypatch.setattr(ingestion_service, "AuthoringNativeTaxonomy", IncompleteFactoryAuthoring)
    record = {
        "task": "",
        "parser_release": 1,
        "normalization_release": 1,
        "factory_record": {
            "record_id": "00000000-0000-0000-0000-000000000001",
            "tenant_id": "00000000-0000-0000-0000-000000000002",
            "received_timestamp": "2026-01-01T00:00:00+00:00",
            "raw_reference": "raw/1",
        },
    }
    with pytest.raises(RuntimeError, match="taxonomy_ingestion_replay_failed"):
        ingestion_service._research_native(
            FailedFactory(), record, normalization_result, None, SimpleNamespace(fence=lambda: None),
        )


def test_missing_record_read_is_explicit(taxonomy_service, capsys):
    from taxonomy_agent.entrypoints.ingest import main

    assert main(["--show", "missing"]) == 1
    assert "taxonomy_ingestion_not_found" in capsys.readouterr().out
