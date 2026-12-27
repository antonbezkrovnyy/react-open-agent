from sqlalchemy.orm import Session

from parser_agent.domain.models import CaseForm, ObservationCase

from .db import utc_datetime
from .models import CaseRecord


def _to_dict(record: CaseRecord) -> dict:
    """Чтение проходит доменную модель: кривой payload ловится на чтении."""
    case = ObservationCase.model_validate({
        "case_id": record.case_id,
        "raw": record.raw,
        "base_release": record.base_release,
        "status": record.status,
        "research_id": record.research_id,
        "form": record.payload,
    })
    return {
        "case_id": record.case_id,
        "raw": record.raw,
        "base_release": record.base_release,
        "status": record.status,
        "research_id": record.research_id,
        "form": case.form.model_dump(mode="json"),
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def create_case(session: Session, case_id: str, raw: str, base_release: int) -> dict:
    now = utc_datetime()
    record = CaseRecord(
        case_id=case_id,
        raw=raw,
        base_release=base_release,
        status="open",
        payload=CaseForm().model_dump(mode="json"),
        created_at=now,
        updated_at=now,
    )
    session.add(record)
    session.flush()
    return _to_dict(record)


def get_case(session: Session, case_id: str, *, for_update: bool = False) -> dict | None:
    record = session.get(CaseRecord, case_id, with_for_update=for_update)
    return None if record is None else _to_dict(record)


def update_form(session: Session, case_id: str, form: CaseForm) -> dict | None:
    record = session.get(CaseRecord, case_id)
    if record is None:
        return None
    record.payload = form.model_dump(mode="json")
    record.updated_at = utc_datetime()
    session.flush()
    return _to_dict(record)


def mark_submitted(session: Session, case_id: str, form: CaseForm) -> dict | None:
    record = session.get(CaseRecord, case_id)
    if record is None:
        return None
    record.status = "submitted"
    record.payload = form.model_dump(mode="json")
    record.updated_at = utc_datetime()
    session.flush()
    return _to_dict(record)


def retire(session: Session, case_id: str) -> dict | None:
    """Withdraw a submitted MP revision so it stops being a validated candidate."""
    record = session.get(CaseRecord, case_id)
    if record is None:
        return None
    record.status = "retired"
    record.updated_at = utc_datetime()
    session.flush()
    return _to_dict(record)


def list_submitted_cases(session: Session, limit: int = 100) -> list[dict]:
    """Return newest submitted cases for the bounded owning-service MP reuse search."""
    records = (
        session.query(CaseRecord)
        .filter(CaseRecord.status == "submitted")
        .order_by(CaseRecord.created_at.desc(), CaseRecord.case_id.desc())
        .limit(limit)
        .all()
    )
    return [_to_dict(record) for record in records]


def attach_research(session: Session, case_id: str, research_id: int) -> dict | None:
    record = session.get(CaseRecord, case_id, with_for_update=True)
    if record is None:
        return None
    record.research_id = research_id
    record.updated_at = utc_datetime()
    session.flush()
    return _to_dict(record)

