"""Bounded taxonomy checkpoints with deterministic workspace and trace callbacks."""

from collections import OrderedDict
from collections.abc import Callable
import json
import re
from threading import RLock

from langchain.agents.middleware import before_model
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage


MARKER = re.compile(r"TRAJECTORY_CHECKPOINT:\d+")
CASE_ID = re.compile(r"case_id: ([A-Za-z0-9_-]+)")


def bounded(value: object, limit: int = 500) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


class CheckpointState:
    def __init__(self, messages: list):
        self.messages = messages
        self.processed = 0
        self.tool_calls = 0
        self.attempts: list[dict] = []
        self.markers: set[str] = set()

    def advance(self) -> None:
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
                    self.attempts.append({"name": call["name"], "arguments": bounded(call.get("args", {}))})
            elif isinstance(message, ToolMessage) and self.attempts:
                self.attempts[-1]["result"] = bounded(message.content)
        self.processed = len(self.messages)


_STATES: OrderedDict[int, CheckpointState] = OrderedDict()
_LOCK = RLock()


def state_for(messages: list) -> CheckpointState:
    identifier = id(messages)
    with _LOCK:
        state = _STATES.get(identifier)
        if state is None or state.messages is not messages:
            state = CheckpointState(messages)
        _STATES[identifier] = state
        _STATES.move_to_end(identifier)
        while len(_STATES) > 32:
            _STATES.popitem(last=False)
        state.advance()
        return state


def _case_id(messages: list) -> str | None:
    matches = [match for message in messages if isinstance(message, HumanMessage) for match in CASE_ID.findall(str(message.content))]
    return matches[-1] if matches else None


def checkpoint_for_messages(
    messages: list,
    interval: int = 10,
    status_provider: Callable[[str], dict] | None = None,
) -> dict | None:
    with _LOCK:
        state = state_for(messages)
        calls = state.tool_calls
        if calls == 0 or calls % interval:
            return None
        marker = f"TRAJECTORY_CHECKPOINT:{calls}"
        if marker in state.markers:
            return None
        attempts = [dict(item) for item in state.attempts[-interval:]]
        workspace = None
        case_id = _case_id(messages)
        if status_provider is not None and case_id is not None:
            try:
                status = status_provider(case_id)
            except Exception as error:
                workspace = {"unavailable": type(error).__name__}
            else:
                if status.get("ok"):
                    workspace = {"case_status": status["status"], **status["workspace"]}
        prompt = (
            f"{marker}\nTaxonomy checkpoint. Use the deterministic workspace and attempt ledger as current memory. "
            "Do not write a MEMORY response, a final response or a blocked decision for this checkpoint. Continue "
            "the workflow now with one minimal next action and the appropriate tool call; do not repeat attempts "
            "without new information. Follow inspect → search_mappings → full reference search → one complete "
            "upsert → preview → validate → submit. Pending lookups and unfinished design are not blockers. Only "
            "after a successful submit, the final response remains clean TaxonomyResponse JSON.\n"
        )
        if workspace is not None:
            prompt += "Deterministic workspace: " + json.dumps(workspace, ensure_ascii=False) + "\n"
        prompt += "Attempt ledger: " + json.dumps(attempts, ensure_ascii=False)
        return {"tool_calls": calls, "marker": marker, "attempts": attempts, "workspace": workspace, "prompt": prompt}


def checkpoint_middleware(
    *,
    interval: int = 10,
    status_provider: Callable[[str], dict] | None = None,
    on_checkpoint: Callable[[dict], None] | None = None,
):
    @before_model
    def trajectory_checkpoint(state, runtime):
        checkpoint = checkpoint_for_messages(state["messages"], max(1, interval), status_provider)
        if checkpoint is None:
            return None
        payload = {key: checkpoint[key] for key in ("tool_calls", "marker", "attempts", "workspace") if checkpoint.get(key) is not None}
        if on_checkpoint is not None:
            on_checkpoint(payload)
        runtime.stream_writer(payload)
        return {"messages": [HumanMessage(content=checkpoint["prompt"])]}
    return trajectory_checkpoint
