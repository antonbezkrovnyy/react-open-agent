"""Observation-trace persistence and DB-only reads for the analysis contour."""
import json
from pathlib import Path
from typing import Any

from agent_core.trajectory import TrajectoryRecorder
from parser_agent.config import Settings
from parser_agent.storage import observation_traces
from parser_agent.storage.db import Session, engine, session_scope


def save_from_file(
    *,
    trace_id: str,
    case_id: str,
    status: str,
    path: Path,
    start_offset: int,
) -> dict:
    """Persist only this recorder's segment, including append-only shared JSONL files."""
    with path.open("rb") as stream:
        stream.seek(start_offset)
        segment = stream.read()
    selected = []
    runtime_run_id = None
    for line in segment.splitlines(keepends=True):
        try:
            event = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("observation_trace_invalid") from error
        if event.get("trace_id") == trace_id:
            selected.append(line)
            candidate = event.get("runtime_run_id")
            if runtime_run_id is None and isinstance(candidate, str):
                runtime_run_id = candidate
    raw = b"".join(selected)
    if not raw:
        raise ValueError("observation_trace_missing")
    with session_scope() as session:
        stored = observation_traces.put_trace(
            session,
            trace_id=trace_id,
            case_id=case_id,
            status=status,
            path=str(path),
            raw=raw,
            runtime_run_id=runtime_run_id,
        )
        retention = observation_traces.prune_traces(
            session,
            per_status=Settings.from_env(require_database=False).observation_trace_retention,
        )
    return {**stored, "retention": retention}


def get(trace_id: str) -> dict | None:
    with Session(engine()) as session:
        return observation_traces.get_trace(session, trace_id)


def list_latest(
    *,
    per_status: int | None = None,
    include_content: bool = True,
    runtime_run_id: str | None = None,
) -> list[dict]:
    """Read the analyzer input from PostgreSQL, never from the provenance path."""
    per_status = (
        Settings.from_env(require_database=False).analysis_retention_per_status if per_status is None else per_status
    )
    with Session(engine()) as session:
        metadata = [
            *observation_traces.list_traces(
                session,
                status="succeeded",
                runtime_run_id=runtime_run_id,
                limit=per_status,
            ),
            *observation_traces.list_traces(
                session,
                status="failed",
                runtime_run_id=runtime_run_id,
                limit=per_status,
            ),
        ]
        if not include_content:
            return sorted(metadata, key=lambda item: item["created_at"], reverse=True)
        items = [observation_traces.get_trace(session, item["trace_id"]) for item in metadata]
    result = [item for item in items if item is not None]
    return sorted(result, key=lambda item: item["created_at"], reverse=True)


def durable_trajectory(path: Path, context: dict[str, Any], metadata: dict[str, Any]) -> TrajectoryRecorder:
    """Persist only this recorder's segment immediately, including shared append-only JSONL files."""

    def persist(trace_id: str, raw: bytes) -> None:
        selected = []
        for line in raw.splitlines(keepends=True):
            event = json.loads(line)
            if event.get("trace_id") == trace_id:
                selected.append(line)
        with session_scope() as session:
            observation_traces.put_trace(
                session,
                trace_id=trace_id,
                case_id=metadata["case_id"],
                status="running",
                path=str(path),
                raw=b"".join(selected),
                runtime_run_id=metadata.get("runtime_run_id"),
            )

    return TrajectoryRecorder(path, context, on_write=persist)
