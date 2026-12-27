"""Durable, lease-fenced autonomous maintenance of Normalization Registry."""
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

from agent_core.dream_trigger import DreamTrigger
from agent_core.trajectory import TrajectoryRecorder
from normalization_agent.agent.dream import run_dream
from normalization_agent.agent.prompts import REGISTRY_RESEARCH_PROMPT, prompt_hash, system_prompt
from normalization_agent.agent.session import NormalizationSession
from normalization_agent.agent.tools import build_tools
from normalization_agent.config import ApiSettings
from normalization_agent.entrypoints.lease_heartbeat import LeaseHeartbeat
from normalization_agent.services.runtime import RuntimeNormalization
from normalization_agent.services.workbench import normalization_work
from normalization_agent.storage import dream_artifacts, dream_runs
from normalization_agent.storage.db import (
    Session as DbSession,
    advisory_unlock,
    as_utc_datetime,
    engine as db_engine,
    insert_for,
    session_scope,
    try_advisory_lock,
    utc_datetime,
)
from normalization_agent.storage.feedback import list_feedback
from normalization_agent.storage.models import NormalizationDreamRunRecord, NormalizationMetadataRecord
from normalization_agent.storage.transformations import list_requirements
from parser_agent.domain.models.primitives import canonical_hash

REGISTRY_LOCK = "normalization_dream_registry"
TERMINAL_SUCCESS = "succeeded"
TERMINAL_FAILURE = "failed"
TERMINAL_DEAD_LETTER = "dead_letter"
TERMINAL_INTERRUPTED = "interrupted"
ACTIONABLE_FEEDBACK_CATEGORIES = {"extraction_requirement", "unsupported_transform"}


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def _commit_sha(root: Path | None = None) -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL, cwd=root,
        ).strip()
    except Exception:
        return os.getenv("GIT_COMMIT", "")


def _source_provenance() -> dict:
    """Commit, dirty status and source hashes all describe one repository root."""
    sources: dict[str, str] = {}
    dirty: bool | None = None
    commit = os.getenv("GIT_COMMIT", "")
    try:
        root = Path(subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], text=True, stderr=subprocess.DEVNULL,
        ).strip())
        commit = _commit_sha(root)
        dirty = bool(subprocess.check_output(
            ["git", "status", "--porcelain"], text=True, stderr=subprocess.DEVNULL, cwd=root,
        ).strip())
        listed = subprocess.check_output(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            text=True,
            stderr=subprocess.DEVNULL,
            cwd=root,
        )
        for name in listed.splitlines():
            try:
                sources[name] = hashlib.sha256((root / name).read_bytes()).hexdigest()
            except OSError:
                sources[name] = "missing"
    except Exception:
        sources = {"": "unavailable"}
        dirty = None
    return {
        "code_commit": commit,
        "worktree_dirty": dirty,
        "source_snapshot_sha256": canonical_hash(sources),
        "system_prompt_sha256": prompt_hash(system_prompt()),
        "observation_template_sha256": prompt_hash(REGISTRY_RESEARCH_PROMPT),
    }


def _runtime_type() -> type[RuntimeNormalization]:
    """One process runs one mode: the durable Dream worker picks its runtime class at startup."""
    if ApiSettings().mode == "mp":
        from normalization_agent.services.mp.runtime import RuntimeMpNormalization
        return RuntimeMpNormalization
    return RuntimeNormalization


def _tool_schemas(service: RuntimeNormalization) -> dict:
    parser_snapshot = service.parser_snapshot
    snapshot = service.snapshot
    if not parser_snapshot.parsers:
        return {"available": False, "reason": "no_parser_session", "tools": []}
    parser_id = sorted(item.parser_id for item in parser_snapshot.parsers)[0]
    session = NormalizationSession(
        "Dream tool schema capture", "", parser_id,
        normalization_work(snapshot, parser_id), parser_snapshot, snapshot,
    )
    tools = [{"name": tool.name, "description": tool.description, "args": tool.args} for tool in build_tools(session)]
    return {"available": True, "reason": "", "tools": tools}


