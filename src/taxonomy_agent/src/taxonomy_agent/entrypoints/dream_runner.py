"""Durable, lease-fenced autonomous maintenance of Native and MP Taxonomy registries."""

from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import subprocess
from typing import TYPE_CHECKING
from uuid import uuid4

from agent_core.dream_trigger import DreamTrigger
from agent_core.trajectory import TrajectoryRecorder
from parser_agent.domain.models.primitives import canonical_hash
from taxonomy_agent.services.dream import execute_dream
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.leases import LeaseHeartbeat
from taxonomy_agent.services.research import list_feedback
from taxonomy_agent.storage import dream_artifacts, dream_runs
from taxonomy_agent.storage.db import (
    Session,
    advisory_unlock,
    as_utc_datetime,
    engine,
    session_scope,
    try_advisory_lock,
    utc_datetime,
)
from taxonomy_agent.storage.models import TaxonomyDreamRunRecord, TaxonomyMetadataRecord
from taxonomy_agent.storage.requirements import list_requirements

if TYPE_CHECKING:
    from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

    TaxonomyRuntime = RuntimeMpTaxonomy | RuntimeNativeTaxonomy

REGISTRY_LOCK = "taxonomy_dream_registry"
TERMINAL_SUCCESS = "succeeded"
TERMINAL_FAILURE = "failed"
TERMINAL_DEAD_LETTER = "dead_letter"
TERMINAL_INTERRUPTED = "interrupted"


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def _source_provenance() -> dict:
    """Capture one repository commit and a deterministic Taxonomy source snapshot."""
    package_root = Path(__file__).resolve().parents[3]
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL, cwd=package_root,
        ).strip()
        dirty = bool(subprocess.check_output(
            ["git", "status", "--porcelain"], text=True, stderr=subprocess.DEVNULL, cwd=package_root,
        ).strip())
    except Exception:
        commit = os.getenv("GIT_COMMIT", "")
        dirty = None
    sources = {}
    for root in (package_root / "src" / "taxonomy_agent", package_root / "scripts"):
        for path in sorted(root.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                sources[str(path.relative_to(package_root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "code_commit": commit,
        "worktree_dirty": dirty,
        "source_snapshot_sha256": canonical_hash(sources),
    }


def _baseline_key(registry_mode: str, mode: str) -> str:
    return f"dream:baseline:{registry_mode}:{mode}"


def _empty_baseline() -> dict:
    return {"at": None, "material": {}, "requirements": {}, "feedback": {}, "parser_ids": []}


def _read_baseline(registry_mode: str, mode: str) -> dict:
    with session_scope() as session:
        record = session.get(TaxonomyMetadataRecord, _baseline_key(registry_mode, mode))
        value = record.value if record is not None else None
    return _empty_baseline() if value is None else {**_empty_baseline(), **json.loads(value)}


def _save_baseline(registry_mode: str, mode: str, state: dict, at: datetime) -> None:
    from taxonomy_agent.storage.db import insert_for

    value = json.dumps({
        "at": as_utc_datetime(at).isoformat(),
        "material": state["material"],
        "requirements": state["requirements"],
        "feedback": state["feedback"],
        "parser_ids": state["parser_ids"],
    }, ensure_ascii=False, sort_keys=True)
    key = _baseline_key(registry_mode, mode)
    with session_scope() as session:
        session.execute(insert_for(session, TaxonomyMetadataRecord).values(key=key, value=value).on_conflict_do_update(
            index_elements=[TaxonomyMetadataRecord.key], set_={"value": value},
        ))


def _current_state(service: TaxonomyRuntime) -> dict:
    active = service.load_active()
    mappings = [] if active is None else active.mappings
    material = {
        f"mapping:{item.parser_id}:{item.normalization_release}:{canonical_hash(item.model_dump(mode='json'))}": "present"
        for item in mappings
    }
    material["active"] = "empty" if active is None else active.content_hash
    with session_scope() as session:
        requirements = list_requirements(session, status=None, limit=100000)
    return {
        "material": material,
        "requirements": {item["requirement_id"]: int(item["revision"]) for item in requirements},
        "feedback": {
            str(item["id"]): int(item["occurrences"])
            for item in list_feedback("open") if item["blocking"]
        },
        "parser_ids": sorted({item.parser_id for item in mappings}),
    }


def _changes(baseline: dict, state: dict) -> dict:
    changed: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    for section in ("material", "requirements", "feedback"):
        previous = baseline.get(section) or {}
        current = state[section]
        keys = sorted(key for key in set(previous) | set(current) if previous.get(key) != current.get(key))
        changed[section] = keys
        counts[section] = len(keys) if section == "material" else sum(
            max(1, int(current.get(key, 0)) - int(previous.get(key, 0))) if key in current else 1 for key in keys
        )
    return {"sections": changed, "counts": counts, "inputs": sum(counts.values())}


def _due(registry_mode: str, mode: str, baseline: dict, state: dict, *, threshold: int,
         max_age_seconds: int, now: datetime) -> dict:
    changes = _changes(baseline, state)
    last_run_at = as_utc_datetime(baseline["at"]) if baseline.get("at") else None
    verdict = DreamTrigger(max_age_seconds=max_age_seconds, min_new_inputs=threshold).due(
        last_run_at=last_run_at, inputs_since_last_run=changes["inputs"], now=as_utc_datetime(now),
    )
    changed_sections = changes["sections"]
    return {
        **verdict,
        "mode": mode,
        "changes": changes,
        "new_parser_ids": sorted(set(state["parser_ids"]) - set(baseline.get("parser_ids") or [])),
        "task_key": canonical_hash({"agent": "taxonomy", "registry_mode": registry_mode, "mode": mode,
                                    "changes": changed_sections}),
        "trigger": {"max_age_seconds": max_age_seconds, "min_new_inputs": threshold},
    }


def _retry_allowed(task_key: str, mode: str, now: datetime) -> bool:
    with session_scope() as session:
        latest = dream_runs.latest_task_run(session, task_key, mode)
    if latest is None:
        return True
    if latest["status"] == TERMINAL_DEAD_LETTER:
        return False
    return not latest.get("next_retry_at") or as_utc_datetime(latest["next_retry_at"]) <= as_utc_datetime(now)


def _failure_options(options: dict, ok: bool) -> tuple[dict, datetime | None]:
    if ok:
        return options, None
    attempt = int(options.get("attempt", 1))
    if attempt >= int(options.get("max_attempts", 2)):
        return {**options, "backoff_seconds": 0, "next_retry_at": None}, None
    delay = min(3600, 60 * (2 ** max(0, attempt - 1)))
    retry_at = utc_datetime() + timedelta(seconds=delay)
    return {**options, "backoff_seconds": delay, "next_retry_at": retry_at.isoformat()}, retry_at


def _store_artifacts(run_dir: Path, dream_run_id: str) -> None:
    with session_scope() as session:
        for kind, name in (("manifest", "manifest.json"), ("dream_trace", "dream.trace.jsonl"),
                           ("analysis", "analysis.json"), ("application", "application.json")):
            path = run_dir / name
            if path.exists():
                dream_artifacts.put_artifact(session, dream_run_id, kind, path)
        dream_artifacts.prune_artifacts(session)


def _run_once(service: TaxonomyRuntime, mode: str, task_key: str, trigger: str, options: dict, *,
              lease_seconds: int = 3600) -> tuple[bool, dict]:
    from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

    dream_run_id = uuid4().hex
    active = service.load_active()
    registry_mode = "mp" if isinstance(service, RuntimeMpTaxonomy) else "factory"
    normalization_release = service.normalization_service.snapshot.version
    run_dir = Path("tmp") / "taxonomy_dream_runs" / dream_run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    trace_path = run_dir / "dream.trace.jsonl"
    manifest = {
        "dream_run_id": dream_run_id,
        "task_key": task_key,
        "trigger": trigger,
        "mode": mode,
        "registry_mode": registry_mode,
        "status": "pending",
        "base_release": 0 if active is None else active.version,
        "normalization_release": normalization_release,
        "parser_ids": sorted({item.parser_id for item in ([] if active is None else active.mappings)}),
        "options": options,
        **_source_provenance(),
        "created_at": utc_datetime().isoformat(),
        "trace_path": str(trace_path),
    }
    with session_scope() as session:
        run = dream_runs.create_run(
            session, dream_run_id, task_key=task_key, trigger=trigger, mode=mode, registry_mode=registry_mode,
            base_release=manifest["base_release"], normalization_release=normalization_release, options=options,
            manifest=manifest, trace_path=str(trace_path), lease_seconds=lease_seconds,
        )
    owner = run["lease_owner"]
    assert owner is not None
    recorder = TrajectoryRecorder(trace_path, {"agent": "taxonomy", "dream_run_id": dream_run_id,
                                               "task_key": task_key, "mode": mode, "lease_owner": owner})

    def renew() -> bool:
        with session_scope() as session:
            return dream_runs.renew_lease(session, dream_run_id, owner, lease_seconds=lease_seconds)

    heartbeat = LeaseHeartbeat(renew, lease_seconds=lease_seconds, error_code="taxonomy_dream_lease_expired")
    try:
        with session_scope() as session:
            started = dream_runs.start_run(session, dream_run_id, owner, lease_seconds=lease_seconds)
        if started is None:
            raise RuntimeError("taxonomy_dream_lease_expired")
        manifest.update(status="running", started_at=utc_datetime().isoformat())
        _write_json(run_dir / "manifest.json", manifest)
        heartbeat.start()
        recorder.record("analysis_start" if mode == "review" else "application_start")
        report = execute_dream(service, apply=mode == "apply", lease_fence=heartbeat.fence)
        heartbeat.fence()
        ok = bool(report.get("read_only") and not report.get("can_apply")) if mode == "review" else bool(
            report.get("application", {}).get("ok")
        )
        error = None if ok else ("taxonomy_dream_review_invalid" if mode == "review" else
                                 "taxonomy_dream_application_failed")
        metrics = {"candidates": report["summary"]["candidates"]}
        _write_json(run_dir / ("analysis.json" if mode == "review" else "application.json"), report)
        recorder.record("dream_end", ok=ok)
        recorder.record("trace_summary", **recorder.summary())
        recorder.close()
        heartbeat.stop()
        terminal = TERMINAL_SUCCESS if ok else (
            TERMINAL_DEAD_LETTER if int(options.get("attempt", 1)) >= int(options.get("max_attempts", 2))
            else TERMINAL_FAILURE
        )
        final_options, retry_at = _failure_options(options, ok)
        manifest.update(status=terminal, finished_at=utc_datetime().isoformat(), metrics=metrics,
                        options=final_options)
        _write_json(run_dir / "manifest.json", manifest)
        with session_scope() as session:
            stored = dream_runs.finish_run(
                session, dream_run_id, owner, status=terminal, report=report, manifest=manifest, metrics=metrics,
                error=error, options=final_options, next_retry_at=retry_at,
            )
        _store_artifacts(run_dir, dream_run_id)
        if stored is None:
            recover_interrupted_runs()
            with session_scope() as session:
                stored = dream_runs.get_run(session, dream_run_id)
        return ok, stored or run
    except Exception as caught:
        heartbeat.stop()
        error = f"{type(caught).__name__}: {caught}"
        try:
            recorder.record("trace_error", error=error)
            recorder.close()
        except Exception:
            pass
        report = {"ok": False, "error": error}
        terminal = (TERMINAL_DEAD_LETTER if int(options.get("attempt", 1)) >= int(options.get("max_attempts", 2))
                    else TERMINAL_FAILURE)
        final_options, retry_at = _failure_options(options, False)
        manifest.update(status=terminal, finished_at=utc_datetime().isoformat(), error=error, options=final_options)
        _write_json(run_dir / ("analysis.json" if mode == "review" else "application.json"), report)
        _write_json(run_dir / "manifest.json", manifest)
        with session_scope() as session:
            current = dream_runs.get_run(session, dream_run_id)
            stored = None
            if current is not None and current["status"] == "pending":
                current = dream_runs.start_run(session, dream_run_id, owner, lease_seconds=lease_seconds)
            if current is not None and current["status"] == "running" and current["lease_owner"] == owner:
                stored = dream_runs.finish_run(
                    session, dream_run_id, owner, status=terminal, report=report, manifest=manifest, metrics={},
                    error=error, options=final_options, next_retry_at=retry_at,
                )
        try:
            _store_artifacts(run_dir, dream_run_id)
        except Exception:
            pass
        if stored is None:
            recover_interrupted_runs()
            with session_scope() as session:
                stored = dream_runs.get_run(session, dream_run_id)
        return False, stored or run


def _execute_one(service: TaxonomyRuntime, mode: str, task_key: str, trigger: str, *, max_attempts: int = 2,
                 pinned: bool = False, lease_seconds: int = 3600, force: bool = False) -> dict:
    """Execute exactly one attempt; retry backoff is honored by the next scheduler pass."""
    with session_scope() as session:
        previous = dream_runs.latest_task_run(session, task_key, mode)
    previous_status = (previous or {}).get("status")
    if previous is not None and force and previous_status in {TERMINAL_SUCCESS, TERMINAL_DEAD_LETTER}:
        attempt, retry_of = 1, previous["dream_run_id"]
    elif previous is not None and previous_status in {TERMINAL_FAILURE, TERMINAL_DEAD_LETTER, TERMINAL_INTERRUPTED}:
        attempt, retry_of = int(previous["options"].get("attempt", 1)) + 1, previous["dream_run_id"]
    else:
        attempt = 1
        retry_of = previous["dream_run_id"] if previous is not None and force else None
    options = {"attempt": attempt, "max_attempts": max_attempts, "retry_of": retry_of, "pinned": pinned}
    _, run = _run_once(service, mode, task_key, trigger, options, lease_seconds=lease_seconds)
    return run


def recover_interrupted_runs() -> dict:
    """Recover expired attempts and persist their final manifest/artifact state best-effort."""
    with session_scope() as session:
        recovered = dream_runs.recover_expired(session)
    for run in recovered:
        run_id = run["dream_run_id"]
        run_dir = Path("tmp") / "taxonomy_dream_runs" / run_id
        options = run.get("recovery_options", run.get("options", {}))
        manifest = {**run.get("manifest", {}), "status": TERMINAL_INTERRUPTED,
                    "error": "taxonomy_dream_lease_expired", "finished_at": utc_datetime().isoformat(),
                    "options": options}
        report = {**run.get("report", {}), "ok": False, "error": "taxonomy_dream_lease_expired"}
        try:
            _write_json(run_dir / "manifest.json", manifest)
            _write_json(run_dir / ("application.json" if run["mode"] == "apply" else "analysis.json"), report)
            _store_artifacts(run_dir, run_id)
            with session_scope() as session:
                record = session.get(TaxonomyDreamRunRecord, run_id)
                if record is not None and record.status == TERMINAL_INTERRUPTED:
                    record.manifest = manifest
                    record.report = report
                    record.options = options
        except Exception:
            continue
    return {"ok": True, "interrupted": [run["dream_run_id"] for run in recovered]}


def _maybe_run_unlocked(service: TaxonomyRuntime, *, trigger: str, apply: bool = False, threshold: int = 1,
                        max_age_seconds: int = 86400, max_attempts: int = 2, force: bool = False,
                        pinned: bool = False, lease_seconds: int = 3600) -> dict:
    from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

    recover_interrupted_runs()
    now = utc_datetime()
    state = _current_state(service)
    registry_mode = "mp" if isinstance(service, RuntimeMpTaxonomy) else "factory"
    results = []
    evaluations = []
    for mode in ("review", "apply") if apply else ("review",):
        baseline = _read_baseline(registry_mode, mode)
        evaluation = _due(registry_mode, mode, baseline, state, threshold=threshold,
                          max_age_seconds=max_age_seconds, now=now)
        evaluations.append(evaluation)
        if not (force or evaluation["due"]) or (not force and not _retry_allowed(evaluation["task_key"], mode, now)):
            continue
        result = _execute_one(service, mode, evaluation["task_key"], trigger, max_attempts=max_attempts,
                              pinned=pinned, lease_seconds=lease_seconds, force=force)
        results.append(result)
        if result["status"] == TERMINAL_SUCCESS:
            _save_baseline(registry_mode, mode, state, utc_datetime())
    return {
        "ok": all(item["status"] == TERMINAL_SUCCESS for item in results) if results else True,
        "due": bool(results),
        "runs": results,
        "evaluations": evaluations,
        "new_parser_ids": evaluations[0]["new_parser_ids"],
    }


def maybe_run(*, service: TaxonomyRuntime | None = None, registry_mode: str = "native",
              taxonomy: str | None = None, **kwargs) -> dict:
    """Run one scheduler pass under a singleton Native/MP-scoped advisory lock."""
    from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

    if service is None and registry_mode == "mp" and taxonomy is None:
        raise ValueError("taxonomy_reference_required")
    selected = service or (
        RuntimeMpTaxonomy(taxonomy=taxonomy) if registry_mode == "mp" and taxonomy is not None
        else RuntimeNativeTaxonomy()
    )
    selected_mode = "mp" if isinstance(selected, RuntimeMpTaxonomy) else "factory"
    lock_name = f"{REGISTRY_LOCK}:{selected_mode}"
    with Session(engine()) as lock_session:
        if not try_advisory_lock(lock_session, lock_name):
            return {"ok": True, "due": False, "leader": False, "runs": []}
        lock_session.commit()
        try:
            return _maybe_run_unlocked(selected, **kwargs)
        finally:
            try:
                advisory_unlock(lock_session, lock_name)
                lock_session.commit()
            except Exception:
                lock_session.invalidate()
                raise
