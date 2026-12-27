"""Persistent ingestion with leased claims and exact-draft controller publication."""
import argparse
from datetime import timedelta
import json
from pathlib import Path
import time

from agent_core.trajectory import TrajectoryRecorder
from normalization_agent.config import ApiSettings
from normalization_agent.engine.normalize import normalize as normalize_record, same_value
from normalization_agent.engine.validate import validate_normalization
from normalization_agent.entrypoints.lease_heartbeat import LeaseHeartbeat
from normalization_agent.services import parser_registry
from normalization_agent.services.authoring import AuthoringNormalization
from normalization_agent.services.publication import publish_draft as publish_controller
from normalization_agent.services.runtime import RuntimeNormalization, get_ingestion, list_ingestion
from normalization_agent.storage import ingestion as outbox
from normalization_agent.storage.db import (
    Session,
    advisory_unlock,
    engine,
    session_scope,
    try_advisory_lock,
    utc_datetime,
)
from normalization_agent.storage.drafts import get_draft
from normalization_agent.storage.releases import load_active, load_release

WORKER_LOCK = "normalization_ingestion_worker"
DEFAULT_TASK = (
    "Normalize this observation using existing registry operations. Save a draft and submit the case; "
    "the ingestion controller will independently replay expected evidence before publishing the exact draft."
)


class PermanentIngestionError(RuntimeError):
    """An input pinned to an old parser release can never succeed by retrying."""


def _default_service_factory() -> type[RuntimeNormalization]:
    """One process runs one mode: the ingestion worker picks its runtime class at startup."""
    if ApiSettings().mode == "mp":
        from normalization_agent.services.mp.runtime import RuntimeMpNormalization
        return RuntimeMpNormalization
    return RuntimeNormalization


def _json_object(value: str) -> dict:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError("expected a JSON object")
    return parsed


def enqueue_raw(
    parser_id: str,
    raw: str,
    *,
    context: dict | None = None,
    expected: dict | None = None,
    task: str = "",
    service: RuntimeNormalization | None = None,
) -> dict:
    service = service or _default_service_factory()()
    parser_release = service.parser_snapshot.version
    identifier = outbox.identity(parser_id, parser_release, raw, context)
    with session_scope() as session:
        return outbox.enqueue(
            session, parser_id, parser_release, raw, context=context, expected=expected,
            task=task or DEFAULT_TASK, trace_path=f"tmp/normalization_ingestion/{identifier}",
        )


def _default_researcher(record: dict):
    def research(*args, **kwargs):
        from normalization_agent import agent as normalization_agent

        lifecycle_path = Path(record["trace_path"])
        kwargs["trajectory_path"] = lifecycle_path.with_name(
            f"{lifecycle_path.stem}.agent{lifecycle_path.suffix}",
        )
        kwargs["trace_context"] = {
            "ingestion_id": record["ingestion_id"],
            "attempt": record["attempts"],
            "lease_owner": record["lease_owner"],
        }
        return normalization_agent.suggest(*args, **kwargs)

    return research


def _expected_report(replay: dict, expected: dict) -> dict:
    """Ingestion expected output is an exact golden when supplied."""
    if not replay.get("ok"):
        return {"ok": False, "errors": replay.get("errors", [])}
    if not expected:
        return {"ok": True, "errors": []}
    normalized = replay.get("normalized", {})
    errors = []
    for name, expected_value in expected.items():
        if name not in normalized or not same_value(normalized[name], expected_value):
            errors.append({
                "error": "normalized_evidence_mismatch",
                "field": name,
                "expected": expected_value,
                "actual": normalized.get(name),
            })
    for name in sorted(set(normalized) - set(expected)):
        errors.append({"error": "unexpected_normalized_field", "field": name, "actual": normalized[name]})
    return {"ok": not errors, "errors": errors, "exact": True}


