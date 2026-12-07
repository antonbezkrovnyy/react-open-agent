from contextlib import contextmanager

from sqlalchemy import Integer, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from normalization.extraction import ExtractionRequirement, RequirementTransition
from normalization.runtime import validate_normalization
from normalization.schemas import NormalizationSnapshot
from parser_registry.engine import validate_snapshot
from parser_registry.domain.primitives import canonical_hash
from parser_registry.domain import RegistrySnapshot
from parser_registry.services.runtime import JSON_VALUE, engine, utcnow


REQUIREMENT_TRANSITIONS = {
    ("evidence_validated", "accepted"),
    ("accepted", "implemented"),
    ("implemented", "regression_passed"),
    ("regression_passed", "active"),
    ("active", "accepted"),
}
REQUIREMENT_IMMUTABLE_FIELDS = (
    "family_id",
    "parser_id",
    "field",
    "expected_contract",
    "evidence",
    "golden_tests",
    "impact",
    "base_parser_release",
)


class Base(DeclarativeBase):
    pass


class NormalizationMetadataRecord(Base):
    __tablename__ = "normalization_metadata"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(String)


class NormalizationReleaseRecord(Base):
    __tablename__ = "normalization_releases"
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String, unique=True)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    parser_release: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(String)


class ExtractionRequirementRecord(Base):
    __tablename__ = "extraction_requirements"
    requirement_id: Mapped[str] = mapped_column(String, primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String)
    parser_id: Mapped[str] = mapped_column(String)
    field: Mapped[str] = mapped_column(String)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    status: Mapped[str] = mapped_column(String)
    revision: Mapped[int] = mapped_column(Integer)
    base_parser_release: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class NormalizationDraftRecord(Base):
    __tablename__ = "normalization_drafts"
    draft_id: Mapped[str] = mapped_column(String, primary_key=True)
    base_release: Mapped[int] = mapped_column(Integer)
    parser_release: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    status: Mapped[str] = mapped_column(String)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


def ensure_schema() -> None:
    target = engine()
    Base.metadata.create_all(target)
    with Session(target) as session:
        if session.get(NormalizationMetadataRecord, "active_release") is None:
            session.add(NormalizationMetadataRecord(key="active_release", value="0"))
        session.merge(NormalizationMetadataRecord(key="registry_format", value="normalization-v1"))
        session.commit()


@contextmanager
def session_scope():
    ensure_schema()
    with Session(engine()) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def load_active() -> NormalizationSnapshot:
    ensure_schema()
    with Session(engine()) as session:
        active = session.get(NormalizationMetadataRecord, "active_release")
        version = int(active.value) if active else 0
        if version == 0:
            return NormalizationSnapshot()
        record = session.get(NormalizationReleaseRecord, version)
        if record is None:
            raise RuntimeError(f"normalization_active_release_missing:{version}")
        return NormalizationSnapshot.model_validate(record.payload)


def load_release(version: int) -> NormalizationSnapshot | None:
    with Session(engine()) as session:
        record = session.get(NormalizationReleaseRecord, version)
        return NormalizationSnapshot.model_validate(record.payload) if record else None


def save_draft(snapshot: NormalizationSnapshot, base_release: int | None = None, parser_release: int = 0) -> dict:
    if snapshot.version != 0:
        raise ValueError("normalization draft version must be zero")
    with session_scope() as session:
        if base_release is None:
            metadata = session.get(NormalizationMetadataRecord, "active_release")
            base_release = int(metadata.value)
        identifier = canonical_hash({
            "base_release": base_release,
            "parser_release": parser_release,
            "snapshot": snapshot.model_dump(mode="json"),
        })
        record = session.get(NormalizationDraftRecord, identifier)
        if record is None:
            now = utcnow()
            record = NormalizationDraftRecord(
                draft_id=identifier,
                base_release=base_release,
                parser_release=parser_release,
                payload=snapshot.model_dump(mode="json"),
                status="draft",
                report={},
                created_at=now,
                updated_at=now,
            )
            session.add(record)
            session.flush()
        return {
            "ok": True,
            "draft_id": identifier,
            "status": record.status,
            "base_release": record.base_release,
            "parser_release": record.parser_release,
        }


def get_draft(draft_id: str) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        record = session.get(NormalizationDraftRecord, draft_id)
        if record is None:
            return None
        return {
            "draft_id": record.draft_id,
            "base_release": record.base_release,
            "parser_release": record.parser_release,
            "status": record.status,
            "report": record.report,
            "snapshot": NormalizationSnapshot.model_validate(record.payload),
            "updated_at": record.updated_at,
        }


