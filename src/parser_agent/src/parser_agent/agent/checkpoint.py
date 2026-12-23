from collections import OrderedDict
import json
import re
from threading import RLock

from langchain.agents.middleware import before_model
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from parser_agent.config import Settings
from parser_agent.services.runtime import runtime as case_runtime


MARKER = re.compile(r"TRAJECTORY_CHECKPOINT:\d+")
CASE_ID = re.compile(r"case_id=([A-Za-z0-9_-]+)")


def bounded(value: object, limit: int | None = None) -> str:
    limit = limit or Settings.from_env(require_database=False).agent_checkpoint_clip_chars
    serialized = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return serialized if len(serialized) <= limit else serialized[:limit] + "…"


class CheckpointState:
    def __init__(self, messages: list):
        self.messages = messages
        self.processed = 0
        self.tool_calls = 0
        self.attempts = []
        self.markers = set()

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
                    self.attempts.append({
                        "name": call["name"],
                        "arguments": bounded(call.get("args", {})),
                    })
            elif isinstance(message, ToolMessage) and self.attempts:
                self.attempts[-1]["result"] = bounded(message.content)
        self.processed = len(self.messages)


_STATES: OrderedDict[int, CheckpointState] = OrderedDict()
_STATES_LOCK = RLock()


def state_for(messages: list) -> CheckpointState:
    identifier = id(messages)
    with _STATES_LOCK:
        state = _STATES.get(identifier)
        if state is None or state.messages is not messages:
            state = CheckpointState(messages)
        _STATES[identifier] = state
        _STATES.move_to_end(identifier)
        max_states = Settings.from_env(require_database=False).agent_checkpoint_state_cache
        while len(_STATES) > max_states:
            _STATES.popitem(last=False)
        state.advance()
        return state


def _case_id_for_messages(messages: list) -> str | None:
    matches = []
    for message in messages:
        if isinstance(message, HumanMessage):
            matches.extend(CASE_ID.findall(str(message.content)))
    return matches[-1] if matches else None


def _workspace_for_messages(messages: list, status_provider) -> dict | None:
    if status_provider is None:
        return None
    case_id = _case_id_for_messages(messages)
    if case_id is None:
        return None
    try:
        status = status_provider(case_id)
    except Exception as error:
        return {"unavailable": type(error).__name__}
    if not status.get("ok"):
        return None
    return {
        "case_id": case_id,
        "case_status": status["status"],
        "verdict_preview": status["verdict_preview"],
        "filled": status["filled"],
        "outstanding": status["outstanding"],
        "next_action": status["next_action"],
        **status["workspace"],
    }


def checkpoint_for_messages(messages: list, interval: int | None = None, status_provider=None) -> dict | None:
    interval = interval or Settings.from_env(require_database=False).agent_checkpoint_interval
    with _STATES_LOCK:
        state = state_for(messages)
        tool_calls = state.tool_calls
        if tool_calls == 0 or tool_calls % interval:
            return None
        marker = f"TRAJECTORY_CHECKPOINT:{tool_calls}"
        if marker in state.markers:
            return None
        attempts = [dict(attempt) for attempt in state.attempts[-interval:]]
        workspace = _workspace_for_messages(messages, status_provider)
        ledger = json.dumps(attempts, ensure_ascii=False)
        prompt = (
            f"{marker}\n"
            "Контрольная точка исследования. Сначала выведи короткий блок MEMORY (не более 8 строк): "
            "Family/parser, failed layer, что уже испробовано и отклонено, новая информация и одно "
            "минимально необходимое следующее действие. Не пересказывай history. "
            "Сверь путь с inspect → research/execute → plan/preview → minimal save → execute draft → "
            "validate release → publish → execute active → set_case → submit. "
            "Если путь неверен, измени его; не повторяй attempts без новой информации.\n"
        )
        if workspace is not None:
            prompt += "Детерминированный workspace (актуальнее compacted history): " + json.dumps(
                workspace, ensure_ascii=False,
            ) + "\n"
        prompt += f"Attempt ledger: {ledger}"
        return {
            "tool_calls": tool_calls,
            "marker": marker,
            "attempts": attempts,
            "workspace": workspace,
            "prompt": prompt,
        }


@before_model
def trajectory_checkpoint(state, runtime) -> dict | None:
    checkpoint = checkpoint_for_messages(state["messages"], status_provider=case_runtime.case_status)
    if checkpoint is None:
        return None
    payload = {
        "tool_calls": checkpoint["tool_calls"],
        "marker": checkpoint["marker"],
        "attempts": checkpoint["attempts"],
    }
    if checkpoint.get("workspace") is not None:
        payload["workspace"] = checkpoint["workspace"]
    runtime.stream_writer(payload)
    return {"messages": [HumanMessage(content=checkpoint["prompt"])]}
