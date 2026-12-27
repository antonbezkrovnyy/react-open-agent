"""Append-only run journal: resume after crash and deterministic replay evidence."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast


class Journal:
    """JSONL append-only; every line is a self-sufficient event for resume/report."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, event: dict[str, Any]) -> None:
        stamped = {"ts": datetime.now(timezone.utc).isoformat(), **event}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(stamped, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def events(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        events: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                value: object = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                events.append(cast(dict[str, Any], value))
        return events

    def completed_families(self) -> set[str]:
        """Families marked done in prior runs (resume skips them)."""
        done: set[str] = set()
        for event in self.events():
            if event.get("event") == "family_done" and isinstance(event.get("family_id"), str):
                done.add(event["family_id"])
        return done

    def line_results(self) -> dict[int, dict[str, Any]]:
        """Latest deterministic per-line result keyed by line number (replay baseline)."""
        results: dict[int, dict[str, Any]] = {}
        for event in self.events():
            if event.get("event") == "line_result" and isinstance(event.get("line_number"), int):
                results[event["line_number"]] = event
        return results
