from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
import os

from dotenv import load_dotenv
from sqlalchemy import Integer, String, or_, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.types import JSON

from registry_runtime import ensure_near_miss_evidence, merge_parser_evidence, validate_snapshot
from registry_schemas import ParserResponse, RegistrySnapshot, ResearchReport, canonical_hash


JSON_VALUE = JSON().with_variant(JSONB, "postgresql")


class Base(DeclarativeBase):
    pass


class MetadataRecord(Base):
    __tablename__ = "parser_metadata"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(String)


class ReleaseRecord(Base):
    __tablename__ = "parser_releases"
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String, unique=True)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    created_at: Mapped[str] = mapped_column(String)


class DraftRecord(Base):
    __tablename__ = "parser_drafts"
    draft_id: Mapped[str] = mapped_column(String, primary_key=True)
    base_release: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    status: Mapped[str] = mapped_column(String)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class FeedbackRecord(Base):
    __tablename__ = "parser_feedback"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedup_key: Mapped[str] = mapped_column(String)
    category: Mapped[str] = mapped_column(String)
    summary: Mapped[str] = mapped_column(String)
    evidence: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    blocking: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String, default="open")
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    resolution: Mapped[str | None] = mapped_column(String, nullable=True)
    agent: Mapped[str] = mapped_column(String, default="parser")
    target_agent: Mapped[str] = mapped_column(String, default="")
    proposed_contract: Mapped[str] = mapped_column(String, default="")
    details: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class SemanticEmbeddingRecord(Base):
    __tablename__ = "parser_semantic_embeddings"
    entity_kind: Mapped[str] = mapped_column(String, primary_key=True)
    entity_id: Mapped[str] = mapped_column(String, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String)
    model_name: Mapped[str] = mapped_column(String)
    vector: Mapped[list] = mapped_column(JSON_VALUE)


class ResearchRecord(Base):
    __tablename__ = "parser_research"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    response: Mapped[dict] = mapped_column(JSON_VALUE)
    report: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    created_at: Mapped[str] = mapped_column(String)


def database_url() -> str:
    load_dotenv()
    value = os.getenv("PARSER_DATABASE_URL")
    if not value:
        raise RuntimeError("PARSER_DATABASE_URL is required")
    if not value.startswith("postgresql+psycopg://"):
        raise ValueError("PARSER_DATABASE_URL must use postgresql+psycopg")
    return value


@lru_cache(maxsize=4)
def engine_for(url: str) -> Engine:
    from sqlalchemy import create_engine
    return create_engine(url, pool_pre_ping=True)


def engine() -> Engine:
    return engine_for(database_url())


def ensure_schema() -> None:
    target = engine()
    Base.metadata.create_all(target)
    with target.begin() as connection:
        connection.execute(text("ALTER TABLE parser_feedback ADD COLUMN IF NOT EXISTS agent VARCHAR DEFAULT 'parser'"))
        connection.execute(text("ALTER TABLE parser_feedback ADD COLUMN IF NOT EXISTS target_agent VARCHAR DEFAULT ''"))
        connection.execute(text("ALTER TABLE parser_feedback ADD COLUMN IF NOT EXISTS proposed_contract VARCHAR DEFAULT ''"))
        connection.execute(text("ALTER TABLE parser_feedback ADD COLUMN IF NOT EXISTS details JSONB DEFAULT '{}'::jsonb"))
    with Session(target) as session:
        if session.get(MetadataRecord, "active_release") is None:
            session.add(MetadataRecord(key="active_release", value="0"))
        session.merge(MetadataRecord(key="registry_format", value="bricks-v1"))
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


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_draft(snapshot: RegistrySnapshot, base_release: int | None = None) -> dict:
    if snapshot.version != 0:
        raise ValueError("draft version must be zero")
    with session_scope() as session:
        if base_release is None:
            metadata = session.get(MetadataRecord, "active_release")
            base_release = int(metadata.value)
        identifier = canonical_hash({
            "base_release": base_release,
            "snapshot": snapshot.model_dump(mode="json"),
        })
        record = session.get(DraftRecord, identifier)
        if record is None:
            now = utcnow()
            record = DraftRecord(
                draft_id=identifier,
                base_release=base_release,
                payload=snapshot.model_dump(mode="json"),
                status="draft",
                report={},
                created_at=now,
                updated_at=now,
            )
            session.add(record)
            session.flush()
        return {"ok": True, "draft_id": identifier, "status": record.status, "base_release": record.base_release}


def get_draft(draft_id: str) -> dict | None:
    with Session(engine()) as session:
        record = session.get(DraftRecord, draft_id)
        if record is None:
            return None
        return {
            "draft_id": record.draft_id,
            "base_release": record.base_release,
            "status": record.status,
            "report": record.report,
            "snapshot": RegistrySnapshot.model_validate(record.payload),
        }


