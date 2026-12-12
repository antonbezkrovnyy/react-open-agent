"""Контрольные точки цикла: MEMORY-блок каждые N tool-вызовов (mirror checkpoint.py парсера).

Механизм общий, лексика — доменная: путь нормализатора это inspect → search →
upsert → preview → validate → submit, а не parser-овый execute/diagnose.
"""
from collections import OrderedDict
import json
import re

from langchain.agents.middleware import before_model
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage


MARKER = re.compile(r"TRAJECTORY_CHECKPOINT:\d+")


def bounded(value: object, limit: int = 500) -> str:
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


def state_for(messages: list) -> CheckpointState:
    identifier = id(messages)
    state = _STATES.get(identifier)
    if state is None or state.messages is not messages:
        state = CheckpointState(messages)
    _STATES[identifier] = state
    _STATES.move_to_end(identifier)
    while len(_STATES) > 32:
        _STATES.popitem(last=False)
    state.advance()
    return state


def checkpoint_for_messages(messages: list, interval: int = 10) -> dict | None:
    state = state_for(messages)
    tool_calls = state.tool_calls
    if tool_calls == 0 or tool_calls % interval:
        return None
    marker = f"TRAJECTORY_CHECKPOINT:{tool_calls}"
    if marker in state.markers:
        return None
    attempts = [dict(attempt) for attempt in state.attempts[-interval:]]
    ledger = json.dumps(attempts, ensure_ascii=False)
    prompt = (
        f"{marker}\n"
        "Контрольная точка нормализации. Сначала выведи короткий блок MEMORY: "
        "текущий parser/profile, какие search уже доказаны reuse/отклонены, какие слоты формы "
        "заполнены, какая новая информация получена и какое одно следующее действие минимально необходимо. "
        "Сверь путь с inspect → search → upsert → preview → validate → submit. "
        "Если путь неверен, измени его; не повторяй attempts без новой информации. "
        f"Attempt ledger: {ledger}"
    )
    return {
        "tool_calls": tool_calls,
        "marker": marker,
        "attempts": attempts,
        "prompt": prompt,
    }


@before_model
def trajectory_checkpoint(state, runtime) -> dict | None:
    checkpoint = checkpoint_for_messages(state["messages"])
    if checkpoint is None:
        return None
    runtime.stream_writer({
        "tool_calls": checkpoint["tool_calls"],
        "marker": checkpoint["marker"],
        "attempts": checkpoint["attempts"],
    })
    return {"messages": [HumanMessage(content=checkpoint["prompt"])]}
