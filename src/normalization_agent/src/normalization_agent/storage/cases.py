from sqlalchemy.orm import Session

from normalization_agent.domain.models.case import ObservationCase

from .db import utcnow
from .models import NormalizationCaseRecord


def _to_dict(record: NormalizationCaseRecord) -> dict:
    """Чтение проходит доменную модель: кривой payload ловится на чтении."""
    case = ObservationCase.model_validate({
        "case_id": record.case_id,
        "parser_id": record.parser_id,
        "raw": record.raw,
        "base_release": record.base_release,
        "parser_release": record.parser_release,
        "status": record.status,
        "research_id": record.research_id,
        "context": record.payload.get("context", {}),
        "form": record.payload.get("form", {}),
    })
    return {
        "case_id": case.case_id,
        "parser_id": case.parser_id,
        "raw": case.raw,
        "base_release": case.base_release,
        "parser_release": case.parser_release,
        "status": case.status,
        "research_id": case.research_id,
        "context": case.context.model_dump(mode="json"),
        "form": case.form.model_dump(mode="json"),
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def create_case(session: Session, case_id: str, parser_id: str, raw: str, context: dict,
                base_release: int, parser_release: int) -> dict:
    now = utcnow()
    record = NormalizationCaseRecord(
        case_id=case_id,
        parser_id=parser_id,
        raw=raw,
        base_release=base_release,
        parser_release=parser_release,
        status="open",
        payload={"context": context},
        created_at=now,
        updated_at=now,
    )
    session.add(record)
    session.flush()
    return _to_dict(record)


def get_case(session: Session, case_id: str, *, for_update: bool = False) -> dict | None:
    record = session.get(NormalizationCaseRecord, case_id, with_for_update=for_update)
    return _to_dict(record) if record else None


def update_form(session: Session, case_id: str, form: dict | None,
                status: str | None = None, research_id: int | None = None) -> dict | None:
    record = session.get(NormalizationCaseRecord, case_id, with_for_update=True)
    if record is None:
        return None
    payload = {"context": record.payload.get("context", {}), "form": record.payload.get("form", {})}
    if form is not None:
        payload["form"] = form
    record.payload = payload
    if status is not None:
        record.status = status
    if research_id is not None:
        record.research_id = research_id
    record.updated_at = utcnow()
    session.flush()
    return _to_dict(record)


def close_stale(session: Session, base_release: int, parser_release: int) -> int:
    """GC забытых open-case (по образцу чистилки drafts): ушедшая от релизов база не продолжается."""
    closed = 0
    records = session.query(NormalizationCaseRecord).filter(
        NormalizationCaseRecord.status == "open",
    ).with_for_update().all()
    for record in records:
        if record.base_release != base_release or record.parser_release != parser_release:
            record.status = "stale"
            record.updated_at = utcnow()
            closed += 1
    return closed


def list_submitted_cases(session: Session, limit: int = 100) -> list[dict]:
    """Return newest submitted cases for the bounded profile-aware MP reuse search."""
    records = (
        session.query(NormalizationCaseRecord)
        .filter(NormalizationCaseRecord.status == "submitted")
        .order_by(NormalizationCaseRecord.created_at.desc(), NormalizationCaseRecord.case_id.desc())
        .limit(limit)
        .all()
    )
    return [_to_dict(record) for record in records]


def list_cases(session: Session, parser_id: str = "", status: str = "", limit: int = 100) -> list[dict]:
    query = session.query(NormalizationCaseRecord)
    if parser_id:
        query = query.filter(NormalizationCaseRecord.parser_id == parser_id)
    if status:
        query = query.filter(NormalizationCaseRecord.status == status)
    return [_to_dict(record) for record in query.order_by(NormalizationCaseRecord.created_at).limit(limit)]