def _replay(service: RuntimeNormalization, evidence: dict, snapshot) -> dict:
    result = normalize_record(
        service.parser_snapshot,
        snapshot,
        evidence["parser_id"],
        evidence["raw"],
        context=evidence["context"],
        captures=evidence["captures"],
        trace=evidence["parser_trace"],
        formula_executor=service.formula_executor,
    )
    return result.model_dump(mode="json")


def _capture_and_replay(service: RuntimeNormalization, record: dict) -> tuple[dict, dict, dict]:
    if service.parser_snapshot.version != record["parser_release"]:
        raise PermanentIngestionError("stale_normalization_evidence")
    context = dict(record["context"])
    if context.get("reference_time") is None:
        # One persisted admission instant is reused on every retry; the engine never reads the clock.
        context["reference_time"] = record["created_at"]
    captured = service.ingest(
        record["parser_id"], record["raw"], context=context, expected=record["expected"],
    )
    if not captured.get("ok"):
        raise RuntimeError(str(captured.get("error") or "parser_context_not_proven"))
    evidence = captured["evidence"]
    replay = _replay(service, evidence, service.snapshot)
    return evidence, replay, _expected_report(replay, record["expected"])


def _validated_research_candidate(service: RuntimeNormalization, record: dict, evidence: dict, research: dict) -> dict:
    """Validate the exact saved candidate, never whichever active release is current."""
    case = research.get("case") or {}
    if not research.get("ok") or case.get("status") != "submitted":
        raise RuntimeError(str(research.get("error") or "normalization_ingestion_research_incomplete"))
    draft_result = research.get("draft") or {}
    if not draft_result.get("ok"):
        raise RuntimeError("normalization_draft_not_created")
    active = load_active()
    draft_id = draft_result.get("draft_id")
    if draft_id is None:
        state_hash = (research.get("validation") or {}).get("state_hash")
        if state_hash != active.content_hash():
            raise RuntimeError("normalization_draft_not_created")
        candidate = active
        base_release = active.version
    else:
        stored = get_draft(draft_id)
        if stored is None:
            raise RuntimeError("normalization_draft_not_found")
        if stored["status"] != "draft":
            raise RuntimeError("normalization_ingestion_research_incomplete")
        if stored["parser_release"] != record["parser_release"]:
            raise PermanentIngestionError("stale_normalization_evidence")
        candidate = stored["snapshot"]
        base_release = stored["base_release"]
    if active.version != base_release:
        raise RuntimeError("stale_normalization_draft")
    issues = validate_normalization(service.parser_snapshot, candidate, formula_executor=service.formula_executor)
    if issues:
        raise RuntimeError("normalization_validation_failed")
    replay = _replay(service, evidence, candidate)
    expected = _expected_report(replay, record["expected"])
    if not expected["ok"]:
        raise RuntimeError("normalization_ingestion_replay_failed")
    return {
        "draft_id": draft_id,
        "candidate": candidate,
        "base_release": base_release,
        "replay": replay,
        "expected": expected,
    }


def _publish_exact_candidate(record: dict, validated: dict, heartbeat: LeaseHeartbeat, formula_executor=None) -> dict:
    # Reload parser release immediately before the external publication mutation.
    heartbeat.fence()
    fresh_parser = parser_registry.load_active()
    if fresh_parser.version != record["parser_release"]:
        raise PermanentIngestionError("stale_normalization_evidence")
    if load_active().version != validated["base_release"]:
        raise RuntimeError("stale_normalization_draft")
    heartbeat.fence()
    draft_id = validated["draft_id"]
    if draft_id is not None:
        publication = publish_controller(draft_id, fresh_parser, formula_executor=formula_executor)
        if not publication.get("ok"):
            raise RuntimeError(str(publication.get("error") or "normalization_release_not_published"))
    else:
        publication = {"ok": True, "status": "unchanged", "version": validated["base_release"]}
    version = publication.get("version")
    released = load_release(version) if version is not None else None
    active = load_active()
    expected_hash = validated["candidate"].content_hash()
    if (
        released is None
        or released.content_hash() != expected_hash
        or active.version != released.version
        or active.content_hash() != expected_hash
    ):
        raise RuntimeError("normalization_release_not_published")
    return {
        **publication,
        "content_hash": expected_hash,
        "verified_version": released.version,
        "independent_replay": validated["replay"],
        "expected": validated["expected"],
    }


