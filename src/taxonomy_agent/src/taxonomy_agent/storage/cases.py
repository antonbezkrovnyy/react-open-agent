"""Row-oriented persistence for taxonomy observation cases."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.case import ObservationCase
from taxonomy_agent.storage.db import insert_for, utcnow
from taxonomy_agent.storage.models import TaxonomyCaseRecord


def _to_dict(record: TaxonomyCaseRecord) -> dict:
    case = ObservationCase.model_validate({
        "case_id": record.case_id,
        "parser_id": record.parser_id,
        "raw": record.raw,
        "context": record.payload.get("context", {}),
        "base_release": record.base_release,
        "parser_release": record.parser_release,
        "normalization_release": record.normalization_release,
        "status": record.status,
        "research_id": record.research_id,
        "form": record.payload.get("form", {}),
    })
    return {
        **case.model_dump(mode="json"),
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def create_case(session: Session, case: ObservationCase) -> dict:
    """Insert a case once and return the existing row on identity collision."""
    now = utcnow()
    values = {
        "case_id": case.case_id,
        "parser_id": case.parser_id,
        "raw": case.raw,
        "base_release": case.base_release,
        "parser_release": case.parser_release,
        "normalization_release": case.normalization_release,
        "status": case.status,
        "research_id": case.research_id,
        "payload": {"context": case.context.model_dump(mode="json"), "form": case.form.model_dump(mode="json")},
        "created_at": now,
        "updated_at": now,
    }
    session.execute(insert_for(session, TaxonomyCaseRecord).values(**values).on_conflict_do_nothing(
        index_elements=[TaxonomyCaseRecord.case_id],
    ))
    record = session.get(TaxonomyCaseRecord, case.case_id)
    if record is None:
        raise RuntimeError("taxonomy_case_not_found")
    return _to_dict(record)


def get_case(session: Session, case_id: str, *, for_update: bool = False) -> dict | None:
    record = session.get(TaxonomyCaseRecord, case_id, with_for_update=for_update)
    return _to_dict(record) if record is not None else None


def update_form(
    session: Session,
    case_id: str,
    form: dict | None,
    *,
    status: str | None = None,
    research_id: int | None = None,
) -> dict | None:
    """Update a previously locked case without making status decisions here."""
    record = session.get(TaxonomyCaseRecord, case_id, with_for_update=True)
    if record is None:
        return None
    payload = dict(record.payload)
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


def close_stale(session: Session, base_release: int, parser_release: int, normalization_release: int) -> int:
    records = session.scalars(select(TaxonomyCaseRecord).where(
        TaxonomyCaseRecord.status == "open",
    ).with_for_update()).all()
    closed = 0
    for record in records:
        if (
            record.base_release != base_release
            or record.parser_release != parser_release
            or record.normalization_release != normalization_release
        ):
            record.status = "stale"
            record.updated_at = utcnow()
            closed += 1
    return closed