def _baseline_key(mode: str) -> str:
    return f"dream:baseline:{mode}"


def _empty_baseline() -> dict:
    return {"at": None, "material": {}, "requirements": {}, "feedback": {}}


def _read_baseline(mode: str) -> dict:
    with session_scope() as session:
        record = session.get(NormalizationMetadataRecord, _baseline_key(mode))
        value = record.value if record is not None else None
    if value is None:
        return _empty_baseline()
    return {**_empty_baseline(), **json.loads(value)}


def _save_baseline(mode: str, state: dict, at: datetime) -> None:
    value = json.dumps({
        "at": as_utc_datetime(at).isoformat(),
        "material": state["material"],
        "requirements": state["requirements"],
        "feedback": state["feedback"],
    }, ensure_ascii=False, sort_keys=True)
    with session_scope() as session:
        session.execute(insert_for(session, NormalizationMetadataRecord).values(
            key=_baseline_key(mode), value=value,
        ).on_conflict_do_update(index_elements=[NormalizationMetadataRecord.key], set_={"value": value}))


def _behavioral_material(service: RuntimeNormalization) -> dict[str, str]:
    snapshot = service.snapshot
    material: dict[str, str] = {}
    for field in snapshot.normalization_fields:
        material[f"field:{field.name}"] = canonical_hash({"type": field.type, "allowed_values": field.allowed_values})
    for lookup in snapshot.lookups:
        material[f"lookup:{lookup.name}"] = canonical_hash({"entries": lookup.entries, "on_unknown": lookup.on_unknown})
    for transform in snapshot.transforms:
        material[f"transform:{transform.name}"] = canonical_hash({
            "implementation": transform.implementation,
            "input_type": transform.input_type,
            "output_type": transform.output_type,
            "output_fields": transform.output_fields,
            "positive_examples": [item.model_dump(mode="json") for item in transform.positive_examples],
            "negative_examples": [item.model_dump(mode="json") for item in transform.negative_examples],
        })
    for component in snapshot.normalization_components:
        material[f"component:{component.name}"] = canonical_hash({
            "inputs": component.inputs,
            "rules": [item.model_dump(mode="json") for item in component.rules],
        })
    for profile in snapshot.normalization_profiles:
        material[f"profile:{profile.parser_id}"] = canonical_hash({
            "parser_release": profile.parser_release,
            "parser_schema_version": profile.parser_schema_version,
            "rules": [item.model_dump(mode="json") for item in profile.rules],
            "components": [item.model_dump(mode="json") for item in profile.components],
            "required_fields": profile.required_fields,
            "allowed_fields": profile.allowed_fields,
            "conflict_policy": profile.conflict_policy,
            "evidence": [item.model_dump(mode="json") for item in profile.evidence],
            "negative_evidence": profile.negative_evidence,
        })
    return material


def _current_state(service: RuntimeNormalization) -> dict:
    with session_scope() as session:
        requirements = list_requirements(session, status=None, limit=100000)
    return {
        "material": _behavioral_material(service),
        "requirements": {item["requirement_id"]: int(item["revision"]) for item in requirements},
        "feedback": {
            str(item["id"]): int(item["occurrences"])
            for item in list_feedback("open")
            if item["blocking"] or item["category"] in ACTIONABLE_FEEDBACK_CATEGORIES
        },
    }


def _changes(baseline: dict, state: dict) -> dict:
    changed: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    for section in ("material", "requirements", "feedback"):
        previous = baseline.get(section) or {}
        current = state[section]
        keys = sorted(key for key in set(previous) | set(current) if previous.get(key) != current.get(key))
        changed[section] = keys
        if section == "material":
            counts[section] = len(keys)
        else:
            counts[section] = sum(
                max(1, int(current.get(key, 0)) - int(previous.get(key, 0))) if key in current else 1
                for key in keys
            )
    return {
        "sections": changed,
        "counts": counts,
        "inputs": sum(counts.values()),
        "new_profiles": [
            key.split(":", 1)[1] for key in changed["material"]
            if key.startswith("profile:") and key not in (baseline.get("material") or {})
        ],
    }