def _finish(record: dict, status: str, **kwargs) -> dict:
    with session_scope() as session:
        stored = outbox.mark_finished(
            session,
            record["ingestion_id"],
            status,
            lease_owner=record["lease_owner"],
            attempts=record["attempts"],
            **kwargs,
        )
    if stored is None:
        raise RuntimeError("normalization_ingestion_lease_lost")
    return stored


def _fail(record: dict, error: Exception, max_attempts: int) -> dict:
    terminal = isinstance(error, PermanentIngestionError) or record["attempts"] >= max_attempts
    delay = min(3600, 60 * (2 ** max(0, record["attempts"] - 1)))
    return _finish(
        record,
        "dead_letter" if terminal else "failed",
        error=f"{type(error).__name__}: {error}",
        next_retry_at=None if terminal else utc_datetime() + timedelta(seconds=delay),
    )


def process_pending(
    limit: int = 100,
    *,
    ingestion_id: str | None = None,
    researcher=None,
    service_factory=_default_service_factory,
    lease_seconds: int = 3600,
    max_attempts: int = 2,
) -> dict:
    processed = []
    with Session(engine()) as lock_session:
        if not try_advisory_lock(lock_session, WORKER_LOCK):
            return {"ok": True, "leader": False, "processed": []}
        # Session-level PostgreSQL locks belong to the connection: keep this transaction/connection
        # until advisory_unlock instead of releasing it to the pool at an intermediate commit.
        try:
            # Recovery and every JIT claim happen while this worker is the leader.
            with session_scope() as session:
                outbox.recover_stale(session, lease_seconds, max_attempts=max_attempts)
            for _ in range(limit):
                with session_scope() as session:
                    record = outbox.claim_next(
                        session, ingestion_id=ingestion_id, lease_seconds=lease_seconds,
                    )
                if record is None:
                    break
                assert record is not None
                claimed_id = record["ingestion_id"]
                claimed_owner = record["lease_owner"]
                claimed_attempts = record["attempts"]
                result = None
                lease_lost = False
                trace_path = Path(record["trace_path"])
                trace_path.parent.mkdir(parents=True, exist_ok=True)
                trajectory = TrajectoryRecorder(trace_path, {
                    "agent": "normalization",
                    "ingestion_id": record["ingestion_id"],
                    "parser_id": record["parser_id"],
                    "parser_release": record["parser_release"],
                    "attempt": record["attempts"],
                    "lease_owner": record["lease_owner"],
                })

                def renew() -> bool:
                    with session_scope() as session:
                        return outbox.renew_lease(
                            session,
                            claimed_id,
                            claimed_owner,
                            claimed_attempts,
                            lease_seconds=lease_seconds,
                        )

                heartbeat = LeaseHeartbeat(
                    renew, lease_seconds=lease_seconds, error_code="normalization_ingestion_lease_lost",
                )
                try:
                    heartbeat.start()
                    trajectory.record("ingestion_claimed", lease_expires_at=record["lease_expires_at"])
                    service = service_factory()
                    heartbeat.fence()  # capture_evidence persists evidence
                    evidence, replay, expected = _capture_and_replay(service, record)
                    trajectory.record(
                        "ingestion_replayed", ok=bool(replay.get("ok")), expected_ok=expected["ok"],
                        errors=[*replay.get("errors", []), *expected["errors"]],
                    )
                    if replay.get("ok") and expected["ok"]:
                        result = _finish(record, "covered", response={
                            "evidence_id": evidence["evidence_id"], "replay": replay, "expected": expected,
                        })
                    else:
                        trajectory.record("ingestion_research_start")
                        trajectory.flush()
                        heartbeat.fence()
                        research = AuthoringNormalization(service).research(
                            evidence["evidence_id"], record["task"] or DEFAULT_TASK,
                            researcher=researcher or _default_researcher(record), save=True, publish=False,
                        )
                        validated = _validated_research_candidate(service, record, evidence, research)
                        trajectory.record("ingestion_prepublication_replay", ok=True)
                        publication = _publish_exact_candidate(record, validated, heartbeat, formula_executor=service.formula_executor)
                        result = _finish(record, "researched", response={
                            "evidence_id": evidence["evidence_id"],
                            "research_id": research["research_id"],
                            "case_id": research["case_id"],
                            "release": publication.get("version"),
                            "research": research,
                            "publication": publication,
                            "independent_replay": publication["independent_replay"],
                        })
                except Exception as error:
                    trajectory.record("ingestion_error", error=f"{type(error).__name__}: {error}")
                    heartbeat.stop()
                    try:
                        result = _fail(record, error, max_attempts)
                    except RuntimeError as finish_error:
                        if str(finish_error) != "normalization_ingestion_lease_lost":
                            raise
                        lease_lost = True
                        current = get_ingestion(record["ingestion_id"])
                        if current is None:
                            raise
                        result = current
                finally:
                    heartbeat.stop()
                    if lease_lost:
                        trajectory.record("ingestion_lease_lost", status=result["status"] if result else "running")
                    elif result is not None:
                        trajectory.record("ingestion_finished", status=result["status"])
                    trajectory.close()
                assert result is not None
                processed.append(result)
                if ingestion_id is not None:
                    break
        finally:
            try:
                advisory_unlock(lock_session, WORKER_LOCK)
                lock_session.commit()
            except Exception:
                lock_session.invalidate()
                raise
    return {
        "ok": all(item["status"] in {"covered", "researched"} for item in processed),
        "leader": True,
        "processed": processed,
    }


