"""Persistent, target-scoped RAW ingestion outbox and autonomous worker."""
import argparse
from datetime import timedelta
import json
from pathlib import Path
import time

from parser_agent.agent.cli import make_agent
from parser_agent.agent.modes import StandaloneTargetMode, add_target_mode_argument, standalone_target_mode
from parser_agent.agent.observation import run_observation
from parser_agent.config import Settings
from parser_agent.engine import execute_observation
from parser_agent.services.runtime import runtime
from parser_agent.storage import ingestion as outbox
from parser_agent.storage.db import Session, advisory_unlock, try_advisory_lock, utc_datetime

WORKER_LOCK = "parser_ingestion_worker"


def enqueue_raw(
    raw: str,
    *,
    target_mode: StandaloneTargetMode | None = None,
    max_pending: int | None = None,
) -> dict:
    settings = Settings.from_env()
    selected_mode = standalone_target_mode(target_mode)
    identifier = outbox.ingestion_id(raw, selected_mode)
    trace_path = Path(settings.ingestion_trace_dir) / selected_mode / f"{identifier}.trace.jsonl"
    with runtime.session_scope() as session:
        return outbox.enqueue(
            session,
            raw,
            str(trace_path),
            target_mode=selected_mode,
            max_pending=settings.ingestion_max_pending if max_pending is None else max_pending,
        )


def _fail(session, ingestion_id: str, attempts: int, error: Exception, settings: Settings) -> dict:
    terminal = attempts >= settings.ingestion_max_attempts
    retry = None if terminal else utc_datetime() + timedelta(seconds=settings.ingestion_retry_seconds)
    result = outbox.mark_finished(
        session,
        ingestion_id,
        "dead_letter" if terminal else "failed",
        error=f"{type(error).__name__}: {error}",
        next_retry_at=retry,
    )
    assert result is not None
    return result


def process_pending(
    limit: int | None = None,
    agent=None,
    *,
    target_mode: StandaloneTargetMode | None = None,
) -> dict:
    settings = Settings.from_env()
    selected_mode = standalone_target_mode(target_mode)
    selected_limit = settings.ingestion_batch_limit if limit is None else limit
    processed = []
    lock_name = f"{WORKER_LOCK}:{selected_mode}"
    with Session(runtime.engine()) as lock_session:
        if not try_advisory_lock(lock_session, lock_name):
            return {"ok": True, "leader": False, "processed": [], "target_mode": selected_mode}
        try:
            with runtime.session_scope() as session:
                records = outbox.next_pending(session, selected_limit, target_mode=selected_mode)
            for record in records:
                ingestion_id = record["ingestion_id"]
                raw = record["raw"]
                attempts = record["attempts"] + 1
                try:
                    with runtime.session_scope() as session:
                        outbox.mark_running(session, ingestion_id)
                    if selected_mode == "mp":
                        from parser_agent.services.mp import runtime as mp_runtime

                        selected = mp_runtime.execute_observation(raw)
                        if selected["status"] != "unknown" and not selected["ok"]:
                            raise RuntimeError(selected["status"])
                    else:
                        selected = execute_observation(runtime.load_active(), raw)
                    if selected["ok"]:
                        with runtime.session_scope() as session:
                            result = outbox.mark_finished(
                                session,
                                ingestion_id,
                                "covered",
                                response={**selected, "target_mode": selected_mode},
                            )
                    else:
                        if agent is None:
                            agent = make_agent(selected_mode)
                        response, research_id = run_observation(
                            agent,
                            raw,
                            show_response=False,
                            show_tools=False,
                            compact_tools=True,
                            trace_path=Path(record["trace_path"]),
                            trace_context={"ingestion_id": ingestion_id, "target_mode": selected_mode},
                            target_mode=selected_mode,
                        )
                        from parser_agent.entrypoints import trace_analysis

                        trace_analysis.maybe_run(trigger="ingestion")
                        with runtime.session_scope() as session:
                            result = outbox.mark_finished(
                                session,
                                ingestion_id,
                                "researched",
                                response={
                                    **response.model_dump(mode="json"),
                                    "research_id": research_id,
                                    "target_mode": selected_mode,
                                },
                            )
                except Exception as error:
                    with runtime.session_scope() as session:
                        result = _fail(session, ingestion_id, attempts, error, settings)
                assert result is not None
                processed.append(result)
        finally:
            advisory_unlock(lock_session, WORKER_LOCK + ":" + selected_mode)
    return {
        "ok": all(item["status"] in {"covered", "researched"} for item in processed),
        "leader": True,
        "processed": processed,
        "target_mode": selected_mode,
    }


def recover_stale(stale_after_seconds: int | None = None) -> dict:
    settings = Settings.from_env()
    with runtime.session_scope() as session:
        threshold = settings.ingestion_stale_after_seconds if stale_after_seconds is None else stale_after_seconds
        changed = outbox.recover_stale(session, threshold)
    return {"ok": True, "recovered": changed}


def main() -> None:
    settings = Settings.from_env(require_database=False)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", nargs="?", help="RAW to enqueue and process once")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval-seconds", type=float, default=settings.ingestion_interval_seconds)
    parser.add_argument("--limit", type=int, default=settings.ingestion_batch_limit)
    parser.add_argument("--stale-after-seconds", type=int, default=settings.ingestion_stale_after_seconds)
    add_target_mode_argument(parser)
    args = parser.parse_args()
    if args.limit < 1 or args.interval_seconds <= 0 or args.stale_after_seconds < 1:
        parser.error("limits must be positive")
    selected_mode = standalone_target_mode(args.target_mode)
    if args.raw is not None:
        print(json.dumps(enqueue_raw(args.raw, target_mode=selected_mode), ensure_ascii=False))
    if args.watch:
        while True:
            print(json.dumps(recover_stale(args.stale_after_seconds), ensure_ascii=False), flush=True)
            report = process_pending(args.limit, target_mode=selected_mode)
            if report["processed"]:
                print(json.dumps(report, ensure_ascii=False), flush=True)
            try:
                time.sleep(args.interval_seconds)
            except KeyboardInterrupt:
                break
    elif args.raw is not None:
        print(json.dumps(process_pending(1, target_mode=selected_mode), ensure_ascii=False))
    else:
        parser.error("raw or --watch is required")


if __name__ == "__main__":
    main()