def _task_key(mode: str, changes: dict) -> str:
    return canonical_hash({"agent": "normalization", "mode": mode, "changes": changes["sections"]})


def _due(mode: str, baseline: dict, state: dict, *, threshold: int, max_age_seconds: int, now: datetime) -> dict:
    changes = _changes(baseline, state)
    last_run_at = as_utc_datetime(baseline["at"]) if baseline.get("at") else None
    trigger = DreamTrigger(max_age_seconds=max_age_seconds, min_new_inputs=threshold)
    verdict = trigger.due(last_run_at=last_run_at, inputs_since_last_run=changes["inputs"], now=as_utc_datetime(now))
    return {
        **verdict,
        "mode": mode,
        "changes": changes,
        "task_key": _task_key(mode, changes),
        "trigger": {"max_age_seconds": max_age_seconds, "min_new_inputs": threshold},
    }


def _retry_allowed(task_key: str, mode: str, now: datetime) -> bool:
    with session_scope() as session:
        latest = dream_runs.latest_task_run(session, task_key, mode)
    if latest is None:
        return True
    if latest["status"] == TERMINAL_DEAD_LETTER:
        return False
    if not latest.get("next_retry_at"):
        return True
    return as_utc_datetime(latest["next_retry_at"]) <= as_utc_datetime(now)


def _store_artifact(dream_run_id: str, kind: str, path: Path) -> None:
    if path.exists():
        with session_scope() as session:
            dream_artifacts.put_artifact(session, dream_run_id, kind, path)


def _store_run_artifacts(run_dir: Path, dream_run_id: str, *, best_effort: bool = False) -> None:
    for kind, name in (
        ("manifest", "manifest.json"),
        ("dream_trace", "dream.trace.jsonl"),
        ("analysis", "analysis.json"),
        ("application", "application.json"),
        ("tools_schema", "tools.schema.json"),
        ("localization_trace", "localization.trace.jsonl"),
    ):
        try:
            _store_artifact(dream_run_id, kind, run_dir / name)
        except Exception:
            if not best_effort:
                raise


def _finish_run(
    run: dict,
    status: str,
    report: dict,
    manifest: dict,
    metrics: dict,
    error: str | None,
    *,
    options: dict,
    next_retry_at: datetime | None,
) -> dict | None:
    with session_scope() as session:
        stored = dream_runs.finish_run(
            session,
            run["dream_run_id"],
            run["lease_owner"],
            status=status,
            report=report,
            manifest=manifest,
            metrics=metrics,
            error=error,
            options=options,
            next_retry_at=next_retry_at,
        )
        if stored is not None:
            dream_artifacts.prune_artifacts(session)
        return stored


def _failure_options(options: dict, ok: bool) -> tuple[dict, datetime | None]:
    if ok:
        return options, None
    attempt = int(options.get("attempt", 1))
    if attempt >= int(options.get("max_attempts", 2)):
        return {**options, "backoff_seconds": 0, "next_retry_at": None}, None
    delay = min(3600, 60 * (2 ** max(0, attempt - 1)))
    retry_at = utc_datetime() + timedelta(seconds=delay)
    return {**options, "backoff_seconds": delay, "next_retry_at": retry_at.isoformat()}, retry_at


