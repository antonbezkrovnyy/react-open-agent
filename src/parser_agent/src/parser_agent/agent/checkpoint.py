import json
import re

from langchain.agents.middleware import before_model
from langchain_core.messages import HumanMessage
from agent_core.checkpoint import CheckpointState, CheckpointStore, bounded as core_bounded
from parser_agent.config import Settings
from parser_agent.services.runtime import runtime as case_runtime


CASE_ID = re.compile(r"case_id=([A-Za-z0-9_-]+)")


def bounded(value: object, limit: int | None = None) -> str:
    limit = limit or Settings.from_env(require_database=False).agent_checkpoint_clip_chars
    return core_bounded(value, limit or Settings.from_env(require_database=False).agent_checkpoint_clip_chars)


_STORE = CheckpointStore()


def state_for(messages: list) -> CheckpointState:
    settings = Settings.from_env(require_database=False)
    return _STORE.state_for(
        messages,
        max_states=settings.agent_checkpoint_state_cache,
        clip_chars=settings.agent_checkpoint_clip_chars,
    )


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
    with _STORE.lock:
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
            "Контрольная точка исследования и read-only ledger, а не запрос текстового ответа. "
            "Не останавливайся и не выводи текстовый ответ/final: продолжай работу через tools. "
            "Сверь путь с inspect → set_case(log_description) → research/execute → plan/preview → minimal save → "
            "execute draft → validate release → publish → execute active → set_case(reason/report) → submit. "
            "Если путь неверен, измени его; не повторяй attempts без новой информации.\n"
        )
        if workspace is not None:
            prompt += "Детерминированный workspace (актуальнее compacted history): " + json.dumps(
                workspace, ensure_ascii=False,
            ) + "\n"
            if workspace.get("outstanding"):
                prompt += (
                    "В workspace есть незаполненные case fields. Следующим tool call выполни указанное next_action "
                    "через соответствующий tool; не продолжай grammar/probe loop, игнорируя case workflow.\n"
                )
            elif str(workspace.get("next_action", "")).startswith("submit("):
                prompt += (
                    "Workspace готов к submit. Следующим tool call вызови submit для текущего case; "
                    "не редактируй published draft и не запускай новые grammar/probe циклы.\n"
                )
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
