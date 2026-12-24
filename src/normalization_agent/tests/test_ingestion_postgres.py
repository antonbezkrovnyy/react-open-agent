"""Isolated PostgreSQL side-effect and concurrency regressions for ingestion."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading

import pytest

from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.entrypoints import ingest
from normalization_agent.services import parser_registry
from normalization_agent.services.publication import publish_draft
from normalization_agent.services.runtime import RuntimeNormalization
from normalization_agent.storage import ingestion as outbox
from normalization_agent.storage.db import Session, session_scope, utc_datetime
from normalization_agent.storage.drafts import save_draft
from normalization_agent.storage.models import NormalizationIngestionRecord
from normalization_agent.storage.releases import load_active
from tests.durable_support import postgres_registry
from tests.test_normalization import RAW, runtime_snapshot


def _service(parser, snapshot):
    return RuntimeNormalization(parser, snapshot)


def _publish_initial(parser, snapshot):
    saved = save_draft(snapshot, parser_release=parser.version)
    assert publish_draft(saved["draft_id"], parser)["ok"] is True


def _research_candidate(parser, candidate, calls, advance_parser=None):
    def research(*args, **kwargs):
        calls.append(args[3])
        assert args[3]["expected_evidence"]["expected"]
        if advance_parser is not None:
            advance_parser()
        active = load_active()
        saved = save_draft(
            candidate.model_copy(update={"version": 0}),
            base_release=active.version,
            parser_release=parser.version,
        )
        return {
            "ok": True,
            "case": {"status": "submitted"},
            "draft": saved,
            "validation": {"ok": True, "state_hash": candidate.content_hash()},
        }

    return research


def test_exact_saved_draft_is_validated_then_published_and_verified(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        parser, candidate = runtime_snapshot()
        monkeypatch.setattr(parser_registry, "load_active", lambda: parser)
        service = _service(parser, NormalizationSnapshot())
        expected = candidate.normalization_profiles[0].evidence[0].expected
        queued = ingest.enqueue_raw("test.auth", RAW, expected=expected, service=service)
        calls = []

        report = ingest.process_pending(
            1,
            ingestion_id=queued["ingestion_id"],
            researcher=_research_candidate(parser, candidate, calls),
            service_factory=lambda: _service(parser, NormalizationSnapshot()),
        )

        assert report["ok"] is True, report
        stored = report["processed"][0]
        assert stored["status"] == "researched"
        assert stored["response"]["release"] == 1
        assert load_active().version == 1
        assert load_active().content_hash() == candidate.content_hash()
        assert calls and calls[0]["expected_evidence"]["expected"] == expected
        assert stored["response"]["publication"]["content_hash"] == candidate.content_hash()
        trace = Path(stored["trace_path"]).read_text(encoding="utf-8")
        assert "attempt-0001-" in stored["trace_path"]
        assert "ingestion_prepublication_replay" in trace
        assert "lease_owner" in trace


def test_expected_mismatch_is_not_covered_and_fails_before_publication(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        parser, candidate = runtime_snapshot()
        monkeypatch.setattr(parser_registry, "load_active", lambda: parser)
        _publish_initial(parser, candidate)
        before = load_active().content_hash()
        service = _service(parser, candidate)
        queued = ingest.enqueue_raw("test.auth", RAW, expected={"event": "wrong"}, service=service)
        calls = []

        report = ingest.process_pending(
            1,
            ingestion_id=queued["ingestion_id"],
            researcher=_research_candidate(parser, candidate, calls),
            service_factory=lambda: _service(parser, candidate),
        )

        assert report["ok"] is False
        assert calls, "mismatched covered replay must reach research"
        assert report["processed"][0]["status"] == "failed"
        assert "normalization_ingestion_replay_failed" in report["processed"][0]["error"]
        assert load_active().version == 1
        assert load_active().content_hash() == before


def test_stale_worker_cannot_publish_or_overwrite_interrupted_record(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        parser, candidate = runtime_snapshot()
        monkeypatch.setattr(parser_registry, "load_active", lambda: parser)
        expected = candidate.normalization_profiles[0].evidence[0].expected
        service = _service(parser, NormalizationSnapshot())
        queued = ingest.enqueue_raw("test.auth", RAW, expected=expected, service=service)
        calls = []
        original = ingest._validated_research_candidate

        def expire_after_validation(*args, **kwargs):
            validated = original(*args, **kwargs)
            with session_scope() as session:
                stored = session.get(NormalizationIngestionRecord, queued["ingestion_id"])
                stored.lease_expires_at = utc_datetime()
                expired = outbox.recover_stale(session)
                assert len(expired) == 1
            return validated

        monkeypatch.setattr(ingest, "_validated_research_candidate", expire_after_validation)
        report = ingest.process_pending(
            1,
            ingestion_id=queued["ingestion_id"],
            researcher=_research_candidate(parser, candidate, calls),
            service_factory=lambda: _service(parser, NormalizationSnapshot()),
            lease_seconds=100,
        )

        assert report["ok"] is False
        # Ingestion recovery uses failed/dead_letter (not Dream's interrupted).
        assert report["processed"][0]["status"] == "failed"
        assert "normalization_ingestion_lease_lost" in Path(report["processed"][0]["trace_path"]).read_text(encoding="utf-8")
        assert load_active().version == 0
        assert load_active().content_hash() == NormalizationSnapshot().content_hash()


def test_parser_release_advance_dead_letters_without_publication_or_retry(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        parser, candidate = runtime_snapshot()
        current = {"parser": parser}
        monkeypatch.setattr(parser_registry, "load_active", lambda: current["parser"])
        expected = candidate.normalization_profiles[0].evidence[0].expected
        service = _service(parser, NormalizationSnapshot())
        queued = ingest.enqueue_raw("test.auth", RAW, expected=expected, service=service)
        calls = []

        def advance():
            current["parser"] = parser.model_copy(update={"version": parser.version + 1})

        report = ingest.process_pending(
            1,
            ingestion_id=queued["ingestion_id"],
            researcher=_research_candidate(parser, candidate, calls, advance),
            service_factory=lambda: _service(parser, NormalizationSnapshot()),
            max_attempts=2,
        )

        assert report["ok"] is False
        stored = report["processed"][0]
        assert stored["status"] == "dead_letter"
        assert stored["attempts"] == 1
        assert stored["next_retry_at"] is None
        assert "stale_normalization_evidence" in stored["error"]
        assert load_active().version == 0


def test_postgres_concurrent_claim_has_one_owner(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch) as target:
        parser, snapshot = runtime_snapshot()
        queued = ingest.enqueue_raw("test.auth", RAW, service=_service(parser, snapshot))
        barrier = threading.Barrier(8)

        def claim():
            barrier.wait()
            with Session(target) as session:
                try:
                    result = outbox.claim_next(session, ingestion_id=queued["ingestion_id"], lease_seconds=60)
                    session.commit()
                    return result
                except Exception:
                    session.rollback()
                    raise

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: claim(), range(8)))
        owners = [item for item in results if item is not None]
        assert len(owners) == 1
        assert owners[0]["attempts"] == 1
        assert owners[0]["lease_owner"]
        with Session(target) as session:
            assert session.get(NormalizationIngestionRecord, queued["ingestion_id"]).attempts == 1


def test_backpressure_deduplicates_existing_at_cap(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        with session_scope() as session:
            first = outbox.enqueue(session, "test.auth", 0, RAW, max_pending=1)
            duplicate = outbox.enqueue(session, "test.auth", 0, RAW, max_pending=1)
            assert duplicate["ingestion_id"] == first["ingestion_id"]
            assert duplicate["deduplicated"] is True
            with pytest.raises(RuntimeError, match="normalization_ingestion_backpressure"):
                outbox.enqueue(session, "test.auth", 0, RAW + "different", max_pending=1)


def test_postgres_concurrent_admission_never_exceeds_cap(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch) as target:
        barrier = threading.Barrier(12)

        def enqueue(index):
            barrier.wait()
            with Session(target) as session:
                try:
                    result = outbox.enqueue(session, "test.auth", 0, f"{RAW}:{index}", max_pending=3)
                    session.commit()
                    return result
                except RuntimeError as error:
                    session.rollback()
                    if str(error) == "normalization_ingestion_backpressure":
                        return None
                    raise

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(enqueue, range(12)))
        assert len([item for item in results if item is not None]) == 3
        with Session(target) as session:
            assert len(outbox.list_records(session, limit=20)) == 3


def test_process_once_targets_requested_record_not_older_pending(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        parser, snapshot = runtime_snapshot()
        monkeypatch.setattr(parser_registry, "load_active", lambda: parser)
        _publish_initial(parser, snapshot)
        service = _service(parser, snapshot)
        older = ingest.enqueue_raw("test.auth", RAW, service=service)
        selected = ingest.enqueue_raw("test.auth", RAW, context={"timezone": "UTC"}, service=service)

        report = ingest.process_pending(1, ingestion_id=selected["ingestion_id"], service_factory=lambda: service)

        assert [item["ingestion_id"] for item in report["processed"]] == [selected["ingestion_id"]]
        assert report["processed"][0]["status"] == "covered"
        with session_scope() as session:
            assert outbox.get(session, older["ingestion_id"])["status"] == "pending"
            assert outbox.get(session, selected["ingestion_id"])["status"] == "covered"


def test_missing_show_returns_nonzero(tmp_path, monkeypatch, capsys):
    with postgres_registry(tmp_path, monkeypatch):
        assert ingest.main(["--show", "missing"]) == 1
        assert "normalization_ingestion_not_found" in capsys.readouterr().out