def _run_once(
    mode: str,
    task_key: str,
    trigger: str,
    options: dict,
    *,
    lease_seconds: int = 3600,
) -> tuple[bool, dict]:
    dream_run_id = str(uuid4())
    service = _runtime_type()()
    parser_snapshot = service.parser_snapshot
    snapshot = service.snapshot
    run_dir = Path("tmp") / "normalization_dream_runs" / dream_run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    trace_path = run_dir / "dream.trace.jsonl"
    schema_payload = _tool_schemas(service)
    provenance = _source_provenance()
    now = utc_datetime()
    manifest = {
        "dream_run_id": dream_run_id,
        "task_key": task_key,
        "trigger": trigger,
        "mode": mode,
        "status": "pending",
        "base_release": snapshot.version,
        "parser_release": parser_snapshot.version,
        "profile_ids": sorted(item.parser_id for item in snapshot.normalization_profiles),
        "options": options,
        "code_commit": provenance["code_commit"] if "code_commit" in provenance else _commit_sha(),
        "tool_schema_sha256": canonical_hash(schema_payload["tools"]),
        "tool_schemas_available": schema_payload["available"],
        "tool_schemas_unavailable_reason": schema_payload["reason"],
        **provenance,
        "created_at": now.isoformat(),
        "trace_path": str(trace_path),
    }
    with session_scope() as session:
        run = dream_runs.create_run(
            session, dream_run_id, task_key=task_key, trigger=trigger, mode=mode,
            base_release=snapshot.version, parser_release=parser_snapshot.version,
            options=options, manifest=manifest, trace_path=str(trace_path),
            lease_expires_at=now + timedelta(seconds=lease_seconds),
        )
    owner = run["lease_owner"]
    recorder: TrajectoryRecorder | None = None
    heartbeat: LeaseHeartbeat | None = None
    running = False

    def renew() -> bool:
        with session_scope() as session:
            return dream_runs.renew_lease(session, dream_run_id, owner, lease_seconds=lease_seconds)

    try:
        started = dream_runs.start_run
        with session_scope() as session:
            started_run = started(session, dream_run_id, owner, lease_seconds=lease_seconds)
        if started_run is None:
            raise RuntimeError("normalization_dream_lease_expired")
        running = True
        manifest.update(status="running", started_at=utc_datetime().isoformat(), lease_owner=owner)
        _write_json(run_dir / "manifest.json", manifest)
        _write_json(run_dir / "tools.schema.json", schema_payload["tools"])
        recorder = TrajectoryRecorder(trace_path, {
            "agent": "normalization", "dream_run_id": dream_run_id, "task_key": task_key,
            "trigger": trigger, "mode": mode, "lease_owner": owner,
        })
        heartbeat = LeaseHeartbeat(renew, lease_seconds=lease_seconds, error_code="normalization_dream_lease_expired")
        heartbeat.start()
        recorder.record("analysis_start" if mode == "review" else "application_start")
        report = run_dream(
            parser_snapshot, snapshot, apply=mode == "apply",
            force_discovery=bool(options.get("force_discovery")), dream_run_id=dream_run_id,
            trace_dir=run_dir, trajectory=recorder, lease_fence=heartbeat.fence,
            formula_executor=service.formula_executor,
        )
        heartbeat.fence()
        if mode == "review":
            ok = bool(report.get("read_only")) and not report.get("can_apply")
            metrics = {"candidates": report["summary"]["candidates"]}
            _write_json(run_dir / "analysis.json", report)
            error = None if ok else "normalization_dream_review_invalid"
        else:
            ok = bool(report.get("application", {}).get("ok"))
            discovery = report.get("application", {}).get("discovery", {})
            localization = report.get("application", {}).get("localization", {})
            metrics = {
                "candidates": report["summary"]["candidates"],
                "model_calls": int(discovery.get("model_calls", 0)) + int(localization.get("model_calls", 0)),
                "published_version": report.get("application", {}).get("publication", {}).get("version"),
            }
            _write_json(run_dir / "application.json", report)
            error = None if ok else "normalization_dream_application_failed"
        recorder.record("dream_end", ok=ok)
        recorder.record("trace_summary", **recorder.summary())
        recorder.close()
        recorder = None
        heartbeat.stop()
        heartbeat = None
        terminal = TERMINAL_SUCCESS if ok else (
            TERMINAL_DEAD_LETTER if int(options.get("attempt", 1)) >= int(options.get("max_attempts", 2)) else TERMINAL_FAILURE
        )
        final_options, retry_at = _failure_options(options, ok)
        manifest.update(status=terminal, finished_at=utc_datetime().isoformat(), metrics=metrics, options=final_options)
        _write_json(run_dir / "manifest.json", manifest)
        _store_run_artifacts(run_dir, dream_run_id)
        stored = _finish_run(run, terminal, report, manifest, metrics, error, options=final_options, next_retry_at=retry_at)
        if stored is None:
            recover_interrupted_runs()
            with session_scope() as session:
                stored = dream_runs.get_run(session, dream_run_id)
            return False, stored or run
        return ok, stored
    except Exception as caught:
        error = f"{type(caught).__name__}: {caught}"
        if heartbeat is not None:
            heartbeat.stop()
        if recorder is not None:
            try:
                recorder.record("trace_error", error=error)
                recorder.record("trace_summary", **recorder.summary())
                recorder.close()
            except Exception:
                pass
        report = {"ok": False, "error": error}
        try:
            _write_json(run_dir / ("analysis.json" if mode == "review" else "application.json"), report)
            terminal = (
                TERMINAL_DEAD_LETTER if int(options.get("attempt", 1)) >= int(options.get("max_attempts", 2)) else TERMINAL_FAILURE
            )
            final_options, retry_at = _failure_options(options, False)
            manifest.update(status=terminal, finished_at=utc_datetime().isoformat(), error=error, options=final_options)
            _write_json(run_dir / "manifest.json", manifest)
            if not running:
                with session_scope() as session:
                    started_run = dream_runs.start_run(session, dream_run_id, owner, lease_seconds=lease_seconds)
                running = started_run is not None
            stored = None
            if running:
                stored = _finish_run(
                    run, terminal, report, manifest, {}, error, options=final_options, next_retry_at=retry_at,
                )
            _store_run_artifacts(run_dir, dream_run_id, best_effort=True)
            if stored is None:
                recover_interrupted_runs()
                with session_scope() as session:
                    stored = dream_runs.get_run(session, dream_run_id)
            return False, stored or run
        except Exception:
            # Last-resort recovery still gives the durable row an honest terminal
            # state; artifact persistence is explicitly best effort here.
            recover_interrupted_runs()
            with session_scope() as session:
                stored = dream_runs.get_run(session, dream_run_id)
            return False, stored or run


