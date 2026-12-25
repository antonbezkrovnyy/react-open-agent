"""Append-only JSONL-трасса прогона агента (переехала из parser_agent без изменений).

Общий формат умышленный: трассы обоих агентов читаются одними инструментами,
сверка метрик (пик токенов, попытки submit, дубликаты tool-вызовов) — одна
реализация на всех.
"""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage


def select_trace_bytes(raw: bytes, trace_id: str) -> bytes:
    """Return exact JSONL lines owned by one trace, preserving bytes and append order."""
    selected = []
    for line in raw.splitlines(keepends=True):
        event = json.loads(line)
        if event.get("trace_id") == trace_id:
            selected.append(line)
    return b"".join(selected)


class TrajectoryRecorder:
    def __init__(self, path: Path, context: dict[str, Any] | None = None, *, on_write: Callable[[str, bytes], None] | None = None):
        self.path = path
        self.context = context or {}
        self._on_write = on_write
        self.trace_id = uuid4().hex
        self.events = 0
        self.tools: dict[str, dict[str, int]] = {}
        self.duplicate_tool_calls = 0
        self._call_fingerprints = set()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._stream = self.path.open("a", encoding="utf-8")
        self._closed = False
        self.record("trace_start", **self.context)

    def record(self, event: str, **payload: Any) -> None:
        row = {
            "at": datetime.now(timezone.utc).isoformat(),
            "trace_id": self.trace_id,
            "event": event,
            **payload,
        }
        self._stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        self.events += 1
        if self.events % 16 == 0:
            self._stream.flush()
        self._publish()

    def _publish(self) -> None:
        if self._on_write is not None:
            self._stream.flush()
            self._on_write(self.trace_id, self.path.read_bytes())

    def flush(self) -> None:
        if not self._closed:
            self._stream.flush()
            self._publish()

    def close(self) -> None:
        if not self._closed:
            self._publish()
            self._stream.close()
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def record_message(self, source: str, message: BaseMessage) -> None:
        payload: dict[str, Any] = {
            "source": source,
            "message_type": message.type,
            "content": message.content,
        }
        if isinstance(message, AIMessage):
            payload["tool_calls"] = message.tool_calls
            payload["usage_metadata"] = message.usage_metadata
            for call in message.tool_calls:
                self.record_tool_call(dict(call))
        if isinstance(message, ToolMessage):
            payload.update({
                "name": message.name,
                "tool_call_id": message.tool_call_id,
                "status": message.status,
            })
            tool = self.tools.setdefault(message.name or "unknown", self.empty_tool_metrics())
            tool["result_chars"] += len(message.content) if isinstance(message.content, str) else len(json.dumps(message.content, ensure_ascii=False, default=str))
        self.record("message", **payload)

    def record_tool_call(self, call: dict[str, Any]) -> None:
        name = call["name"]
        serialized = json.dumps(call.get("args", {}), ensure_ascii=False, sort_keys=True, default=str)
        fingerprint = hashlib.sha256(f"{name}:{serialized}".encode("utf-8")).hexdigest()
        duplicate = fingerprint in self._call_fingerprints
        self._call_fingerprints.add(fingerprint)
        tool = self.tools.setdefault(name, self.empty_tool_metrics())
        tool["calls"] += 1
        tool["input_chars"] += len(serialized)
        if duplicate:
            tool["duplicate_calls"] += 1
            self.duplicate_tool_calls += 1
        self.record("tool_call", name=name, arguments=call.get("args", {}), duplicate=duplicate)

    @staticmethod
    def empty_tool_metrics() -> dict[str, int]:
        return {"calls": 0, "duplicate_calls": 0, "input_chars": 0, "result_chars": 0}

    def summary(self) -> dict[str, Any]:
        self.flush()
        return {
            "trace_id": self.trace_id,
            "trace_path": str(self.path),
            "events": self.events,
            "tools": self.tools,
            "duplicate_tool_calls": self.duplicate_tool_calls,
        }