def load_active() -> RegistrySnapshot:
    ensure_schema()
    with Session(engine()) as session:
        active = session.get(MetadataRecord, "active_release")
        version = int(active.value) if active else 0
        if version == 0:
            return RegistrySnapshot()
        record = session.get(ReleaseRecord, version)
        if record is None:
            raise RuntimeError(f"active_release_missing:{version}")
        return RegistrySnapshot.model_validate(record.payload)


def load_release(version: int) -> RegistrySnapshot | None:
    with Session(engine()) as session:
        record = session.get(ReleaseRecord, version)
        return RegistrySnapshot.model_validate(record.payload) if record else None


def with_evidence_history(snapshot: RegistrySnapshot) -> RegistrySnapshot:
    with Session(engine()) as session:
        releases = session.scalars(select(ReleaseRecord).order_by(ReleaseRecord.version)).all()
    parsers = []
    for parser in snapshot.parsers:
        merged = parser
        for release in releases:
            previous = RegistrySnapshot.model_validate(release.payload)
            old = next((item for item in previous.parsers if item.parser_id == parser.parser_id), None)
            if old is not None:
                merged = merge_parser_evidence(old, merged)
        parsers.append(merged)
    return snapshot.model_copy(update={"parsers": parsers})


def publish_draft(draft_id: str) -> dict:
    candidate = get_draft(draft_id)
    if candidate is None:
        return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
    if candidate["status"] == "published":
        return {"ok": True, "draft_id": draft_id, **candidate["report"]}
    active_version = load_active().version
    if candidate["base_release"] != active_version:
        report = {
            "error": "stale_draft",
            "base_release": candidate["base_release"],
            "active_release": active_version,
        }
        with session_scope() as session:
            record = session.get(DraftRecord, draft_id)
            record.status = "stale"
            record.report = report
            record.updated_at = utcnow()
        return {"ok": False, "draft_id": draft_id, **report}
    snapshot = ensure_near_miss_evidence(with_evidence_history(candidate["snapshot"]))
    validation = validate_snapshot(snapshot)
    if not validation["ok"]:
        with session_scope() as session:
            record = session.get(DraftRecord, draft_id)
            record.status = "rejected"
            record.report = validation
            record.updated_at = utcnow()
        return {"ok": False, "error": "registry_validation_failed", **validation}
    with session_scope() as session:
        draft = session.get(DraftRecord, draft_id, with_for_update=True)
        metadata = session.get(MetadataRecord, "active_release", with_for_update=True)
        active_version = int(metadata.value)
        if draft.base_release != active_version:
            report = {
                "error": "stale_draft",
                "base_release": draft.base_release,
                "active_release": active_version,
            }
            draft.status = "stale"
            draft.report = report
            draft.updated_at = utcnow()
            return {"ok": False, "draft_id": draft_id, **report}
        content_hash = snapshot.content_hash()
        existing = session.scalar(select(ReleaseRecord).where(ReleaseRecord.content_hash == content_hash))
        if existing is not None:
            report = {"version": existing.version, "status": "unchanged", **validation}
            from registry_semantic import index_snapshot
            report["semantic_index"] = index_snapshot(session, snapshot)
            if not report["semantic_index"].get("ok", False):
                session.rollback()
                return {"ok": False, "error": "semantic_index_failed", "draft_id": draft_id, "semantic_index": report["semantic_index"]}
            draft.status = "published"
            draft.report = report
            draft.updated_at = utcnow()
            return {"ok": True, "draft_id": draft_id, **report}
        version = int(metadata.value) + 1
        snapshot = snapshot.model_copy(update={"version": version})
        session.add(ReleaseRecord(
            version=version,
            content_hash=content_hash,
            payload=snapshot.model_dump(mode="json"),
            created_at=utcnow(),
        ))
        metadata.value = str(version)
        report = {"version": version, "status": "published", **validation}
        from registry_semantic import index_snapshot
        report["semantic_index"] = index_snapshot(session, snapshot)
        if not report["semantic_index"].get("ok", False):
            session.rollback()
            return {"ok": False, "error": "semantic_index_failed", "draft_id": draft_id, "semantic_index": report["semantic_index"]}
        draft.status = "published"
        draft.report = report
        draft.updated_at = utcnow()
        return {"ok": True, "draft_id": draft_id, **report}


def counts() -> dict:
    snapshot = load_active()
    return {
        "release": snapshot.version,
        "literals": len(snapshot.literals),
        "atoms": len(snapshot.atoms),
        "composites": len(snapshot.composites),
        "parsers": len(snapshot.parsers),
        "families": len({item.family for item in snapshot.parsers}),
        "semantic_embeddings": semantic_count(),
        **feedback_counts(),
    }