def _execute_with_retries(
    mode: str,
    task_key: str,
    trigger: str,
    *,
    max_attempts: int = 2,
    force_discovery: bool = False,
    pinned: bool = False,
    lease_seconds: int = 3600,
    force: bool = False,
) -> dict:
    """Execute exactly one durable attempt; later passes honor next_retry_at."""
    with session_scope() as session:
        previous = dream_runs.latest_task_run(session, task_key, mode)
    previous_status = (previous or {}).get("status")
    if previous is not None and (force and previous_status in {TERMINAL_SUCCESS, TERMINAL_DEAD_LETTER}):
        attempt = 1
        retry_of = previous["dream_run_id"]
    elif previous is not None and previous_status in {TERMINAL_FAILURE, TERMINAL_DEAD_LETTER, TERMINAL_INTERRUPTED}:
        attempt = int(previous["options"].get("attempt", 1)) + 1
        retry_of = previous["dream_run_id"]
    else:
        attempt = 1
        retry_of = previous["dream_run_id"] if previous is not None and force else None
    options = {
        "attempt": attempt,
        "max_attempts": max_attempts,
        "retry_of": retry_of,
        "force_discovery": force_discovery,
        "pinned": pinned,
    }
    _, run = _run_once(mode, task_key, trigger, options, lease_seconds=lease_seconds)
    return run


