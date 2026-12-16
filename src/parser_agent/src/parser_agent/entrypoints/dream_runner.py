"""Autonomous Dream scheduler for registry maintenance (not code evolution).

Review and apply are independent durable runs. Baselines advance only after a
successful run. Failed runs are retried, then become dead_letter. All artifacts
are available as gzip JSONL through the read-only runtime API.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

from agent_core.trajectory import TrajectoryRecorder
from parser_agent.agent.tools import REGISTRY_TOOLS
from parser_agent.domain.models.primitives import canonical_hash
from parser_agent.entrypoints import dream as dream_entrypoint
from parser_agent.services import exchange as exchange_service
from parser_agent.services import runtime
from parser_agent.services.dream import DreamRequest
from parser_agent.storage import dream_artifacts, dream_runs
from parser_agent.storage.db import utc_datetime
from parser_agent.storage.models import MetadataRecord

TERMINAL_SUCCESS = "succeeded"
TERMINAL_FAILURE = "failed"
TERMINAL_DEAD_LETTER = "dead_letter"
TERMINAL_INTERRUPTED = "interrupted"


def _tool_schema_hash() -> str:
    return canonical_hash([{
        "name": tool.name,
        "description": tool.description,
        "args": tool.args,
    } for tool in REGISTRY_TOOLS])


def _commit_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return os.getenv("GIT_COMMIT", "")


def _baseline_key(mode: str) -> str:
    return f"dream:baseline:{mode}"


def _read_baseline(mode: str) -> dict:
    with runtime.session_scope() as session:
        record = session.get(MetadataRecord, _baseline_key(mode))
        value = record.value if record is not None else None
    if value is None:
        return {"parser_ids": [], "at": None}
    return json.loads(value)


def _save_baseline(mode: str, snapshot, at: datetime) -> None:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    value = json.dumps({"parser_ids": sorted(item.parser_id for item in snapshot.parsers), "at": at.isoformat()})
    with runtime.session_scope() as session:
        session.execute(pg_insert(MetadataRecord).values(
            key=_baseline_key(mode), value=value,
        ).on_conflict_do_update(
            index_elements=[MetadataRecord.key], set_={"value": value},
        ))


def _new_parser_ids(snapshot, baseline: dict) -> list[str]:
    previous = set(baseline.get("parser_ids", []))
    return sorted(item.parser_id for item in snapshot.parsers if item.parser_id not in previous)


def _baseline_age(baseline: dict, now: datetime) -> int | None:
    value = baseline.get("at")
    if not value:
        return None
    return max(0, int((now - datetime.fromisoformat(value)).total_seconds()))


def _evidence(mode: str, raws: list[str] | None) -> list[str]:
    if raws is not None:
        return list(dict.fromkeys(raws))
    if mode == "review":
        return []
    snapshot = runtime.load_active()
    evidence = [case.raw for parser in snapshot.parsers for case in parser.evidence]
    inbox = exchange_service.list_messages(status="open", recipient="parser")
    evidence.extend(raw for item in inbox for raw in item["evidence"])
    return list(dict.fromkeys(evidence))


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def _store_artifact(dream_run_id: str, kind: str, path: Path) -> None:
    if not path.exists():
        return
    with runtime.session_scope() as session:
        dream_artifacts.put_artifact(session, dream_run_id, kind, path)


def _finish_run(
    dream_run_id: str,
    status: str,
    report: dict,
    metrics: dict,
    error: str | None,
) -> None:
    with runtime.session_scope() as session:
        dream_runs.update_run(
            session, dream_run_id, status=status, report=report, metrics=metrics, error=error,
        )
        dream_artifacts.prune_artifacts(session)


def _run_once(mode: str, trigger: str, raws: list[str] | None, options: dict) -> tuple[bool, dict]:
    dream_run_id = uuid4().hex
    snapshot = runtime.load_active()
    run_dir = Path("tmp") / "dream_runs" / dream_run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    evidence = _evidence(mode, raws)
    manifest = {
        "dream_run_id": dream_run_id,
        "trigger": trigger,
        "mode": mode,
        "status": "running",
        "base_release": snapshot.version,
        "parser_ids": [item.parser_id for item in snapshot.parsers],
        "evidence_count": len(evidence),
        "options": options,
        "code_commit": _commit_sha(),
        "tool_schema_sha256": _tool_schema_hash(),
        "created_at": utc_datetime().isoformat(),
    }
    trace_path = run_dir / "dream.trace.jsonl"
    with runtime.session_scope() as session:
        dream_runs.create_run(
            session,
            dream_run_id,
            trigger=trigger,
            mode=mode,
            base_release=snapshot.version,
            parser_ids=manifest["parser_ids"],
            evidence=evidence,
            options=options,
            trace_path=str(trace_path),
        )
        dream_runs.update_run(session, dream_run_id, status="running", report=manifest, metrics={})
    _write_json(run_dir / "manifest.json", manifest)
    recorder = TrajectoryRecorder(trace_path, {
        "dream_run_id": dream_run_id,
        "trigger": trigger,
        "mode": mode,
    })
    try:
        if mode == "review":
            recorder.record("analysis_start")
            report = runtime.run_dream(DreamRequest(trigger="automatic"), evidence)
            _write_json(run_dir / "analysis.json", report)
            ok = True
            metrics = {"candidates": report["summary"]["candidates"]}
            recorder.record("analysis_completed", ok=ok, candidates=metrics["candidates"])
        else:
            recorder.record("application_start")
            report = dream_entrypoint.apply_dream(
                DreamRequest(trigger="automatic"), evidence, dream_run_id=dream_run_id, trace_dir=run_dir,
            )
            _write_json(run_dir / "application.json", report)
            ok = report["application"]["ok"]
            metrics = {
                "model_calls": report["application"]["recovery"]["model_calls"],
                "covered": report["application"]["verification"]["covered"],
            }
            recorder.record("application_completed", ok=ok, **metrics)
        recorder.record("dream_end", ok=ok)
        recorder.close()
        manifest = {**manifest, "status": TERMINAL_SUCCESS if ok else TERMINAL_FAILURE, "metrics": metrics}
        _write_json(run_dir / "manifest.json", manifest)
        for kind, path in (
            ("manifest", run_dir / "manifest.json"),
            ("dream_trace", trace_path),
            ("analysis", run_dir / "analysis.json"),
            ("application", run_dir / "application.json"),
            ("localization_trace", run_dir / "localization.trace.jsonl"),
        ):
            _store_artifact(dream_run_id, kind, path)
        for path in sorted((run_dir / "observations").glob("*.trace.jsonl")):
            _store_artifact(dream_run_id, f"observation:{path.name}", path)
        _finish_run(
            dream_run_id,
            TERMINAL_SUCCESS if ok else TERMINAL_FAILURE,
            report,
            metrics,
            None if ok else "dream_application_failed",
        )
        return ok, {"dream_run_id": dream_run_id, "mode": mode, "ok": ok, "report": report, "trace_path": str(trace_path)}
    except Exception as error:
        error_code = type(error).__name__
        try:
            recorder.record("trace_error", error=error_code)
            recorder.close()
        except Exception:
            pass
        report = {"ok": False, "error": error_code}
        _write_json(run_dir / "application.json", report)
        for kind, path in (
            ("manifest", run_dir / "manifest.json"),
            ("dream_trace", trace_path),
            ("application", run_dir / "application.json"),
            ("localization_trace", run_dir / "localization.trace.jsonl"),
        ):
            _store_artifact(dream_run_id, kind, path)
        for path in sorted((run_dir / "observations").glob("*.trace.jsonl")):
            _store_artifact(dream_run_id, f"observation:{path.name}", path)
        _finish_run(dream_run_id, TERMINAL_FAILURE, report, {}, error_code)
        return False, {"dream_run_id": dream_run_id, "mode": mode, "ok": False, "report": report, "trace_path": str(trace_path)}


def _execute_with_retries(mode: str, trigger: str, raws: list[str] | None, max_attempts: int) -> dict:
    retry_of = None
    for attempt in range(1, max_attempts + 1):
        options = {"attempt": attempt, "max_attempts": max_attempts, "retry_of": retry_of}
        ok, run = _run_once(mode, trigger, raws, options)
        retry_of = run["dream_run_id"]
        if ok:
            return run
    run["status"] = TERMINAL_DEAD_LETTER
    with runtime.session_scope() as session:
        dream_runs.update_run(
            session,
            run["dream_run_id"],
            status=TERMINAL_DEAD_LETTER,
            report=run["report"],
            metrics={},
            error="dream_attempts_exhausted",
        )
        dream_artifacts.prune_artifacts(session)
    return run


def maybe_run(
    *,
    trigger: str,
    apply: bool = False,
    raws: list[str] | None = None,
    threshold: int = 3,
    max_age_seconds: int = 86400,
    max_attempts: int = 2,
    force: bool = False,
) -> dict:
    """Execute due review/apply runs without human involvement."""
    now = utc_datetime()
    snapshot = runtime.load_active()
    results = []
    review_baseline = _read_baseline("review")
    review_new = _new_parser_ids(snapshot, review_baseline)
    review_age = _baseline_age(review_baseline, now)
    review_due = force or len(review_new) >= threshold or (
        review_age is not None and review_age >= max_age_seconds
    )
    if review_due:
        result = _execute_with_retries("review", trigger, raws, max_attempts)
        results.append(result)
        if result["ok"]:
            _save_baseline("review", runtime.load_active(), now)
    if apply:
        apply_baseline = _read_baseline("apply")
        apply_new = _new_parser_ids(snapshot, apply_baseline)
        apply_age = _baseline_age(apply_baseline, now)
        actionable = exchange_service.list_messages(status="open", recipient="parser")
        apply_due = force or bool(actionable) or len(apply_new) >= threshold or (
            apply_age is not None and apply_age >= max_age_seconds
        )
        if apply_due:
            result = _execute_with_retries("apply", trigger, raws, max_attempts)
            results.append(result)
            if result["ok"]:
                _save_baseline("apply", runtime.load_active(), now)
    return {
        "ok": all(item["ok"] for item in results) if results else True,
        "due": bool(results),
        "runs": results,
        "new_review_parsers": review_new,
    }


def recover_interrupted_runs(stale_after_seconds: int = 3600) -> dict:
    """Mark stale pending/running runs interrupted; baselines are untouched."""
    now = utc_datetime()
    changed = []
    with runtime.session_scope() as session:
        for status in ("pending", "running"):
            for run in dream_runs.list_runs(session, status=status, limit=1000):
                started = run["started_at"] or run["created_at"]
                age = (now - datetime.fromisoformat(started)).total_seconds()
                if age < stale_after_seconds:
                    continue
                changed.append(run["dream_run_id"])
                dream_runs.update_run(
                    session,
                    run["dream_run_id"],
                    status=TERMINAL_INTERRUPTED,
                    report=run["report"],
                    metrics=run["metrics"],
                    error="dream_lease_expired",
                )
    return {"ok": True, "interrupted": changed}
