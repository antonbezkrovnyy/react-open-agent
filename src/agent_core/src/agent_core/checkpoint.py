"""Shared bounded checkpoint ledger state with identity-aware LRU storage."""

from collections import OrderedDict
import json
import re
from threading import RLock

from langchain_core.messages import AIMessage, ToolMessage


MARKER = re.compile(r"TRAJECTORY_CHECKPOINT:\d+")


def bounded(value: object, limit: int = 500) -> str:
    serialized = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return serialized if len(serialized) <= limit else serialized[:limit] + "…"


class CheckpointState:
    """Incrementally fold new messages into a bounded attempt ledger."""

    def __init__(self, messages: list):
        self.messages = messages
        self.processed = 0
        self.tool_calls = 0
        self.attempts = []
        self.markers = set()

    def advance(self, *, clip_chars: int = 500) -> None:
        if len(self.messages) < self.processed:
            self.processed = 0
            self.tool_calls = 0
            self.attempts.clear()
            self.markers.clear()
        for message in self.messages[self.processed:]:
            self.markers.update(MARKER.findall(str(getattr(message, "content", ""))))
            if isinstance(message, AIMessage):
                for call in message.tool_calls:
                    self.tool_calls += 1
                    self.attempts.append({
                        "name": call["name"],
                        "arguments": bounded(call.get("args", {}), clip_chars),
                    })
            elif isinstance(message, ToolMessage) and self.attempts:
                self.attempts[-1]["result"] = bounded(message.content, clip_chars)
        self.processed = len(self.messages)


class CheckpointStore:
    """Thread-safe per-message-list identity cache with a bounded LRU."""

    def __init__(self, *, max_states: int = 32, clip_chars: int = 500) -> None:
        self.max_states = max_states
        self.clip_chars = clip_chars
        self._states: OrderedDict[int, CheckpointState] = OrderedDict()
        self._lock = RLock()

    @property
    def lock(self):
        """Serialize checkpoint construction with its state update."""
        return self._lock

    def state_for(
        self,
        messages: list,
        *,
        max_states: int | None = None,
        clip_chars: int | None = None,
    ) -> CheckpointState:
        identifier = id(messages)
        with self._lock:
            state = self._states.get(identifier)
            if state is None or state.messages is not messages:
                state = CheckpointState(messages)
            self._states[identifier] = state
            self._states.move_to_end(identifier)
            capacity = self.max_states if max_states is None else max_states
            while len(self._states) > capacity:
                self._states.popitem(last=False)
            state.advance(clip_chars=self.clip_chars if clip_chars is None else clip_chars)
            return state
