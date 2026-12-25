"""Incremental Taxonomy persistence adapter for the shared trajectory recorder."""

from pathlib import Path
from typing import Any

from agent_core.trajectory import TrajectoryRecorder, select_trace_bytes
from taxonomy_agent.storage import traces as trace_repository
from taxonomy_agent.storage.db import session_scope


def durable_trajectory(path: Path, context: dict[str, Any], metadata: dict[str, Any]) -> TrajectoryRecorder:
    """Persist every event immediately; final save_from_file only updates status and correlation IDs."""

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
                taxonomy_release=metadata["taxonomy_release"],
                raw=select_trace_bytes(raw, trace_id),
            )

    return TrajectoryRecorder(path, context, on_write=persist)
