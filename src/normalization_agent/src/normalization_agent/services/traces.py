"""Persist and read normalization traces through the owning database, never provenance paths."""

import json
from pathlib import Path
from typing import Any

from agent_core.trajectory import TrajectoryRecorder, select_trace_bytes
from normalization_agent.storage import traces as trace_repository
from normalization_agent.storage.db import Session, engine, ensure_schema, session_scope


def save_from_file(
    *,
    trace_id: str,
    path: Path,
    runtime_run_id: str | None,
    case_id: str | None,
    research_id: str | None,
    parser_id: str,
    status: str,
    parser_release: int,
    normalization_release: int,
    retention: int,
) -> dict:
    raw = path.read_bytes()
    selected = []
    for line in raw.splitlines(keepends=True):
        try:
            event = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("normalization_trace_invalid") from error
        if event.get("trace_id") == trace_id:
            selected.append(line)
    if not selected:
        raise ValueError("normalization_trace_missing")
    with session_scope() as session:
        stored = trace_repository.put_trace(
            session,
            trace_id=trace_id,
            runtime_run_id=runtime_run_id,
            case_id=case_id,
            research_id=research_id,
            parser_id=parser_id,
            status=status,
            parser_release=parser_release,
            normalization_release=normalization_release,
            raw=b"".join(selected),
        )
        retention_report = trace_repository.prune_traces(session, per_status=retention)
    return {**stored, "retention": retention_report}


def get(trace_id: str) -> dict | None:
    ensure_schema()
    with Session(engine()) as session:
        return trace_repository.get_trace(session, trace_id)


def list_traces(
    *,
    status: str | None = None,
    runtime_run_id: str | None = None,
    limit: int = 50,
    include_content: bool = False,
) -> list[dict]:
    ensure_schema()
    with Session(engine()) as session:
        metadata = trace_repository.list_traces(
            session,
            status=status,
            runtime_run_id=runtime_run_id,
            limit=limit,
        )
        if not include_content:
            return metadata
        items = [trace_repository.get_trace(session, item["trace_id"]) for item in metadata]
        return [item for item in items if item is not None]


def durable_trajectory(path: Path, context: dict[str, Any], metadata: dict[str, Any]) -> TrajectoryRecorder:
    """Persist every event immediately; final save_from_file updates status and correlation IDs."""

    def persist(trace_id: str, raw: bytes) -> None:
        with session_scope() as session:
            trace_repository.put_trace(
                session,
                trace_id=trace_id,
                runtime_run_id=metadata.get("runtime_run_id"),
                case_id=metadata.get("case_id"),
                research_id=metadata.get("research_id"),
                parser_id=metadata["parser_id"],
                status="running",
                parser_release=metadata["parser_release"],
                normalization_release=metadata["normalization_release"],
                raw=select_trace_bytes(raw, trace_id),
            )

    return TrajectoryRecorder(path, context, on_write=persist)
