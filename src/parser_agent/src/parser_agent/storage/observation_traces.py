"""Compressed observation traces with independent successful/failed retention."""
import base64
import gzip
import hashlib

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .db import utc_datetime
from .models import ObservationTraceRecord


def _serialize(record: ObservationTraceRecord, *, include_content: bool = False) -> dict:
    result = {
        "trace_id": record.trace_id,
        "runtime_run_id": record.runtime_run_id,
        "case_id": record.case_id,
        "status": record.status,
        "path": record.path,
        "sha256": record.sha256,
        "content_encoding": record.content_encoding,
        "bytes": record.bytes,
        "created_at": record.created_at.isoformat(),
    }
    if include_content:
        result["content"] = gzip.decompress(base64.b64decode(record.content)).decode("utf-8")
    return result


def put_trace(
    session: Session,
    *,
    trace_id: str,
    case_id: str,
    status: str,
    path: str,
    raw: bytes,
    runtime_run_id: str | None = None,
) -> dict:
    digest = hashlib.sha256(raw).hexdigest()
    content = base64.b64encode(gzip.compress(raw)).decode("ascii")
    session.execute(pg_insert(ObservationTraceRecord).values(
        trace_id=trace_id,
        runtime_run_id=runtime_run_id,
        case_id=case_id,
        status=status,
        path=path,
        sha256=digest,
        content_encoding="gzip+base64",
        content=content,
        bytes=len(raw),
        created_at=utc_datetime(),
    ).on_conflict_do_update(
        index_elements=[ObservationTraceRecord.trace_id],
        set_={
            "runtime_run_id": runtime_run_id,
            "case_id": case_id,
            "status": status,
            "path": path,
            "sha256": digest,
            "content_encoding": "gzip+base64",
            "content": content,
            "bytes": len(raw),
        },
    ))
    session.flush()
    return {"trace_id": trace_id, "status": status, "sha256": digest, "bytes": len(raw)}


def get_trace(session: Session, trace_id: str) -> dict | None:
    record = session.get(ObservationTraceRecord, trace_id)
    return None if record is None else _serialize(record, include_content=True)


def list_traces(
    session: Session,
    *,
    status: str | None = None,
    runtime_run_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    statement = select(ObservationTraceRecord)
    if status is not None:
        statement = statement.where(ObservationTraceRecord.status == status)
    if runtime_run_id is not None:
        statement = statement.where(ObservationTraceRecord.runtime_run_id == runtime_run_id)
    records = session.scalars(
        statement.order_by(ObservationTraceRecord.created_at.desc(), ObservationTraceRecord.trace_id).limit(limit)
    ).all()
    return [_serialize(record) for record in records]


def prune_traces(session: Session, *, per_status: int = 5) -> dict:
    keep = set()
    for status in ("succeeded", "failed"):
        records = list_traces(session, status=status, limit=per_status)
        keep.update(item["trace_id"] for item in records)
    deleted = getattr(session.execute(delete(ObservationTraceRecord).where(
        ObservationTraceRecord.trace_id.not_in(keep),
        # Prune only completed traces beyond retention; active work (running and
        # other non-terminal statuses) is never deleted (D7 diagnostics retention).
        ObservationTraceRecord.status.in_(("succeeded", "failed")),
    )), "rowcount", 0)
    session.flush()
    return {"ok": True, "deleted": deleted, "kept_traces": len(keep), "per_status": per_status}