def recover_stale(stale_after_seconds: int = 3600, *, max_attempts: int = 2) -> dict:
    with session_scope() as session:
        recovered = outbox.recover_stale(session, stale_after_seconds, max_attempts=max_attempts)
    return {"ok": True, "recovered": recovered}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", nargs="?", help="Exact RAW to enqueue and process once")
    parser.add_argument("--parser-id", default="")
    parser.add_argument("--context", type=_json_object, default={})
    parser.add_argument("--expected", type=_json_object, default={})
    parser.add_argument("--task", default="")
    parser.add_argument("--enqueue-only", action="store_true")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=5)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--stale-after-seconds", type=int, default=3600)
    parser.add_argument("--show", default="", help="Read one ingestion record")
    parser.add_argument("--list", action="store_true", help="Read the outbox without processing")
    parser.add_argument("--status", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if min(args.interval_seconds, args.limit, args.max_attempts, args.stale_after_seconds) < 1:
        parser.error("interval, limit, attempts and stale lease must be positive")
    if args.show:
        stored = get_ingestion(args.show)
        result = stored or {"ok": False, "error": "normalization_ingestion_not_found"}
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0 if stored is not None else 1
    if args.list:
        result = {"ok": True, "items": list_ingestion(args.status, args.limit)}
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0
    queued = None
    if args.raw is not None:
        if not args.parser_id:
            parser.error("--parser-id is required with RAW")
        queued = enqueue_raw(
            args.parser_id, args.raw, context=args.context, expected=args.expected, task=args.task,
        )
        print(json.dumps(queued, ensure_ascii=False, indent=2, default=str))
    if args.watch:
        while True:
            report = process_pending(
                args.limit, lease_seconds=args.stale_after_seconds, max_attempts=args.max_attempts,
            )
            if report["processed"]:
                print(json.dumps(report, ensure_ascii=False, indent=2, default=str), flush=True)
            try:
                time.sleep(args.interval_seconds)
            except KeyboardInterrupt:
                break
        return 0
    if queued is not None and not args.enqueue_only:
        report = process_pending(
            1, ingestion_id=queued["ingestion_id"], lease_seconds=args.stale_after_seconds,
            max_attempts=args.max_attempts,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        return 0 if report["ok"] else 1
    if args.raw is None:
        parser.error("RAW, --watch, --show or --list is required")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
