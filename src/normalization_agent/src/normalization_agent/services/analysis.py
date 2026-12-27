"""Deterministic, read-only analysis of durable normalization traces and open feedback."""

import json
from uuid import uuid4

from normalization_agent.domain.models.analysis import AnalysisEvidence, AnalysisFinding
from normalization_agent.services.runtime import runtime_class_for_mode
from normalization_agent.services import traces as trace_service
from normalization_agent.storage import analysis as analysis_repository
from normalization_agent.storage.db import (
    Session,
    advisory_unlock,
    engine,
    ensure_schema,
    session_scope,
    try_advisory_lock,
    utcnow,
)
from normalization_agent.storage.models import NormalizationMetadataRecord


BASELINE_KEY = "trace_analysis:baseline"
ANALYSIS_LOCK = "normalization_trace_analysis"
RETENTION_PER_STATUS = 5


def _read_baseline() -> dict:
    with Session(engine()) as session:
        record = session.get(NormalizationMetadataRecord, BASELINE_KEY)
        value = record.value if record is not None else None
    return json.loads(value) if value else {"parser_ids": [], "at": None}


def _save_baseline(parser_ids: list[str]) -> None:
    from normalization_agent.storage.db import insert_for

    value = json.dumps({"parser_ids": sorted(parser_ids), "at": utcnow()})
    with session_scope() as session:
        session.execute(insert_for(session, NormalizationMetadataRecord).values(
            key=BASELINE_KEY,
            value=value,
        ).on_conflict_do_update(index_elements=[NormalizationMetadataRecord.key], set_={"value": value}))


def _project_trace(trace: dict) -> dict:
    projection = {
        "trace_id": trace["trace_id"],
        "status": trace["status"],
        "runtime_run_id": trace["runtime_run_id"],
        "events": 0,
        "tool_calls": 0,
        "duplicate_tool_calls": 0,
        "errors": 0,
    }
    for line in trace["content"].splitlines():
        event = json.loads(line)
        projection["events"] += 1
        if event.get("event") == "tool_call":
            projection["tool_calls"] += 1
            if event.get("duplicate"):
                projection["duplicate_tool_calls"] += 1
        if event.get("status") == "error" or event.get("event") == "trace_error":
            projection["errors"] += 1
    return projection


def _trace_findings(trace: dict, projection: dict) -> list[AnalysisFinding]:
    evidence = AnalysisEvidence(trace_ids=[trace["trace_id"]])
    findings = []
    if trace["status"] == "failed" or projection["errors"]:
        findings.append(AnalysisFinding(
            category="trace_failure",
            problem=f"Normalization trace has status {trace['status']} and {projection['errors']} error events",
            minimal_change="Inspect the failed stages and preserve their typed error contract before changing rules",
            required_tests=["Replay this trace and add a regression for its failing stage"],
            affected_packages=["normalization_agent"],
            confidence="confirmed",
            evidence=evidence,
        ))
    if projection["duplicate_tool_calls"]:
        findings.append(AnalysisFinding(
            category="duplicate_tool_call",
            problem=f"Trace repeats {projection['duplicate_tool_calls']} identical tool calls",
            minimal_change="Inspect repeated read or mutation calls and remove only proven redundant work",
            required_tests=["Assert bounded duplicate behavior for the affected tool and observation"],
            affected_packages=["normalization_agent"],
            confidence="reproduced",
            evidence=evidence,
        ))
    return findings


def _feedback_findings(item: dict) -> AnalysisFinding:
    identifier = int(item["id"])
    return AnalysisFinding(
        category="open_feedback",
        problem=item["summary"],
        minimal_change=item.get("proposed_contract") or "Reproduce the capability gap and define its minimal contract repair",
        required_tests=[f"Reproduce feedback {identifier} and verify its resolution with normalization replay"],
        affected_packages=["normalization_agent"],
        confidence="confirmed",
        evidence=AnalysisEvidence(feedback_ids=[identifier]),
    )


def maybe_run(
    *,
    trigger: str = "manual",
    threshold: int = 5,
    force: bool = False,
    runtime_run_id: str | None = None,
) -> dict:
    """Analyze only durable evidence; advance baseline solely after a successful audit."""
    if threshold < 1:
        raise ValueError("normalization_analysis_threshold_positive")
    ensure_schema()
    with Session(engine()) as lock_session:
        if not try_advisory_lock(lock_session, ANALYSIS_LOCK):
            return {"ok": True, "due": False, "leader": False}
        lock_session.commit()
        try:
            service = runtime_class_for_mode()()
            parser_ids = sorted(item.parser_id for item in service.snapshot.normalization_profiles)
            baseline = _read_baseline()
            previous = set(baseline.get("parser_ids", []))
            new_parser_ids = [item for item in parser_ids if item not in previous]
            if not force and len(new_parser_ids) < threshold:
                return {"ok": True, "due": False, "leader": True, "new_parser_ids": new_parser_ids}
            traces = [
                *trace_service.list_traces(status="succeeded", limit=RETENTION_PER_STATUS, include_content=True),
                *trace_service.list_traces(status="failed", limit=RETENTION_PER_STATUS, include_content=True),
            ]
            feedback = service.feedback("open")["items"]
            analysis_id = uuid4().hex
            with session_scope() as session:
                analysis_repository.create_run(
                    session,
                    analysis_id,
                    trigger=trigger,
                    base_release=service.snapshot.version,
                    parser_ids=parser_ids,
                    new_parser_ids=new_parser_ids,
                    trace_ids=[item["trace_id"] for item in traces],
                    feedback_ids=[item["id"] for item in feedback],
                    runtime_run_id=runtime_run_id,
                )
            try:
                projections = [_project_trace(item) for item in traces]
                by_trace = {item["trace_id"]: item for item in traces}
                findings = [
                    finding
                    for projection in projections
                    for finding in _trace_findings(by_trace[projection["trace_id"]], projection)
                ]
                findings.extend(_feedback_findings(item) for item in feedback)
                identified = list({finding.identified().finding_id: finding.identified() for finding in findings}.values())
                report = {
                    "read_only": True,
                    "trace_scope": "latest_5_succeeded_plus_5_failed",
                    "traces": projections,
                    "open_feedback_total": len(feedback),
                    "findings": [item.model_dump(mode="json") for item in identified],
                }
                with session_scope() as session:
                    analysis_repository.put_findings(session, analysis_id, identified)
                    run = analysis_repository.finish_run(session, analysis_id, status="succeeded", report=report)
                _save_baseline(parser_ids)
                return {"ok": True, "due": True, "leader": True, "run": run}
            except Exception as error:
                with session_scope() as session:
                    run = analysis_repository.finish_run(
                        session,
                        analysis_id,
                        status="failed",
                        report={"read_only": True, "findings": []},
                        error=type(error).__name__,
                    )
                return {"ok": False, "due": True, "leader": True, "run": run}
        finally:
            advisory_unlock(lock_session, ANALYSIS_LOCK)
            lock_session.commit()


def get_analysis_run(analysis_id: str) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        return analysis_repository.get_run(session, analysis_id)


def list_analysis_runs(
    status: str | None = None,
    runtime_run_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        return analysis_repository.list_runs(session, status=status, runtime_run_id=runtime_run_id, limit=limit)


def list_analysis_findings(analysis_id: str = "", limit: int = 100) -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        return analysis_repository.list_findings(session, analysis_id=analysis_id, limit=limit)
