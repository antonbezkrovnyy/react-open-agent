"""Immutable persistence for validated downloadable MP SIEM XP artifacts."""

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.mp_artifact import MpXpArtifact
from taxonomy_agent.storage.db import insert_for
from taxonomy_agent.storage.models import TaxonomyMpXpArtifactRecord


def _serialize(record: TaxonomyMpXpArtifactRecord) -> MpXpArtifact:
    return MpXpArtifact.model_validate({
        "artifact_id": record.artifact_id,
        "case_id": record.case_id,
        "research_id": record.research_id,
        "runtime_run_id": record.runtime_run_id,
        "parser_id": record.parser_id,
        "parser_release": record.parser_release,
        "normalization_release": record.normalization_release,
        "taxonomy_release": record.taxonomy_release,
        "taxonomy": record.taxonomy,
        "formula_sha256": record.formula_sha256,
        "graph_sha256": record.graph_sha256,
        "formula": record.formula,
        "graph": record.graph,
        "validation": record.validation,
        "created_at": record.created_at,
    })


def _matches(record: TaxonomyMpXpArtifactRecord, artifact: MpXpArtifact) -> bool:
    return all((
        record.case_id == artifact.case_id,
        record.research_id == artifact.research_id,
        record.runtime_run_id == artifact.runtime_run_id,
        record.parser_id == artifact.parser_id,
        record.parser_release == artifact.parser_release,
        record.normalization_release == artifact.normalization_release,
        record.taxonomy_release == artifact.taxonomy_release,
        record.taxonomy == artifact.taxonomy,
        record.formula_sha256 == artifact.formula_sha256,
        record.graph_sha256 == artifact.graph_sha256,
        record.formula == artifact.formula,
        record.graph == artifact.graph,
        record.validation == artifact.validation,
    ))


def put_artifact(session: Session, artifact: MpXpArtifact) -> MpXpArtifact:
    """Insert an identified immutable artifact or read back its exact identical row."""
    if not artifact.artifact_id or not artifact.created_at:
        raise ValueError("taxonomy_mp_artifact_content_required")
    session.execute(insert_for(session, TaxonomyMpXpArtifactRecord).values(
        artifact_id=artifact.artifact_id,
        case_id=artifact.case_id,
        research_id=artifact.research_id,
        runtime_run_id=artifact.runtime_run_id,
        parser_id=artifact.parser_id,
        parser_release=artifact.parser_release,
        normalization_release=artifact.normalization_release,
        taxonomy_release=artifact.taxonomy_release,
        taxonomy=artifact.taxonomy,
        formula_sha256=artifact.formula_sha256,
        graph_sha256=artifact.graph_sha256,
        formula=artifact.formula,
        graph=artifact.graph,
        validation=artifact.validation,
        created_at=artifact.created_at,
    ).on_conflict_do_nothing())
    record = session.get(TaxonomyMpXpArtifactRecord, artifact.artifact_id)
    if record is None:
        raise RuntimeError("taxonomy_mp_artifact_mismatch")
    if not _matches(record, artifact):
        raise ValueError("taxonomy_mp_artifact_mismatch")
    session.flush()
    return _serialize(record)


def get_artifact(session: Session, artifact_id: str) -> MpXpArtifact | None:
    record = session.get(TaxonomyMpXpArtifactRecord, artifact_id)
    return None if record is None else _serialize(record)


def get_artifact_for_release(session: Session, parser_id: str, taxonomy_release: int) -> MpXpArtifact | None:
    """Return the single active artifact owned by one parser and taxonomy release."""
    record = session.scalar(
        select(TaxonomyMpXpArtifactRecord)
        .where(
            TaxonomyMpXpArtifactRecord.parser_id == parser_id,
            TaxonomyMpXpArtifactRecord.taxonomy_release == taxonomy_release,
        )
        .order_by(TaxonomyMpXpArtifactRecord.created_at.desc())
        .limit(1)
    )
    return None if record is None else _serialize(record)


def list_artifacts(
    session: Session,
    *,
    runtime_run_id: str | None = None,
    parser_id: str | None = None,
    limit: int = 50,
) -> list[MpXpArtifact]:
    statement = select(TaxonomyMpXpArtifactRecord).order_by(TaxonomyMpXpArtifactRecord.created_at.desc()).limit(limit)
    if runtime_run_id is not None:
        statement = statement.where(TaxonomyMpXpArtifactRecord.runtime_run_id == runtime_run_id)
    if parser_id is not None:
        statement = statement.where(TaxonomyMpXpArtifactRecord.parser_id == parser_id)
    return [_serialize(record) for record in session.scalars(statement).all()]


def list_latest_artifacts(session: Session) -> list[MpXpArtifact]:
    """Return each parser+reference maximum-release artifact without a list cap."""
    latest_releases = (
        select(
            TaxonomyMpXpArtifactRecord.parser_id,
            TaxonomyMpXpArtifactRecord.taxonomy,
            func.max(TaxonomyMpXpArtifactRecord.taxonomy_release).label("taxonomy_release"),
        )
        .group_by(TaxonomyMpXpArtifactRecord.parser_id, TaxonomyMpXpArtifactRecord.taxonomy)
        .subquery()
    )
    statement = (
        select(TaxonomyMpXpArtifactRecord)
        .join(
            latest_releases,
            and_(
                TaxonomyMpXpArtifactRecord.parser_id == latest_releases.c.parser_id,
                TaxonomyMpXpArtifactRecord.taxonomy == latest_releases.c.taxonomy,
                TaxonomyMpXpArtifactRecord.taxonomy_release == latest_releases.c.taxonomy_release,
            ),
        )
        .order_by(
            TaxonomyMpXpArtifactRecord.parser_id,
            TaxonomyMpXpArtifactRecord.taxonomy,
            TaxonomyMpXpArtifactRecord.artifact_id,
        )
    )
    return [_serialize(record) for record in session.scalars(statement).all()]
