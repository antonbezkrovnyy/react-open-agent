"""Compressed durable taxonomy traces with no host path in the public read model."""

import base64
import gzip
import hashlib

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .db import insert_for, utcnow
from .models import TaxonomyTraceRecord


def _serialize(record: TaxonomyTraceRecord, *, include_content: bool = False) -> dict:
    result = {
        "trace_id": record.trace_id,
        "runtime_run_id": record.runtime_run_id,
        "case_id": record.case_id,
        "research_id": record.research_id,
        "parser_id": record.parser_id,
        "status": record.status,
        "parser_release": record.parser_release,
        "normalization_release": record.normalization_release,
        "taxonomy_release": record.taxonomy_release,
        "sha256": record.sha256,
        "content_encoding": record.content_encoding,
        "bytes": record.bytes,
        "created_at": record.created_at,
    }
    if include_content:
        result["content"] = gzip.decompress(base64.b64decode(record.content)).decode("utf-8")
    return result


def put_trace(
    session: Session,
    *,
    trace_id: str,
    runtime_run_id: str | None,
    case_id: str | None,
    research_id: str | None,
    parser_id: str,
    status: str,
    parser_release: int,
    normalization_release: int,
    taxonomy_release: int,
    raw: bytes,
) -> dict:
    digest = hashlib.sha256(raw).hexdigest()
    content = base64.b64encode(gzip.compress(raw)).decode("ascii")
    values = {
        "trace_id": trace_id,
        "runtime_run_id": runtime_run_id,
        "case_id": case_id,
        "research_id": research_id,
        "parser_id": parser_id,
        "status": status,
        "parser_release": parser_release,
        "normalization_release": normalization_release,
        "taxonomy_release": taxonomy_release,
        "sha256": digest,
        "content_encoding": "gzip+base64",
        "content": content,
        "bytes": len(raw),
        "created_at": utcnow(),
    }
    session.execute(insert_for(session, TaxonomyTraceRecord).values(**values).on_conflict_do_update(
        index_elements=[TaxonomyTraceRecord.trace_id],
        set_={key: value for key, value in values.items() if key not in {"trace_id", "created_at"}},
    ))
    session.flush()
    return {"trace_id": trace_id, "sha256": digest, "bytes": len(raw)}


def get_trace(session: Session, trace_id: str) -> dict | None:
    record = session.get(TaxonomyTraceRecord, trace_id)
    return None if record is None else _serialize(record, include_content=True)


def list_traces(
    session: Session,
    *,
    status: str | None = None,
    runtime_run_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    statement = select(TaxonomyTraceRecord)
    if status is not None:
        statement = statement.where(TaxonomyTraceRecord.status == status)
    if runtime_run_id is not None:
        statement = statement.where(TaxonomyTraceRecord.runtime_run_id == runtime_run_id)
    records = session.scalars(
        statement.order_by(TaxonomyTraceRecord.created_at.desc(), TaxonomyTraceRecord.trace_id).limit(limit),
    ).all()
    return [_serialize(record) for record in records]


def prune_traces(session: Session, *, per_status: int = 5) -> dict:
    keep = set()
    for status in ("succeeded", "failed"):
        keep.update(item["trace_id"] for item in list_traces(session, status=status, limit=per_status))
    deleted = getattr(session.execute(
        # Prune only completed traces beyond retention; active work (running and
        # other non-terminal statuses) is never deleted (D7 diagnostics retention).
        delete(TaxonomyTraceRecord).where(
            TaxonomyTraceRecord.trace_id.not_in(keep),
            TaxonomyTraceRecord.status.in_(("succeeded", "failed")),
        ),
    ), "rowcount", 0)
    session.flush()
    return {"deleted": deleted, "kept_traces": len(keep), "per_status": per_status}
