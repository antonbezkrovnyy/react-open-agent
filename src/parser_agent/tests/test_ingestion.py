"""Persistent ingestion outbox: dedup, covered/researched outcomes and retries."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from parser_agent.domain import ParserResponse
from parser_agent.domain.models.errors import explain_error
from parser_agent.entrypoints import ingest
from parser_agent.storage import ingestion as outbox
from parser_agent.storage.db import utc_datetime
from tests.characterization_support import LITERAL_RAW, characterization_snapshot


def test_enqueue_is_deduplicated_by_raw(postgres_registry):
    first = ingest.enqueue_raw(LITERAL_RAW)
    second = ingest.enqueue_raw(LITERAL_RAW)
    assert first["ingestion_id"] == second["ingestion_id"]
    assert second["status"] == "pending"


def test_duplicate_at_capacity_returns_existing_instead_of_backpressure(postgres_registry):
    first = ingest.enqueue_raw("capacity raw", target_mode="native", max_pending=1)
    duplicate = ingest.enqueue_raw("capacity raw", target_mode="native", max_pending=1)
    assert duplicate["ingestion_id"] == first["ingestion_id"]
    with pytest.raises(RuntimeError, match="ingestion_backpressure"):
        ingest.enqueue_raw("different raw", target_mode="native", max_pending=1)


def test_concurrent_enqueue_cannot_exceed_target_budget(postgres_registry):
    def submit(index):
        try:
            return ingest.enqueue_raw(f"concurrent raw {index}", target_mode="native", max_pending=2)
        except RuntimeError as error:
            assert str(error) == "ingestion_backpressure"
            return error

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(submit, range(4)))
    assert sum(isinstance(item, dict) for item in results) == 2
    assert sum(isinstance(item, RuntimeError) for item in results) == 2
    assert len(postgres_registry.list_ingestion()) == 2


def test_native_and_mp_have_distinct_identities_and_work_queues(postgres_registry):
    raw = "same raw for both targets"
    native = ingest.enqueue_raw(raw, target_mode="native")
    mp = ingest.enqueue_raw(raw, target_mode="mp")

    assert native["ingestion_id"] != mp["ingestion_id"]
    assert native["target_mode"] == "native"
    assert mp["target_mode"] == "mp"
    with postgres_registry.session_scope() as session:
        native_pending = outbox.next_pending(session, 100, target_mode="native")
        mp_pending = outbox.next_pending(session, 100, target_mode="mp")
    assert [item["ingestion_id"] for item in native_pending] == [native["ingestion_id"]]
    assert [item["ingestion_id"] for item in mp_pending] == [mp["ingestion_id"]]


def test_covered_raw_needs_no_llm(postgres_registry):
    snapshot = characterization_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is True
    record = ingest.enqueue_raw(LITERAL_RAW)

    class NoAgent:
        def stream(self, *args, **kwargs):
            raise AssertionError("covered RAW must not reach LLM")

    result = ingest.process_pending(1, agent=NoAgent())
    assert result["ok"] is True and result["processed"][0]["status"] == "covered"
    stored = postgres_registry.get_ingestion(record["ingestion_id"])
    assert stored["response"]["parser_id"] == "test.literal"


def test_unknown_raw_is_researched(postgres_registry, monkeypatch):
    record = ingest.enqueue_raw("unknown raw for ingestion")

    def fake_observation(agent, raw, **kwargs):
        return ParserResponse(
            decision="new_branch",
            parser_id="test.new_branch",
            log_description="Unknown test line",
            reason="Test research",
        ), 1

    monkeypatch.setattr(ingest, "run_observation", fake_observation)
    result = ingest.process_pending(1, agent=object())
    assert result["ok"] is True and result["processed"][0]["status"] == "researched"
    stored = postgres_registry.get_ingestion(record["ingestion_id"])
    assert stored["response"]["research_id"] == 1


def test_failures_become_dead_letter_after_second_attempt(postgres_registry, monkeypatch):
    record = ingest.enqueue_raw("unknown raw that always fails")
    monkeypatch.setattr(ingest, "execute_observation", lambda snapshot, raw: (_ for _ in ()).throw(RuntimeError("boom")))

    first = ingest.process_pending(1, agent=object())
    assert first["processed"][0]["status"] == "failed"
    assert first["processed"][0]["next_retry_at"] is not None

    with postgres_registry.session_scope() as session:
        stored = session.get(outbox.IngestionRecord, record["ingestion_id"])
        stored.next_retry_at = utc_datetime() - timedelta(seconds=1)
    second = ingest.process_pending(1, agent=object())
    assert second["processed"][0]["status"] == "dead_letter"
    assert postgres_registry.get_ingestion(record["ingestion_id"])["attempts"] == 2


def test_stale_running_record_returns_to_failed(postgres_registry):
    record = ingest.enqueue_raw("stale raw")
    with postgres_registry.session_scope() as session:
        outbox.mark_running(session, record["ingestion_id"])
    recovered = ingest.recover_stale(stale_after_seconds=0)
    assert recovered["recovered"] == 1
    assert postgres_registry.get_ingestion(record["ingestion_id"])["status"] == "failed"
    assert postgres_registry.get_ingestion(record["ingestion_id"])["error"] == "ingestion_lease_expired"
    assert explain_error("ingestion_lease_expired").recovery
