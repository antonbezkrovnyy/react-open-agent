"""Autonomous Dream scheduler for registry maintenance (not code evolution).

Review and apply are independent durable runs. Baselines advance only after a
successful run. Failed runs are retried, then become dead_letter. All artifacts
are available as gzip JSONL through the read-only runtime API.
"""
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

from agent_core.trajectory import TrajectoryRecorder
from parser_agent.agent.modes import StandaloneTargetMode, standalone_target_mode
from parser_agent.agent.prompts import REGISTRY_RESEARCH_PROMPT, prompt_hash, system_prompt
from parser_agent.agent.tools import registry_tools
from parser_agent.config import Settings
from parser_agent.domain.models.primitives import canonical_hash
from parser_agent.entrypoints import dream as dream_entrypoint
from parser_agent.services import exchange as exchange_service
from parser_agent.services.runtime import runtime
from parser_agent.services.dream import DreamRequest
from parser_agent.storage import dream_artifacts, dream_runs
from parser_agent.storage.db import advisory_unlock, try_advisory_lock, utc_datetime
from parser_agent.storage.models import MetadataRecord
from parser_agent.storage.db import Session as DbSession

TERMINAL_SUCCESS = "succeeded"
TERMINAL_FAILURE = "failed"
TERMINAL_DEAD_LETTER = "dead_letter"
TERMINAL_INTERRUPTED = "interrupted"


def _tool_schema_hash(target_mode: StandaloneTargetMode) -> str:
    return canonical_hash([{
        "name": tool.name,
        "description": tool.description,
        "args": tool.args,
    } for tool in registry_tools(target_mode)])


def _commit_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return os.getenv("GIT_COMMIT", "")


