"""Persistent RAW ingestion outbox and sequential autonomous worker."""
import argparse
from datetime import timedelta
import json
from pathlib import Path
import time

from parser_agent.agent.cli import make_agent
from parser_agent.agent.observation import run_observation
from parser_agent.engine import execute_observation
from parser_agent.services import runtime
from parser_agent.storage import ingestion as outbox
from parser_agent.storage.db import Session, advisory_unlock, try_advisory_lock, utc_datetime

WORKER_LOCK = "parser_ingestion_worker"


def enqueue_raw(raw: str) -> dict:
    identifier = outbox.canonical_hash(raw)
    with runtime.session_scope() as session:
        return outbox.enqueue(session, raw, f"tmp/ingestion/{identifier}.trace.jsonl")


def _fail(session, ingestion_id: str, attempts: int, error: Exception) -> dict:
    terminal = attempts >= 2
    retry = None if terminal else utc_datetime() + timedelta(seconds=60)
    result = outbox.mark_finished(
        session,
        ingestion_id,
        "dead_letter" if terminal else "failed",
        error=f"{type(error).__name__}: {error}",
        next_retry_at=retry,
    )
    assert result is not None
    return result


def process_pending(limit: int = 100, agent=None) -> dict:
    processed = []
    with Session(runtime.engine()) as lock_session:
        if not try_advisory_lock(lock_session, WORKER_LOCK):
            return {"ok": True, "leader": False, "processed": []}
        try:
            with runtime.session_scope() as session:
                records = outbox.next_pending(session, limit)
            for record in records:
                ingestion_id = record["ingestion_id"]
                raw = record["raw"]
                attempts = record["attempts"] + 1
                try:
                    with runtime.session_scope() as session:
                        outbox.mark_running(session, ingestion_id)
                    selected = execute_observation(runtime.load_active(), raw)
                    if selected["dispatch_status"] == "covered":
                        with runtime.session_scope() as session:
                            result = outbox.mark_finished(
                                session, ingestion_id, "covered", response=selected,
                            )
                    else:
                        if agent is None:
                            agent = make_agent()
                        response, research_id = run_observation(
                            agent,
                            raw,
                            show_response=False,
                            show_tools=False,
                            compact_tools=True,
                            trace_path=Path(record["trace_path"]),
                            trace_context={"ingestion_id": ingestion_id},
                        )
                        from parser_agent.entrypoints import trace_analysis

                        trace_analysis.maybe_run(trigger="ingestion")
                        with runtime.session_scope() as session:
                            result = outbox.mark_finished(
                                session,
                                ingestion_id,
                                "researched",
                                response={**response.model_dump(mode="json"), "research_id": research_id},
                            )
                except Exception as error:
                    with runtime.session_scope() as session:
                        result = _fail(session, ingestion_id, attempts, error)
                assert result is not None
                processed.append(result)
        finally:
            advisory_unlock(lock_session, WORKER_LOCK)
    return {"ok": all(item["status"] in {"covered", "researched"} for item in processed), "leader": True, "processed": processed}


def recover_stale(stale_after_seconds: int = 3600) -> dict:
    with runtime.session_scope() as session:
        changed = outbox.recover_stale(session, stale_after_seconds)
    return {"ok": True, "recovered": changed}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", nargs="?", help="RAW to enqueue and process once")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=5)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--stale-after-seconds", type=int, default=3600)
    args = parser.parse_args()
    if args.limit < 1 or args.interval_seconds < 1 or args.stale_after_seconds < 1:
        parser.error("limits must be positive")
    if args.raw is not None:
        print(json.dumps(enqueue_raw(args.raw), ensure_ascii=False))
    if args.watch:
        while True:
            print(json.dumps(recover_stale(args.stale_after_seconds), ensure_ascii=False), flush=True)
            report = process_pending(args.limit)
            if report["processed"]:
                print(json.dumps(report, ensure_ascii=False), flush=True)
            try:
                time.sleep(args.interval_seconds)
            except KeyboardInterrupt:
                break
    elif args.raw is not None:
        print(json.dumps(process_pending(1), ensure_ascii=False))
    else:
        parser.error("raw or --watch is required")


if __name__ == "__main__":
    main()
