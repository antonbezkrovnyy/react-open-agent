"""Compressed, content-addressed Dream artifacts and metadata-preserving retention."""
import base64
import gzip
import hashlib
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from normalization_agent.storage.db import as_utc_datetime, insert_for, utc_datetime
from normalization_agent.storage.models import NormalizationDreamArtifactRecord, NormalizationDreamRunRecord


def _metadata(record: NormalizationDreamArtifactRecord) -> dict:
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
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    content = base64.b64encode(gzip.compress(raw)).decode("ascii")
    now = utc_datetime()
    values = {
        "dream_run_id": dream_run_id,
        "kind": kind,
        "path": str(path),
        "sha256": digest,
        "content_encoding": "gzip+base64",
        "content": content,
        "bytes": len(raw),
        "created_at": now,
    }
    session.execute(insert_for(session, NormalizationDreamArtifactRecord).values(**values).on_conflict_do_update(
        index_elements=[NormalizationDreamArtifactRecord.dream_run_id, NormalizationDreamArtifactRecord.kind],
        set_={key: value for key, value in values.items() if key not in {"dream_run_id", "kind"}},
    ))
    session.flush()
    return {key: value for key, value in values.items() if key != "content"}


def get_artifact(session: Session, dream_run_id: str, kind: str) -> dict | None:
    record = session.get(NormalizationDreamArtifactRecord, (dream_run_id, kind))
    if record is None:
        return None
    try:
        if record.content_encoding != "gzip+base64":
            raise ValueError("normalization_dream_artifact_corrupted")
        compressed = base64.b64decode(record.content, validate=True)
        raw = gzip.decompress(compressed)
        content = raw.decode("utf-8", errors="strict")
        if hashlib.sha256(raw).hexdigest() != record.sha256 or len(raw) != record.bytes:
            raise ValueError("normalization_dream_artifact_corrupted")
    except Exception as error:
        raise RuntimeError("normalization_dream_artifact_corrupted") from error
    return {**_metadata(record), "content": content}


def list_artifacts(session: Session, dream_run_id: str) -> list[dict]:
    records = session.scalars(select(NormalizationDreamArtifactRecord).where(
        NormalizationDreamArtifactRecord.dream_run_id == dream_run_id,
    ).order_by(NormalizationDreamArtifactRecord.kind)).all()
    return [_metadata(record) for record in records]


def prune_artifacts(session: Session, per_status: int = 5) -> dict:
    """Delete only DB payloads; run rows and the file archive are never removed."""
    keep: set[str] = set()
    for statuses in (("succeeded",), ("failed", "dead_letter", "interrupted")):
        records = session.scalars(select(NormalizationDreamRunRecord).where(
            NormalizationDreamRunRecord.status.in_(statuses),
            NormalizationDreamRunRecord.dream_run_id.is_not(None),
        ).order_by(
            func.coalesce(NormalizationDreamRunRecord.finished_at, NormalizationDreamRunRecord.created_at).desc(),
            NormalizationDreamRunRecord.id.desc(),
        )).all()
        kept = 0
        for record in records:
            if (record.options or {}).get("pinned"):
                keep.add(record.dream_run_id)
                continue
            if kept < per_status:
                keep.add(record.dream_run_id)
                kept += 1
    deleted = getattr(session.execute(delete(NormalizationDreamArtifactRecord).where(
        NormalizationDreamArtifactRecord.dream_run_id.not_in(keep),
    )), "rowcount", 0)
    session.flush()
    return {"ok": True, "deleted": deleted, "kept_runs": len(keep), "per_status": per_status}
