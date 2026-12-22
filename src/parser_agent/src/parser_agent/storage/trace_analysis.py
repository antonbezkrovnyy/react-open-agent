"""Durable read-only analysis runs and their typed findings."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from parser_agent.domain.models import TypedFinding

from .db import utc_datetime
from .models import AnalysisFindingRecord, AnalysisRunRecord


def _run_dict(record: AnalysisRunRecord) -> dict:
    return {
        "analysis_id": record.analysis_id,
        "runtime_run_id": record.runtime_run_id,
        "trigger": record.trigger,
        "status": record.status,
        "base_release": record.base_release,
        "parser_ids": record.parser_ids,
        "new_parser_ids": record.new_parser_ids,
        "trace_ids": record.trace_ids,
        "feedback_ids": record.feedback_ids,
        "report": record.report,
        "metrics": record.metrics,
        "error": record.error,
        "created_at": record.created_at.isoformat(),
        "finished_at": record.finished_at.isoformat() if record.finished_at else None,
    }


def create_run(
    session: Session,
    analysis_id: str,
    *,
    trigger: str,
    base_release: int,
    parser_ids: list[str],
    new_parser_ids: list[str],
    trace_ids: list[str],
    feedback_ids: list[int],
    runtime_run_id: str | None = None,
) -> dict:
    record = AnalysisRunRecord(
        analysis_id=analysis_id,
        runtime_run_id=runtime_run_id,
        trigger=trigger,
        status="running",
        base_release=base_release,
        parser_ids=parser_ids,
        new_parser_ids=new_parser_ids,
        trace_ids=trace_ids,
        feedback_ids=feedback_ids,
        report={},
        metrics={},
        created_at=utc_datetime(),
    )
    session.add(record)
    session.flush()
    return _run_dict(record)


def finish_run(
    session: Session,
    analysis_id: str,
    *,
    status: str,
    report: dict,
    metrics: dict,
    error: str | None = None,
) -> dict | None:
    record = session.get(AnalysisRunRecord, analysis_id, with_for_update=True)
    if record is None:
        return None
    record.status = status
    record.report = report
    record.metrics = metrics
    record.error = error
    record.finished_at = utc_datetime()
    session.flush()
    return _run_dict(record)


def put_findings(session: Session, analysis_id: str, findings: list[TypedFinding]) -> int:
    now = utc_datetime()
    for finding in findings:
        session.add(AnalysisFindingRecord(
            analysis_id=analysis_id,
            finding_id=finding.finding_id,
            category=finding.category,
            evidence=finding.evidence.model_dump(mode="json"),
            problem=finding.problem,
            minimal_change=finding.minimal_change,
            required_tests=finding.required_tests,
            affected_packages=finding.affected_packages,
            confidence=finding.confidence,
            created_at=now,
        ))
    session.flush()
    return len(findings)


def get_run(session: Session, analysis_id: str) -> dict | None:
    record = session.get(AnalysisRunRecord, analysis_id)
    return None if record is None else _run_dict(record)


def list_runs(
    session: Session,
    *,
    status: str | None = None,
    runtime_run_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    statement = select(AnalysisRunRecord)
    if status is not None:
        statement = statement.where(AnalysisRunRecord.status == status)
    if runtime_run_id is not None:
        statement = statement.where(AnalysisRunRecord.runtime_run_id == runtime_run_id)
    records = session.scalars(statement.order_by(AnalysisRunRecord.created_at.desc()).limit(limit)).all()
    return [_run_dict(record) for record in records]


def list_findings(session: Session, *, analysis_id: str = "", limit: int = 100) -> list[dict]:
    statement = select(AnalysisFindingRecord)
    if analysis_id:
        statement = statement.where(AnalysisFindingRecord.analysis_id == analysis_id)
    records = session.scalars(statement.order_by(AnalysisFindingRecord.id.desc()).limit(limit)).all()
    return [{
        "analysis_id": record.analysis_id,
        "finding_id": record.finding_id,
        "category": record.category,
        "evidence": record.evidence,
        "problem": record.problem,
        "minimal_change": record.minimal_change,
        "required_tests": record.required_tests,
        "affected_packages": record.affected_packages,
        "confidence": record.confidence,
        "created_at": record.created_at.isoformat(),
    } for record in records]