def _source_provenance(target_mode: StandaloneTargetMode) -> dict:
    status = subprocess.check_output(
        ["git", "status", "--porcelain"], text=True, stderr=subprocess.DEVNULL,
    ).strip()
    sources = {}
    listed = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        text=True,
        stderr=subprocess.DEVNULL,
    )
    for name in listed.splitlines():
        path = Path(name)
        try:
            sources[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            sources[name] = "missing"
    return {
        "worktree_dirty": bool(status),
        "source_snapshot_sha256": canonical_hash(sources),
        "system_prompt_sha256": prompt_hash(system_prompt(target_mode)),
        "observation_template_sha256": prompt_hash(REGISTRY_RESEARCH_PROMPT),
    }


def _baseline_key(mode: str, target_mode: StandaloneTargetMode) -> str:
    return f"dream:baseline:{target_mode}:{mode}"


def _read_baseline(mode: str, target_mode: StandaloneTargetMode | None = None) -> dict:
    selected_mode = standalone_target_mode(target_mode)
    with runtime.session_scope() as session:
        record = session.get(MetadataRecord, _baseline_key(mode, selected_mode))
        value = record.value if record is not None else None
    if value is None:
        return {"parser_ids": [], "at": None}
    return json.loads(value)


def _save_baseline(mode: str, target_mode: StandaloneTargetMode | None, snapshot, at: datetime) -> None:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    selected_mode = standalone_target_mode(target_mode)
    value = json.dumps({"parser_ids": sorted(item.parser_id for item in snapshot.parsers), "at": at.isoformat()})
    with runtime.session_scope() as session:
        session.execute(pg_insert(MetadataRecord).values(
            key=_baseline_key(mode, selected_mode), value=value,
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
    selected_mode = standalone_target_mode(options.get("target_mode"))
    dream_run_id = uuid4().hex
    snapshot = runtime.load_active()
    run_dir = Path("tmp") / "dream_runs" / dream_run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    evidence = _evidence(mode, raws)
    manifest = {
        "dream_run_id": dream_run_id,
        "trigger": trigger,
        "mode": mode,
        "target_mode": selected_mode,
        "status": "running",
        "base_release": snapshot.version,
        "parser_ids": [item.parser_id for item in snapshot.parsers],
        "evidence_count": len(evidence),
        "options": options,
        "code_commit": _commit_sha(),
        "tool_schema_sha256": _tool_schema_hash(selected_mode),
        **_source_provenance(selected_mode),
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
    _write_json(run_dir / "tools.schema.json", [{
        "name": tool.name,
        "description": tool.description,
        "args": tool.args,
    } for tool in registry_tools(selected_mode)])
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
                DreamRequest(trigger="automatic"),
                evidence,
                dream_run_id=dream_run_id,
                trace_dir=run_dir,
                target_mode=selected_mode,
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
            ("tools_schema", run_dir / "tools.schema.json"),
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
        return ok, {"dream_run_id": dream_run_id, "mode": mode, "target_mode": selected_mode, "ok": ok, "report": report, "trace_path": str(trace_path), "options": options}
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
            ("tools_schema", run_dir / "tools.schema.json"),
            ("localization_trace", run_dir / "localization.trace.jsonl"),
        ):
            _store_artifact(dream_run_id, kind, path)
        for path in sorted((run_dir / "observations").glob("*.trace.jsonl")):
            _store_artifact(dream_run_id, f"observation:{path.name}", path)
        _finish_run(dream_run_id, TERMINAL_FAILURE, report, {}, error_code)
        return False, {"dream_run_id": dream_run_id, "mode": mode, "target_mode": selected_mode, "ok": False, "report": report, "trace_path": str(trace_path), "options": options}


def _latest_dead_letter_apply(target_mode: StandaloneTargetMode | None = None) -> dict | None:
    selected_mode = standalone_target_mode(target_mode)
    with runtime.session_scope() as session:
        scan_limit = Settings.from_env(require_database=False).dream_run_scan_limit
        runs = dream_runs.list_runs(session, status=TERMINAL_DEAD_LETTER, limit=scan_limit)
    matches = [
        run for run in runs
        if run["mode"] == "apply" and run["options"].get("target_mode", "native") == selected_mode
    ]
    return matches[0] if matches else None


def _retry_allowed(now: datetime, target_mode: StandaloneTargetMode | None = None) -> bool:
    latest = _latest_dead_letter_apply(target_mode)
    if latest is None:
        return True
    next_retry = latest["options"].get("next_retry_at")
    return next_retry is None or datetime.fromisoformat(next_retry) <= now


def _mark_dead_letter_backoff(run: dict, previous: dict | None) -> None:
    previous_delay = 0 if previous is None else int(previous["options"].get("backoff_seconds", 0))
    settings = Settings.from_env(require_database=False)
    delay = min(
        settings.dream_backoff_max_seconds,
        max(
            settings.dream_backoff_min_seconds,
            previous_delay * 2 if previous_delay else settings.dream_backoff_min_seconds,
        ),
    )
    options = {
        **run.get("options", {}),
        "backoff_seconds": delay,
        "next_retry_at": (utc_datetime() + timedelta(seconds=delay)).isoformat(),
    }
    with runtime.session_scope() as session:
        dream_runs.update_run(
            session,
            run["dream_run_id"],
            status=TERMINAL_DEAD_LETTER,
            report=run["report"],
            metrics={},
            error="dream_attempts_exhausted",
            options=options,
        )
        dream_artifacts.prune_artifacts(session)
    run["next_retry_at"] = options["next_retry_at"]
    run["backoff_seconds"] = delay


def _execute_with_retries(
    mode: str,
    trigger: str,
    raws: list[str] | None,
    max_attempts: int,
    target_mode: StandaloneTargetMode | None = None,
) -> dict:
    selected_mode = standalone_target_mode(target_mode)
    retry_of = None
    for attempt in range(1, max_attempts + 1):
        options = {
            "attempt": attempt,
            "max_attempts": max_attempts,
            "retry_of": retry_of,
            "target_mode": selected_mode,
        }
        ok, run = _run_once(mode, trigger, raws, options)
        retry_of = run["dream_run_id"]
        if ok:
            return run
    run["status"] = TERMINAL_DEAD_LETTER
    previous = _latest_dead_letter_apply(selected_mode)
    _mark_dead_letter_backoff(run, previous)
    return run


def _maybe_run_unlocked(
    *,
    trigger: str,
    apply: bool = False,
    raws: list[str] | None = None,
    threshold: int | None = None,
    max_age_seconds: int | None = None,
    max_attempts: int | None = None,
    force: bool = False,
    target_mode: StandaloneTargetMode | None = None,
) -> dict:
    """Execute due review/apply runs without human involvement."""
    settings = Settings.from_env(require_database=False)
    selected_mode = standalone_target_mode(target_mode)
    threshold = settings.dream_review_parsers if threshold is None else threshold
    max_age_seconds = settings.dream_max_age_seconds if max_age_seconds is None else max_age_seconds
    max_attempts = settings.dream_max_attempts if max_attempts is None else max_attempts
    now = utc_datetime()
    snapshot = runtime.load_active()
    results = []
    review_baseline = _read_baseline("review", selected_mode)
    review_new = _new_parser_ids(snapshot, review_baseline)
    review_age = _baseline_age(review_baseline, now)
    review_due = force or len(review_new) >= threshold or (
        review_age is not None and review_age >= max_age_seconds
    )
    if review_due:
        result = _execute_with_retries("review", trigger, raws, max_attempts, selected_mode)
        results.append(result)
        if result["ok"]:
            _save_baseline("review", selected_mode, runtime.load_active(), now)
    if apply:
        apply_baseline = _read_baseline("apply", selected_mode)
        apply_new = _new_parser_ids(snapshot, apply_baseline)
        apply_age = _baseline_age(apply_baseline, now)
        actionable = _has_actionable_feedback()
        apply_due = _retry_allowed(now, selected_mode) and (
            force or actionable or len(apply_new) >= threshold or (
                apply_age is not None and apply_age >= max_age_seconds
            )
        )
        if apply_due:
            result = _execute_with_retries("apply", trigger, raws, max_attempts, selected_mode)
            results.append(result)
            if result["ok"]:
                _save_baseline("apply", selected_mode, runtime.load_active(), now)
    return {
        "ok": all(item["ok"] for item in results) if results else True,
        "due": bool(results),
        "runs": results,
        "new_review_parsers": review_new,
        "target_mode": selected_mode,
    }


def _has_actionable_feedback() -> bool:
    if exchange_service.list_messages(status="open", recipient="parser"):
        return True
    recovered = set(dream_entrypoint.RECOVERED_FEEDBACK_CATEGORIES)
    return any(
        item["blocking"] or item["category"] in recovered
        for item in runtime.list_feedback("open", agent="parser", inbox=True)
    )


def maybe_run(**kwargs) -> dict:
    """Serialize scheduler work per target with a PostgreSQL advisory lock."""
    selected_mode = standalone_target_mode(kwargs.get("target_mode"))
    kwargs["target_mode"] = selected_mode
    lock_name = f"parser_dream_registry:{selected_mode}"
    with DbSession(runtime.engine()) as session:
        if not try_advisory_lock(session, lock_name):
            return {"ok": True, "due": False, "leader": False, "runs": []}
        try:
            return _maybe_run_unlocked(**kwargs)
        finally:
            advisory_unlock(session, lock_name)


def recover_interrupted_runs(stale_after_seconds: int = 3600) -> dict:
    """Mark stale pending/running runs interrupted; baselines are untouched."""
    now = utc_datetime()
    changed = []
    with runtime.session_scope() as session:
        for status in ("pending", "running"):
            scan_limit = Settings.from_env(require_database=False).dream_run_scan_limit
            for run in dream_runs.list_runs(session, status=status, limit=scan_limit):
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