def report_feedback(
    category: str,
    summary: str,
    evidence: list[str] | None = None,
    blocking: bool = False,
    agent: str = "parser",
    target_agent: str = "",
    proposed_contract: str = "",
    details: dict | None = None,
) -> dict:
    category = category.strip()
    summary = summary.strip()
    if agent not in {"parser", "normalization"}:
        raise ValueError("feedback_agent_must_be_parser_or_normalization")
    if target_agent not in {"", "parser", "normalization"}:
        raise ValueError("feedback_target_agent_must_be_parser_or_normalization")
    if not category or not summary:
        raise ValueError("feedback_category_and_summary_required")
    signature = {"agent": agent, "target_agent": target_agent, "category": category, "summary": summary}
    key = canonical_hash(signature)
    with session_scope() as session:
        record = session.scalar(select(FeedbackRecord).where(
            FeedbackRecord.dedup_key == key,
            FeedbackRecord.status == "open",
        ))
        now = utcnow()
        if record is None:
            record = FeedbackRecord(
                dedup_key=key,
                category=category,
                summary=summary,
                evidence=evidence or [],
                blocking=blocking,
                agent=agent,
                target_agent=target_agent,
                proposed_contract=proposed_contract.strip(),
                details=details or {},
                created_at=now,
                updated_at=now,
            )
            session.add(record)
        else:
            record.evidence = list(dict.fromkeys([*record.evidence, *(evidence or [])]))
            record.blocking = record.blocking or blocking
            record.proposed_contract = proposed_contract.strip() or record.proposed_contract
            record.details = {**record.details, **(details or {})}
            record.occurrences += 1
            record.updated_at = now
        session.flush()
        return {"ok": True, "id": record.id, "blocking": record.blocking, "agent": record.agent, "target_agent": record.target_agent}


def list_feedback(
    status: str | None = "open",
    agent: str | None = None,
    target_agent: str = "",
    category: str = "",
    query: str = "",
    inbox: bool = False,
) -> list[dict]:
    with Session(engine()) as session:
        statement = select(FeedbackRecord).order_by(FeedbackRecord.id.desc())
        if status is not None:
            statement = statement.where(FeedbackRecord.status == status)
        if agent is not None and inbox:
            statement = statement.where(or_(FeedbackRecord.agent == agent, FeedbackRecord.target_agent == agent))
        elif agent is not None:
            statement = statement.where(FeedbackRecord.agent == agent)
        if target_agent:
            statement = statement.where(FeedbackRecord.target_agent == target_agent)
        if category:
            statement = statement.where(FeedbackRecord.category == category)
        records = session.scalars(statement).all()
        normalized_query = query.strip().lower()
        if normalized_query:
            records = [item for item in records if normalized_query in " ".join([
                item.category,
                item.summary,
                item.proposed_contract,
                *item.evidence,
            ]).lower()]
        return [{
            "id": item.id,
            "agent": item.agent,
            "target_agent": item.target_agent,
            "category": item.category,
            "summary": item.summary,
            "evidence": item.evidence,
            "blocking": item.blocking,
            "status": item.status,
            "occurrences": item.occurrences,
            "resolution": item.resolution,
            "proposed_contract": item.proposed_contract,
            "details": item.details,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        } for item in records]


def resolve_feedback(feedback_id: int, resolution: str) -> dict:
    with session_scope() as session:
        record = session.get(FeedbackRecord, feedback_id)
        if record is None:
            return {"ok": False, "error": "feedback_not_found"}
        record.status = "resolved"
        record.resolution = resolution
        record.updated_at = utcnow()
        return {"ok": True, "id": feedback_id}


def feedback_counts() -> dict:
    open_items = list_feedback("open")
    return {
        "open_feedback": len(open_items),
        "blocking_feedback": sum(item["blocking"] for item in open_items),
    }


def save_research(response: ParserResponse, report: ResearchReport | None = None) -> dict:
    report = report or response.research_report
    with session_scope() as session:
        record = ResearchRecord(
            response=response.model_dump(mode="json", exclude={"research_report"}),
            report=report.model_dump(mode="json") if report is not None else None,
            created_at=utcnow(),
        )
        session.add(record)
        session.flush()
        from registry_semantic import index_snapshot
        semantic_index = index_snapshot(session, load_active())
        if not semantic_index.get("ok", False):
            session.rollback()
            return {"ok": False, "error": "semantic_index_failed", "semantic_index": semantic_index}
        return {"ok": True, "id": record.id, "semantic_index": semantic_index}


def get_research(research_id: int) -> dict | None:
    with Session(engine()) as session:
        record = session.get(ResearchRecord, research_id)
        if record is None:
            return None
        return {
            "response": ParserResponse.model_validate(record.response),
            "report": ResearchReport.model_validate(record.report) if record.report is not None else None,
        }


def research_count() -> int:
    with Session(engine()) as session:
        return len(session.scalars(select(ResearchRecord)).all())


def semantic_count() -> int:
    with Session(engine()) as session:
        return len(session.scalars(select(SemanticEmbeddingRecord)).all())
