"""Периодический MEMORY и детерминированный workspace вместо пересказа истории."""
from collections import OrderedDict
from collections.abc import Callable
import json
import re
from threading import RLock

from langchain.agents.middleware import before_model
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from normalization_agent.services import cases as case_service


MARKER = re.compile(r"TRAJECTORY_CHECKPOINT:\d+")
CASE_ID = re.compile(r"case_id=([A-Za-z0-9_-]+)")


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
_STATES_LOCK = RLock()


def state_for(messages: list) -> CheckpointState:
    identifier = id(messages)
    with _STATES_LOCK:
        state = _STATES.get(identifier)
        if state is None or state.messages is not messages:
            state = CheckpointState(messages)
        _STATES[identifier] = state
        _STATES.move_to_end(identifier)
        while len(_STATES) > 32:
            _STATES.popitem(last=False)
        state.advance()
        return state


def _case_id_for_messages(messages: list) -> str | None:
    matches = []
    for message in messages:
        if isinstance(message, HumanMessage):
            matches.extend(CASE_ID.findall(str(message.content)))
    return matches[-1] if matches else None


def _workspace_for_messages(messages: list, status_provider: Callable[[str], dict] | None) -> dict | None:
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


def checkpoint_for_messages(
    messages: list,
    interval: int = 10,
    status_provider: Callable[[str], dict] | None = None,
) -> dict | None:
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
            "Контрольная точка нормализации. Сначала выведи короткий блок MEMORY (не более 8 строк): "
            "текущий parser/profile, что уже испробовано и отклонено, какие слоты формы заполнены, "
            "новая информация и одно минимально необходимое следующее действие. Не пересказывай history; "
            "MEMORY — только рабочая заметка, финальный ответ всегда остаётся чистым NormalizationResponse JSON. "
            "Сверь путь с inspect → preview_normalization → upsert → validate_draft → preview replay → "
            "save draft контроллером → submit. "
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


def checkpoint_middleware(
    *,
    interval: int = 10,
    status_provider: Callable[[str], dict] | None = case_service.case_status,
    on_checkpoint: Callable[[dict], None] | None = None,
):
    """Собирает middleware; callback нужен invoke-циклу без custom stream."""

    @before_model
    def trajectory_checkpoint(state, runtime) -> dict | None:
        checkpoint = checkpoint_for_messages(
            state["messages"], interval=max(1, interval), status_provider=status_provider,
        )
        if checkpoint is None:
            return None
        payload = {
            "tool_calls": checkpoint["tool_calls"],
            "marker": checkpoint["marker"],
            "attempts": checkpoint["attempts"],
        }
        if checkpoint.get("workspace") is not None:
            payload["workspace"] = checkpoint["workspace"]
        if on_checkpoint is not None:
            on_checkpoint(payload)
        runtime.stream_writer(payload)
        return {"messages": [HumanMessage(content=checkpoint["prompt"])]}

    return trajectory_checkpoint


trajectory_checkpoint = checkpoint_middleware()
