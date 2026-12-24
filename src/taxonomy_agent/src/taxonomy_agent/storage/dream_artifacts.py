"""Compressed, content-verified Dream artifacts with metadata-preserving retention."""

import base64
import gzip
import hashlib
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from taxonomy_agent.storage.db import as_utc_datetime, insert_for, utc_datetime
from taxonomy_agent.storage.models import TaxonomyDreamArtifactRecord, TaxonomyDreamRunRecord


def _metadata(record: TaxonomyDreamArtifactRecord) -> dict:
    return {
        "dream_run_id": record.dream_run_id,
        "kind": record.kind,
        "path": record.path,
        "sha256": record.sha256,
        "content_encoding": record.content_encoding,
        "bytes": record.bytes,
        "created_at": as_utc_datetime(record.created_at).isoformat(),
    }


def put_artifact(session: Session, dream_run_id: str, kind: str, path: Path) -> dict:
    """Store exact bytes as gzip+base64 with SHA-256 and original size."""
    raw = path.read_bytes()
    values = {
        "dream_run_id": dream_run_id,
        "kind": kind,
        "path": str(path),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "content_encoding": "gzip+base64",
        "content": base64.b64encode(gzip.compress(raw)).decode("ascii"),
        "bytes": len(raw),
        "created_at": utc_datetime(),
    }
    session.execute(insert_for(session, TaxonomyDreamArtifactRecord).values(**values).on_conflict_do_update(
        index_elements=[TaxonomyDreamArtifactRecord.dream_run_id, TaxonomyDreamArtifactRecord.kind],
        set_={key: value for key, value in values.items() if key not in {"dream_run_id", "kind"}},
    ))
    session.flush()
    return {key: value for key, value in values.items() if key != "content"}


def get_artifact(session: Session, dream_run_id: str, kind: str) -> dict | None:
    """Verify encoding, digest and size before returning decoded UTF-8 content."""
    record = session.get(TaxonomyDreamArtifactRecord, (dream_run_id, kind))
    if record is None:
        return None
    try:
        if record.content_encoding != "gzip+base64":
            raise ValueError("taxonomy_dream_artifact_corrupted")
        raw = gzip.decompress(base64.b64decode(record.content, validate=True))
        if hashlib.sha256(raw).hexdigest() != record.sha256 or len(raw) != record.bytes:
            raise ValueError("taxonomy_dream_artifact_corrupted")
        content = raw.decode("utf-8", errors="strict")
    except Exception as error:
        raise RuntimeError("taxonomy_dream_artifact_corrupted") from error
    return {**_metadata(record), "content": content}


def list_artifacts(session: Session, dream_run_id: str) -> list[dict]:
    """List artifact metadata without exposing compressed payloads."""
    records = session.scalars(select(TaxonomyDreamArtifactRecord).where(
        TaxonomyDreamArtifactRecord.dream_run_id == dream_run_id,
    ).order_by(TaxonomyDreamArtifactRecord.kind)).all()
    return [_metadata(record) for record in records]


def prune_artifacts(session: Session, per_status: int = 5) -> dict:
    """Prune only old DB payloads; never remove run rows or the file archive."""
    keep: set[str] = set()
    for statuses in (("succeeded",), ("failed", "dead_letter", "interrupted")):
        records = session.scalars(select(TaxonomyDreamRunRecord).where(
            TaxonomyDreamRunRecord.status.in_(statuses),
        ).order_by(
            func.coalesce(TaxonomyDreamRunRecord.finished_at, TaxonomyDreamRunRecord.created_at).desc(),
            TaxonomyDreamRunRecord.dream_run_id.desc(),
        )).all()
        kept = 0
        for record in records:
            if (record.options or {}).get("pinned"):
                keep.add(record.dream_run_id)
                continue
            if kept < per_status:
                keep.add(record.dream_run_id)
                kept += 1
    deleted = getattr(session.execute(delete(TaxonomyDreamArtifactRecord).where(
        TaxonomyDreamArtifactRecord.dream_run_id.not_in(keep),
    )), "rowcount", 0)
    session.flush()
    return {"ok": True, "deleted": deleted, "kept_runs": len(keep), "per_status": per_status}
