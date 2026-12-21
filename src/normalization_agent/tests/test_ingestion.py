"""Normalization outbox identity, leased claims, controller research and replay gates."""
from datetime import datetime, timedelta
from pathlib import Path

from normalization_agent.entrypoints import ingest
from normalization_agent.services.runtime import NormalizationService, get_ingestion
from normalization_agent.storage import ingestion as outbox
from normalization_agent.storage.db import Session, engine, session_scope, utc_datetime
from normalization_agent.storage.models import NormalizationIngestionRecord
from tests.test_normalization import RAW, runtime_snapshot


def _service():
    parser_snapshot, snapshot = runtime_snapshot()
    return NormalizationService(parser_snapshot, snapshot)


def test_enqueue_identity_includes_release_exact_raw_and_validated_context(postgres_registry):
    service = _service()
    first = ingest.enqueue_raw("test.auth", RAW, context={"timezone": "UTC"}, service=service)
    second = ingest.enqueue_raw(
        "test.auth",
        RAW,
        context={"timezone": "UTC", "timestamp_rollover": "past"},
        expected={"different": "expected-does-not-widen-identity"},
        service=service,
    )
    other_raw = ingest.enqueue_raw("test.auth", RAW + " ", context={"timezone": "UTC"}, service=service)
    assert first["ingestion_id"] == second["ingestion_id"]
    assert second["deduplicated"] is True
    assert other_raw["ingestion_id"] != first["ingestion_id"]
    assert first["parser_release"] == service.parser_snapshot.version
    assert first["context"]["timestamp_rollover"] == "past"
    assert get_ingestion(first["ingestion_id"])["raw"] == RAW


def test_ingestion_controller_persists_one_aware_reference_time_across_replays(postgres_registry):
    service = _service()
    record = ingest.enqueue_raw("test.auth", RAW, service=service)
    first, replay, expected = ingest._capture_and_replay(service, record)
    second, _, _ = ingest._capture_and_replay(service, record)
    reference = datetime.fromisoformat(first["context"]["reference_time"])
    assert reference.utcoffset() is not None
    assert reference == datetime.fromisoformat(record["created_at"])
    assert second["evidence_id"] == first["evidence_id"]
    assert second["context"] == first["context"]
    assert replay["ok"] is True and expected["ok"] is True


def test_claim_due_is_atomic_across_sessions(postgres_registry):
    record = ingest.enqueue_raw("test.auth", RAW, service=_service())
    first = Session(engine())
    second = Session(engine())
    try:
        claimed = outbox.claim_due(first, 1)
        assert [item["ingestion_id"] for item in claimed] == [record["ingestion_id"]]
        first.commit()
        assert outbox.claim_due(second, 1) == []
    finally:
        first.close()
        second.close()


def test_expected_replay_reports_exact_golden_mismatches():
    report = ingest._expected_report(
        {"ok": True, "normalized": {"event": "actual", "extra": 1}},
        {"event": "expected"},
    )
    assert report["ok"] is False
    assert {item["error"] for item in report["errors"]} == {
        "normalized_evidence_mismatch",
        "unexpected_normalized_field",
    }


def test_covered_record_needs_no_llm(postgres_registry):
    service = _service()
    record = ingest.enqueue_raw("test.auth", RAW, service=service)

    def no_research(*args, **kwargs):
        raise AssertionError("covered normalization must not reach the researcher")

    result = ingest.process_pending(1, researcher=no_research, service_factory=lambda: service)
    assert result["ok"] is True
    assert result["processed"][0]["status"] == "covered"
    stored = get_ingestion(record["ingestion_id"])
    assert stored["response"]["replay"]["ok"] is True
    assert stored["response"]["evidence_id"]
    trace = Path(stored["trace_path"]).read_text(encoding="utf-8")
    assert record["ingestion_id"] in trace
    assert '"event": "ingestion_finished"' in trace
    assert '"status": "covered"' in trace


