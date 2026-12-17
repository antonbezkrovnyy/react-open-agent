"""Репозиторий evidence и research-прогонов нормализации (только БД, без движка).

Запуск парсера и сборка evidence — в services.research; здесь хранение и журнал
research-задач (start/finish — идемпотентный финал с захваченным статусом).
"""
from sqlalchemy import select

from normalization_agent.storage.db import Session, engine, ensure_schema, insert_for, session_scope, utcnow
from normalization_agent.storage.models import NormalizationEvidenceRecord, NormalizationResearchRecord


def insert_evidence(
    evidence_id: str,
    parser_id: str,
    parser_release: int,
    parser_schema_version: str,
    raw: str,
    captures: dict,
    parser_trace: list,
    context: dict,
    expected: dict,
    source: str,
) -> dict:
    with session_scope() as session:
        inserted = session.execute(insert_for(session, NormalizationEvidenceRecord).values(
            evidence_id=evidence_id,
            parser_id=parser_id,
            parser_release=parser_release,
            parser_schema_version=parser_schema_version,
            raw=raw,
            captures=captures,
            parser_trace=parser_trace,
            context=context,
            expected=expected,
            source=source,
            created_at=utcnow(),
        ).on_conflict_do_nothing(
            index_elements=[NormalizationEvidenceRecord.evidence_id],
        ).returning(NormalizationEvidenceRecord.evidence_id))
        deduplicated = inserted.scalar_one_or_none() is None
        record = session.get(NormalizationEvidenceRecord, evidence_id)
        if record is None:
            raise RuntimeError("normalization_evidence_not_found")
        return {"ok": True, "deduplicated": deduplicated, "evidence": _evidence(record)}


def _evidence(record: NormalizationEvidenceRecord) -> dict:
    return {
        "evidence_id": record.evidence_id,
        "parser_id": record.parser_id,
        "parser_release": record.parser_release,
        "parser_schema_version": record.parser_schema_version,
        "raw": record.raw,
        "captures": record.captures,
        "parser_trace": record.parser_trace,
        "context": record.context,
        "expected": record.expected,
        "source": record.source,
        "created_at": record.created_at,
    }


def get_evidence(evidence_id: str) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        record = session.get(NormalizationEvidenceRecord, evidence_id)
        return _evidence(record) if record is not None else None


def list_evidence(parser_id: str = "", limit: int = 100) -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        statement = select(NormalizationEvidenceRecord).order_by(NormalizationEvidenceRecord.created_at.desc())
        if parser_id:
            statement = statement.where(NormalizationEvidenceRecord.parser_id == parser_id)
        return [_evidence(record) for record in session.scalars(statement.limit(limit)).all()]


def start_research(evidence: dict, task: str, base_release: int) -> dict:
    if not task.strip():
        raise ValueError("normalization research task must not be blank")
    with session_scope() as session:
        now = utcnow()
        record = NormalizationResearchRecord(
            evidence_id=evidence["evidence_id"],
            parser_id=evidence["parser_id"],
            base_release=base_release,
            parser_release=evidence["parser_release"],
            task=task.strip(),
            status="running",
            response={},
            model_metrics={},
            created_at=now,
            updated_at=now,
        )
        session.add(record)
        session.flush()
        return {"ok": True, "research_id": record.id, "status": record.status}


def finish_research(research_id: int, result: dict) -> dict:
    with session_scope() as session:
        record = session.get(NormalizationResearchRecord, research_id, with_for_update=True)
        if record is None:
            return {"ok": False, "error": "normalization_research_not_found"}
        if record.status != "running":
            return {"ok": False, "error": "normalization_research_already_finished", "status": record.status}
        draft = result.get("draft") or {}
        publish = result.get("publish") or {}
        record.status = "completed" if result.get("ok") else "failed"
        record.response = result
        record.model_metrics = result.get("model_metrics", {})
        record.draft_id = draft.get("draft_id")
        record.release = publish.get("version")
        record.error = result.get("error") or ("validation_failed" if not result.get("ok") else None)
        record.updated_at = utcnow()
        return {"ok": True, "research_id": record.id, "status": record.status}


def fail_research(research_id: int, error: Exception) -> dict:
    return finish_research(research_id, {
        "ok": False,
        "error": f"{type(error).__name__}: {error}",
        "model_metrics": {},
    })


def _research(record: NormalizationResearchRecord, include_response: bool = True) -> dict:
    result = {
        "research_id": record.id,
        "evidence_id": record.evidence_id,
        "parser_id": record.parser_id,
        "base_release": record.base_release,
        "parser_release": record.parser_release,
        "task": record.task,
        "status": record.status,
        "model_metrics": record.model_metrics,
        "draft_id": record.draft_id,
        "release": record.release,
        "error": record.error,
        "response_ru": record.response_ru,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }
    if include_response:
        result["response"] = record.response
    return result


def get_research(research_id: int) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        record = session.get(NormalizationResearchRecord, research_id)
        return _research(record) if record is not None else None


def list_research(parser_id: str = "", status: str = "", limit: int = 100) -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        statement = select(NormalizationResearchRecord).order_by(NormalizationResearchRecord.id.desc())
        if parser_id:
            statement = statement.where(NormalizationResearchRecord.parser_id == parser_id)
        if status:
            statement = statement.where(NormalizationResearchRecord.status == status)
        return [_research(record, include_response=False) for record in session.scalars(statement.limit(limit)).all()]


def research_count() -> int:
    ensure_schema()
    with Session(engine()) as session:
        return len(session.scalars(select(NormalizationResearchRecord.id)).all())