def publish_draft(draft_id: str, parser_snapshot: RegistrySnapshot | None = None) -> dict:
    if parser_snapshot is None:
        from parser_registry.services import runtime as registry_storage
        parser_snapshot = registry_storage.load_active()
    candidate = get_draft(draft_id)
    if candidate is None:
        return {"ok": False, "error": "normalization_draft_not_found", "draft_id": draft_id}
    if candidate["status"] == "published":
        return {"ok": True, "draft_id": draft_id, **candidate["report"]}
    active_version = load_active().version
    if candidate["base_release"] != active_version:
        return _reject(draft_id, "stale", {
            "error": "stale_normalization_draft",
            "base_release": candidate["base_release"],
            "active_release": active_version,
        })
    if candidate["parser_release"] != parser_snapshot.version:
        return _reject(draft_id, "stale", {
            "error": "stale_parser_release",
            "expected_parser_release": candidate["parser_release"],
            "actual_parser_release": parser_snapshot.version,
        })
    parser_report = validate_snapshot(parser_snapshot)
    normalization_issues = validate_normalization(parser_snapshot, candidate["snapshot"])
    if not parser_report["ok"] or normalization_issues:
        report = {
            "ok": False,
            "error": "normalization_validation_failed",
            "issues": [*parser_report["issues"], *normalization_issues],
            "evidence": parser_report["evidence"],
            "normalization_evidence": sum(len(profile.evidence) for profile in candidate["snapshot"].normalization_profiles),
        }
        return _reject(draft_id, "rejected", report)
    with session_scope() as session:
        draft = session.get(NormalizationDraftRecord, draft_id, with_for_update=True)
        metadata = session.get(NormalizationMetadataRecord, "active_release", with_for_update=True)
        active_version = int(metadata.value)
        if draft.base_release != active_version:
            return {"ok": False, "error": "stale_normalization_draft", "draft_id": draft_id}
        snapshot = candidate["snapshot"]
        content_hash = snapshot.content_hash()
        existing = session.scalar(select(NormalizationReleaseRecord).where(NormalizationReleaseRecord.content_hash == content_hash))
        if existing is not None:
            report = {
                "version": existing.version,
                "status": "unchanged",
                "ok": True,
                "issues": [],
                "evidence": parser_report["evidence"],
                "normalization_evidence": sum(len(profile.evidence) for profile in snapshot.normalization_profiles),
            }
            draft.status = "published"
            draft.report = report
            draft.updated_at = utcnow()
            return {"draft_id": draft_id, **report}
        version = active_version + 1
        snapshot = snapshot.model_copy(update={"version": version})
        session.add(NormalizationReleaseRecord(
            version=version,
            content_hash=content_hash,
            payload=snapshot.model_dump(mode="json"),
            parser_release=parser_snapshot.version,
            created_at=utcnow(),
        ))
        metadata.value = str(version)
        report = {
            "ok": True,
            "version": version,
            "status": "published",
            "issues": [],
            "evidence": parser_report["evidence"],
            "normalization_evidence": sum(len(profile.evidence) for profile in snapshot.normalization_profiles),
        }
        draft.status = "published"
        draft.report = report
        draft.updated_at = utcnow()
        return {"draft_id": draft_id, **report}


def _reject(draft_id: str, status: str, report: dict) -> dict:
    with session_scope() as session:
        record = session.get(NormalizationDraftRecord, draft_id)
        record.status = status
        record.report = report
        record.updated_at = utcnow()
    return {"ok": False, "draft_id": draft_id, **report}


