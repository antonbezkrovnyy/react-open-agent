from sqlalchemy import select

from normalization.database import (
    NormalizationEvidenceRecord,
    NormalizationResearchRecord,
    Session,
    engine,
    ensure_schema,
    session_scope,
    utcnow,
)
from normalization.schemas import NormalizationContext
from parser_registry.domain import RegistrySnapshot
from parser_registry.domain.contracts import parser_output_contract
from parser_registry.domain.primitives import canonical_hash
from parser_registry.engine import execute_parser


def capture_evidence(
    parser_snapshot: RegistrySnapshot,
    parser_id: str,
    raw: str,
    context: NormalizationContext | dict | None = None,
    expected: dict | None = None,
    source: str = "parser",
) -> dict:
    context = NormalizationContext.model_validate(context or {})
    parser = next((item for item in parser_snapshot.parsers if item.parser_id == parser_id), None)
    if parser is None:
        return {"ok": False, "error": "parser_not_found", "parser_id": parser_id}
    parsed = execute_parser(parser_snapshot, parser, raw)
    if not parsed["ok"]:
        return {"ok": False, "error": "parser_context_not_proven", "detail": parsed["error"], "captures": parsed["captures"]}
    schema_version = parser_output_contract(parser, parser_snapshot.version).schema_version
    identity = {
        "parser_id": parser_id,
        "parser_release": parser_snapshot.version,
        "parser_schema_version": schema_version,
        "raw": raw,
        "captures": parsed["captures"],
        "context": context.model_dump(mode="json"),
        "expected": expected or {},
    }
    evidence_id = canonical_hash(identity)
    now = utcnow()
    with session_scope() as session:
        record = session.get(NormalizationEvidenceRecord, evidence_id)
        deduplicated = record is not None
        if record is None:
            record = NormalizationEvidenceRecord(
                evidence_id=evidence_id,
                parser_id=parser_id,
                parser_release=parser_snapshot.version,
                parser_schema_version=schema_version,
                raw=raw,
                captures=parsed["captures"],
                parser_trace=parsed["trace"],
                context=context.model_dump(mode="json"),
                expected=expected or {},
                source=source,
                created_at=now,
            )
            session.add(record)
            session.flush()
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


def find_reusable_research(task: str, parser_id: str, base_release: int, prefix: bool = False) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        records = session.scalars(select(NormalizationResearchRecord).where(
            NormalizationResearchRecord.parser_id == parser_id,
            NormalizationResearchRecord.base_release == base_release,
            NormalizationResearchRecord.status == "completed",
        ).order_by(NormalizationResearchRecord.id.desc())).all()
    for record in records:
        if record.task != task and not (prefix and record.task.startswith(task)):
            continue
        result = dict(record.response)
        if result.get("ok") and result.get("validation", {}).get("ok") and result.get("work"):
            return {"research_id": record.id, "reused": True, **result}
    return None