def test_research_requires_submission_publication_and_independent_replay(postgres_registry, monkeypatch):
    service = _service()
    evidence = service.ingest("test.auth", RAW)["evidence"]
    ingest.enqueue_raw("test.auth", RAW, service=service)
    monkeypatch.setattr(ingest, "_capture_and_replay", lambda *args: (
        evidence, {"ok": False}, {"ok": False, "errors": []},
    ))
    monkeypatch.setattr(service, "research", lambda *args, **kwargs: {
        "ok": True,
        "research_id": 17,
        "case_id": "case-1",
        "case": {"status": "submitted"},
        "draft": {"ok": True, "draft_id": "draft-1"},
    })
    monkeypatch.setattr(ingest, "_validated_research_candidate", lambda *args: {
        "draft_id": "draft-1",
        "candidate": service.snapshot,
        "base_release": 0,
        "replay": {"ok": True, "normalized": {"event": "Accepted"}},
        "expected": {"ok": True, "errors": []},
    })
    monkeypatch.setattr(ingest, "_publish_exact_candidate", lambda *args: {
        "ok": True,
        "version": 2,
        "independent_replay": {"ok": True, "normalized": {"event": "Accepted"}},
    })
    result = ingest.process_pending(1, researcher=object(), service_factory=lambda: service)
    assert result["ok"] is True
    stored = result["processed"][0]
    assert stored["status"] == "researched"
    assert stored["response"]["research_id"] == 17
    assert stored["response"]["independent_replay"]["normalized"] == {"event": "Accepted"}


def test_incomplete_research_is_not_marked_researched(postgres_registry, monkeypatch):
    service = _service()
    evidence = service.ingest("test.auth", RAW)["evidence"]
    ingest.enqueue_raw("test.auth", RAW, service=service)
    monkeypatch.setattr(ingest, "_capture_and_replay", lambda *args: (
        evidence, {"ok": False}, {"ok": False, "errors": []},
    ))
    monkeypatch.setattr(service, "research", lambda *args, **kwargs: {
        "ok": True,
        "research_id": 18,
        "case_id": "case-open",
        "case": {"status": "open"},
    })
    result = ingest.process_pending(1, researcher=object(), service_factory=lambda: service)
    assert result["ok"] is False
    assert result["processed"][0]["status"] == "failed"
    assert "normalization_ingestion_research_incomplete" in result["processed"][0]["error"]


def test_failures_use_exponential_backoff_and_dead_letter(postgres_registry, monkeypatch):
    service = _service()
    record = ingest.enqueue_raw("test.auth", RAW, service=service)
    monkeypatch.setattr(service, "ingest", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom")))
    first = ingest.process_pending(1, service_factory=lambda: service)
    assert first["processed"][0]["status"] == "failed"
    assert first["processed"][0]["next_retry_at"] is not None

    with session_scope() as session:
        stored = session.get(NormalizationIngestionRecord, record["ingestion_id"])
        stored.next_retry_at = utc_datetime() - timedelta(seconds=1)
    second = ingest.process_pending(1, service_factory=lambda: service)
    assert second["processed"][0]["status"] == "dead_letter"
    stored = get_ingestion(record["ingestion_id"])
    assert stored["attempts"] == 2
    retry_trace = Path(stored["trace_path"])
    assert retry_trace.parent.name == record["ingestion_id"]
    assert retry_trace.name.startswith("attempt-0002-")
    assert record["ingestion_id"] in retry_trace.read_text(encoding="utf-8")


def test_stale_running_record_recovers_without_llm(postgres_registry):
    record = ingest.enqueue_raw("test.auth", RAW, service=_service())
    with session_scope() as session:
        claimed = outbox.claim_due(session, 1)
        assert claimed[0]["ingestion_id"] == record["ingestion_id"]
        stored = session.get(NormalizationIngestionRecord, record["ingestion_id"])
        stored.lease_expires_at = utc_datetime() - timedelta(seconds=1)
    recovered = ingest.recover_stale(stale_after_seconds=0)
    assert [item["ingestion_id"] for item in recovered["recovered"]] == [record["ingestion_id"]]
    stored = get_ingestion(record["ingestion_id"])
    assert stored["status"] == "failed"
    assert stored["error"] == "normalization_ingestion_lease_expired"
    assert stored["next_retry_at"] is not None