def save_requirement(requirement: ExtractionRequirement, parser_release: int) -> dict:
    if requirement.status != "proposed":
        raise ValueError("new requirement must be proposed")
    with session_scope() as session:
        existing = session.scalar(select(ExtractionRequirementRecord).where(
            ExtractionRequirementRecord.dedup_key == requirement.dedup_key,
        ))
        if existing is not None:
            existing_requirement = ExtractionRequirement.model_validate(existing.payload)
            if existing_requirement.requirement_id != requirement.requirement_id:
                return {
                    "ok": False,
                    "error": "requirement_conflict",
                    "errors": ["same_field_contract_has_different_syntax_evidence_or_release"],
                    "existing_requirement_id": existing_requirement.requirement_id,
                    "existing_revision": existing_requirement.revision,
                    "existing_status": existing_requirement.status,
                }
        if existing is not None and existing.status != "rejected":
            return {
                "ok": True,
                "deduplicated": True,
                "requirement": existing_requirement.model_dump(mode="json"),
            }
        if existing is not None:
            previous = ExtractionRequirement.model_validate(existing.payload)
            event = RequirementTransition(
                from_status="rejected",
                to_status="evidence_validated",
                at=utcnow(),
                parser_release=parser_release,
                note="Reopened after new deterministic pre-gates",
            )
            reopened = requirement.model_copy(update={
                "status": "evidence_validated",
                "parser_release": parser_release,
                "base_parser_release": parser_release,
                "revision": previous.revision + 1,
                "history": [*previous.history, event],
            })
            existing.payload = reopened.model_dump(mode="json")
            existing.status = reopened.status
            existing.revision = reopened.revision
            existing.base_parser_release = reopened.base_parser_release
            existing.updated_at = utcnow()
            return {"ok": True, "requirement": reopened.model_dump(mode="json"), "deduplicated": True, "reopened": True}
        now = utcnow()
        proposed = requirement.model_copy(update={"parser_release": parser_release})
        session.add(ExtractionRequirementRecord(
            requirement_id=proposed.requirement_id,
            dedup_key=proposed.dedup_key,
            parser_id=proposed.parser_id,
            field=proposed.field,
            payload=proposed.model_dump(mode="json"),
            status="proposed",
            revision=0,
            base_parser_release=proposed.base_parser_release,
            created_at=now,
            updated_at=now,
        ))
        session.flush()
        event = RequirementTransition(
            from_status="proposed",
            to_status="evidence_validated",
            at=now,
            parser_release=parser_release,
            note="Deterministic pre-gates passed",
        )
        validated = proposed.model_copy(update={
            "status": "evidence_validated",
            "revision": 1,
            "history": [event],
        })
        record = session.get(ExtractionRequirementRecord, proposed.requirement_id)
        record.payload = validated.model_dump(mode="json")
        record.status = validated.status
        record.revision = validated.revision
        return {
            "ok": True,
            "deduplicated": False,
            "requirement": validated.model_dump(mode="json"),
        }


def get_requirement(requirement_id: str) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        record = session.get(ExtractionRequirementRecord, requirement_id)
        if record is None:
            return None
        return {
            "requirement": ExtractionRequirement.model_validate(record.payload),
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }


def update_requirement(requirement: ExtractionRequirement) -> dict:
    with session_scope() as session:
        record = session.get(ExtractionRequirementRecord, requirement.requirement_id, with_for_update=True)
        if record is None:
            return {"ok": False, "error": "requirement_not_found"}
        if requirement.revision != record.revision + 1:
            return {"ok": False, "error": "requirement_revision_conflict"}
        previous = ExtractionRequirement.model_validate(record.payload)
        transition = (previous.status, requirement.status)
        allowed = transition in REQUIREMENT_TRANSITIONS or (
            requirement.status == "rejected" and previous.status not in {"active", "rejected"}
        )
        if not allowed:
            return {"ok": False, "error": "invalid_requirement_transition", "status": previous.status, "target": requirement.status}
        previous_payload = previous.model_dump(mode="json")
        next_payload = requirement.model_dump(mode="json")
        if any(previous_payload[name] != next_payload[name] for name in REQUIREMENT_IMMUTABLE_FIELDS):
            return {"ok": False, "error": "requirement_payload_mutation_forbidden"}
        if len(requirement.history) != len(previous.history) + 1 or requirement.history[:-1] != previous.history:
            return {"ok": False, "error": "requirement_history_mismatch"}
        event = requirement.history[-1]
        if event.from_status != previous.status or event.to_status != requirement.status or event.parser_release != requirement.parser_release:
            return {"ok": False, "error": "requirement_history_mismatch"}
        if requirement.status == "rejected" and not event.note.strip():
            return {"ok": False, "error": "rejection_note_required"}
        record.payload = next_payload
        record.status = requirement.status
        record.revision = requirement.revision
        record.updated_at = utcnow()
        return {"ok": True, "requirement": requirement.model_dump(mode="json")}


def list_requirements(status: str = "", parser_id: str = "") -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        statement = select(ExtractionRequirementRecord).order_by(ExtractionRequirementRecord.updated_at.desc())
        if status:
            statement = statement.where(ExtractionRequirementRecord.status == status)
        if parser_id:
            statement = statement.where(ExtractionRequirementRecord.parser_id == parser_id)
        return [ExtractionRequirement.model_validate(record.payload).model_dump(mode="json") for record in session.scalars(statement).all()]


def counts() -> dict:
    snapshot = load_active()
    return {
        "normalization_release": snapshot.version,
        "normalization_fields": len(snapshot.normalization_fields),
        "normalization_profiles": len(snapshot.normalization_profiles),
    }
