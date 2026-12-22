"""Persistence for deterministic, read-only normalization trace analysis runs and findings."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import utcnow
from .models import NormalizationAnalysisFindingRecord, NormalizationAnalysisRunRecord


def _run(record: NormalizationAnalysisRunRecord) -> dict:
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
        "error": record.error,
        "created_at": record.created_at,
        "finished_at": record.finished_at,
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
    record = NormalizationAnalysisRunRecord(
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
        error=None,
        created_at=utcnow(),
        finished_at=None,
    )
    session.add(record)
    session.flush()
    return _run(record)


def finish_run(session: Session, analysis_id: str, *, status: str, report: dict, error: str | None = None) -> dict:
    record = session.get(NormalizationAnalysisRunRecord, analysis_id)
    if record is None:
        raise RuntimeError("normalization_analysis_run_not_found")
    record.status = status
    record.report = report
    record.error = error
    record.finished_at = utcnow()
    session.flush()
    return _run(record)


def get_run(session: Session, analysis_id: str) -> dict | None:
    record = session.get(NormalizationAnalysisRunRecord, analysis_id)
    return None if record is None else _run(record)


def list_runs(
    session: Session,
    *,
    status: str | None = None,
    runtime_run_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    statement = select(NormalizationAnalysisRunRecord)
    if status is not None:
        statement = statement.where(NormalizationAnalysisRunRecord.status == status)
    if runtime_run_id is not None:
        statement = statement.where(NormalizationAnalysisRunRecord.runtime_run_id == runtime_run_id)
    records = session.scalars(
        statement.order_by(NormalizationAnalysisRunRecord.created_at.desc()).limit(limit),
    ).all()
    return [_run(record) for record in records]


def put_findings(session: Session, analysis_id: str, findings: list) -> None:
    for finding in findings:
        session.add(NormalizationAnalysisFindingRecord(
            finding_id=finding.finding_id,
            analysis_id=analysis_id,
            category=finding.category,
            problem=finding.problem,
            minimal_change=finding.minimal_change,
            required_tests=finding.required_tests,
            affected_packages=finding.affected_packages,
            confidence=finding.confidence,
            evidence=finding.evidence.model_dump(mode="json"),
            created_at=utcnow(),
        ))
    session.flush()


def list_findings(session: Session, *, analysis_id: str = "", limit: int = 100) -> list[dict]:
    statement = select(NormalizationAnalysisFindingRecord)
    if analysis_id:
        statement = statement.where(NormalizationAnalysisFindingRecord.analysis_id == analysis_id)
    records = session.scalars(
        statement.order_by(NormalizationAnalysisFindingRecord.created_at.desc()).limit(limit),
    ).all()
    return [
        {
            "finding_id": record.finding_id,
            "analysis_id": record.analysis_id,
            "category": record.category,
            "problem": record.problem,
            "minimal_change": record.minimal_change,
            "required_tests": record.required_tests,
            "affected_packages": record.affected_packages,
            "confidence": record.confidence,
            "evidence": record.evidence,
            "created_at": record.created_at,
        }
        for record in records
    ]
