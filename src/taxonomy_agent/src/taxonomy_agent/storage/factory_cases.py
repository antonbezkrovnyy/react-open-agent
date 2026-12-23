"""Factory-specific case persistence over the shared Taxonomy case table."""

from taxonomy_agent.domain.models.factory_research import FactoryCaseForm
from taxonomy_agent.storage.db import insert_for, utcnow
from taxonomy_agent.storage.models import TaxonomyCaseRecord
from sqlalchemy.orm import Session


def _to_dict(record: TaxonomyCaseRecord) -> dict:
    return {
        "case_id": record.case_id,
        "parser_id": record.parser_id,
        "raw": record.raw,
        "base_release": record.base_release,
        "parser_release": record.parser_release,
        "normalization_release": record.normalization_release,
        "status": record.status,
        "research_id": record.research_id,
        "form": FactoryCaseForm.model_validate(record.payload.get("form", {})).model_dump(mode="json"),
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def create_case(
    session: Session,
    *,
    case_id: str,
    parser_id: str,
    raw: str,
    base_release: int,
    parser_release: int,
    normalization_release: int,
) -> dict:
    """Insert one open Factory case without an MP ObservationCase payload."""
    now = utcnow()
    session.execute(insert_for(session, TaxonomyCaseRecord).values(
        case_id=case_id,
        parser_id=parser_id,
        raw=raw,
        base_release=base_release,
        parser_release=parser_release,
        normalization_release=normalization_release,
        status="open",
        research_id=None,
        payload={"form": FactoryCaseForm().model_dump(mode="json")},
        created_at=now,
        updated_at=now,
    ).on_conflict_do_nothing(index_elements=[TaxonomyCaseRecord.case_id]))
    record = session.get(TaxonomyCaseRecord, case_id)
    if record is None:
        raise RuntimeError("taxonomy_case_not_found")
    return _to_dict(record)


def get_case(session: Session, case_id: str, *, for_update: bool = False) -> dict | None:
    """Read one exact Factory case, optionally locking its submit row."""
    record = session.get(TaxonomyCaseRecord, case_id, with_for_update=for_update)
    return _to_dict(record) if record is not None else None


def update_form(
    session: Session,
    case_id: str,
    form: FactoryCaseForm | None,
    *,
    status: str | None = None,
    research_id: int | None = None,
) -> dict | None:
    """Update only form/status/research identity; verdict derivation stays in services."""
    record = session.get(TaxonomyCaseRecord, case_id, with_for_update=True)
    if record is None:
        return None
    if form is not None:
        record.payload = {"form": form.model_dump(mode="json")}
    if status is not None:
        record.status = status
    if research_id is not None:
        record.research_id = research_id
    record.updated_at = utcnow()
    session.flush()
    return _to_dict(record)
