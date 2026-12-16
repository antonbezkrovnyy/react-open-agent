import base64
import gzip
import hashlib
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .db import utc_datetime
from .models import DreamArtifactRecord, DreamRunRecord

TERMINAL_STATUSES = ("succeeded", "failed", "dead_letter", "interrupted")


def put_artifact(session: Session, dream_run_id: str, kind: str, path: Path) -> dict:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    content = base64.b64encode(gzip.compress(raw)).decode("ascii")
    session.execute(pg_insert(DreamArtifactRecord).values(
        dream_run_id=dream_run_id,
        kind=kind,
        path=str(path),
        sha256=digest,
        content_encoding="gzip+base64",
        content=content,
        bytes=len(raw),
        created_at=utc_datetime(),
    ).on_conflict_do_update(
        index_elements=[DreamArtifactRecord.dream_run_id, DreamArtifactRecord.kind],
        set_={
            "path": str(path),
            "sha256": digest,
            "content_encoding": "gzip+base64",
            "content": content,
            "bytes": len(raw),
            "created_at": utc_datetime(),
        },
    ))
    session.flush()
    return {"dream_run_id": dream_run_id, "kind": kind, "path": str(path), "sha256": digest, "bytes": len(raw)}


def get_artifact(session: Session, dream_run_id: str, kind: str) -> dict | None:
    record = session.get(DreamArtifactRecord, (dream_run_id, kind))
    if record is None:
        return None
    content = gzip.decompress(base64.b64decode(record.content)).decode("utf-8")
    return {
        "dream_run_id": record.dream_run_id,
        "kind": record.kind,
        "path": record.path,
        "sha256": record.sha256,
        "content_encoding": record.content_encoding,
        "bytes": record.bytes,
        "content": content,
        "created_at": record.created_at.isoformat(),
    }


def list_artifacts(session: Session, dream_run_id: str) -> list[dict]:
    records = session.scalars(select(DreamArtifactRecord).where(
        DreamArtifactRecord.dream_run_id == dream_run_id,
    ).order_by(DreamArtifactRecord.kind)).all()
    return [{
        "dream_run_id": record.dream_run_id,
        "kind": record.kind,
        "path": record.path,
        "sha256": record.sha256,
        "bytes": record.bytes,
        "content_encoding": record.content_encoding,
        "created_at": record.created_at.isoformat(),
    } for record in records]


def prune_artifacts(session: Session, per_status: int = 5) -> dict:
    """Keep 5 latest successful + 5 latest other terminal runs; pinned is exempt."""
    keep = set()
    for statuses in (("succeeded",), ("failed", "dead_letter", "interrupted")):
        records = session.scalars(select(DreamRunRecord).where(
            DreamRunRecord.status.in_(statuses),
        ).order_by(DreamRunRecord.finished_at.desc())).all()
        kept = 0
        for record in records:
            if record.options.get("pinned"):
                keep.add(record.dream_run_id)
                continue
            if kept < per_status:
                keep.add(record.dream_run_id)
                kept += 1
    deleted = getattr(session.execute(delete(DreamArtifactRecord).where(
        DreamArtifactRecord.dream_run_id.not_in(keep),
    )), "rowcount", 0)
    session.flush()
    return {"ok": True, "deleted": deleted, "kept_runs": len(keep), "per_status": per_status}