def _maybe_run_unlocked(
    *,
    trigger: str,
    apply: bool = False,
    threshold: int = 1,
    max_age_seconds: int = 86400,
    max_attempts: int = 2,
    force: bool = False,
    force_discovery: bool = False,
    pinned: bool = False,
    lease_seconds: int = 3600,
) -> dict:
    recover_interrupted_runs(legacy_grace_seconds=lease_seconds)
    now = utc_datetime()
    state = _current_state(RuntimeNormalization())
    results = []
    evaluations = []
    for mode in ("review", "apply") if apply else ("review",):
        baseline = _read_baseline(mode)
        evaluation = _due(mode, baseline, state, threshold=threshold, max_age_seconds=max_age_seconds, now=now)
        evaluations.append(evaluation)
        retry_allowed = _retry_allowed(evaluation["task_key"], mode, now)
        if not (force or evaluation["due"]) or (not retry_allowed and not force):
            continue
        result = _execute_with_retries(
            mode, evaluation["task_key"], trigger, max_attempts=max_attempts,
            force_discovery=force_discovery, pinned=pinned, lease_seconds=lease_seconds, force=force,
        )
        results.append(result)
        if result["status"] == TERMINAL_SUCCESS:
            # Persist the state this run actually processed. Concurrently arriving
            # inputs remain different from this baseline and therefore stay due.
            _save_baseline(mode, state, utc_datetime())
    return {
        "ok": all(item["status"] == TERMINAL_SUCCESS for item in results) if results else True,
        "due": bool(results),
        "runs": results,
        "evaluations": evaluations,
        "new_review_profiles": evaluations[0]["changes"]["new_profiles"],
    }


def maybe_run(**kwargs) -> dict:
    with DbSession(db_engine()) as lock_session:
        if not try_advisory_lock(lock_session, REGISTRY_LOCK):
            return {"ok": True, "due": False, "leader": False, "runs": []}
        lock_session.commit()  # PostgreSQL session-level lock survives transaction end.
        try:
            return _maybe_run_unlocked(**kwargs)
        finally:
            try:
                advisory_unlock(lock_session, REGISTRY_LOCK)
                lock_session.commit()
            except Exception:
                lock_session.invalidate()
                raise


def _finalize_interrupted(run: dict) -> None:
    run_id = run["dream_run_id"]
    if run_id is None:
        return
    run_dir = Path("tmp") / "normalization_dream_runs" / run_id
    options = run.get("recovery_options", run.get("options", {}))
    manifest = {
        **run.get("manifest", {}),
        "status": TERMINAL_INTERRUPTED,
        "error": "normalization_dream_lease_expired",
        "finished_at": utc_datetime().isoformat(),
        "options": options,
    }
    report = {**run.get("report", {}), "ok": False, "error": "normalization_dream_lease_expired"}
    try:
        _write_json(run_dir / "manifest.json", manifest)
        _write_json(run_dir / ("application.json" if run["mode"] == "apply" else "analysis.json"), report)
        _store_run_artifacts(run_dir, run_id, best_effort=True)
        with session_scope() as session:
            current = dream_runs.get_run(session, run_id)
            if current is not None and current["status"] == TERMINAL_INTERRUPTED:
                # Metadata update is limited to the already-interrupted row; no
                # stale worker can turn it back into a success.
                record = session.query(NormalizationDreamRunRecord).filter_by(dream_run_id=run_id).one()
                record.manifest = manifest
                record.report = report
                record.options = options
                dream_artifacts.prune_artifacts(session)
    except Exception:
        return


def recover_interrupted_runs(stale_after_seconds: int = 0, *, legacy_grace_seconds: int | None = None) -> dict:
    grace = stale_after_seconds if legacy_grace_seconds is None else legacy_grace_seconds
    with session_scope() as session:
        recovered = dream_runs.recover_expired(session, legacy_grace_seconds=grace)
    for run in recovered:
        _finalize_interrupted(run)
    return {"ok": True, "interrupted": [run["dream_run_id"] for run in recovered]}
