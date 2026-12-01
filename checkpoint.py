import json

from langchain.agents.middleware import before_model
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage


def bounded(value: object, limit: int = 500) -> str:
    serialized = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return serialized if len(serialized) <= limit else serialized[:limit] + "…"


def checkpoint_for_messages(messages: list, interval: int = 10) -> dict | None:
    tool_calls = sum(len(message.tool_calls) for message in messages if isinstance(message, AIMessage))
    if tool_calls == 0 or tool_calls % interval:
        return None
    marker = f"TRAJECTORY_CHECKPOINT:{tool_calls}"
    if any(marker in str(getattr(message, "content", "")) for message in messages):
        return None
    attempts = []
    for message in messages:
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                attempts.append({
                    "name": call["name"],
                    "arguments": bounded(call.get("args", {})),
                })
        elif isinstance(message, ToolMessage) and attempts:
            attempts[-1]["result"] = bounded(message.content)
    ledger = json.dumps(attempts[-interval:], ensure_ascii=False)
    prompt = (
        f"{marker}\n"
        "Контрольная точка исследования. Сначала выведи короткий блок MEMORY: "
        "текущая Family/parser, failed layer, что уже испробовано и отклонено, "
        "какая новая информация получена и какое одно следующее действие минимально необходимо. "
        "Сверь путь с search → execute → diagnose → minimal revision → validate → save → execute. "
        "Если путь неверен, измени его; не повторяй attempts без новой информации. "
        f"Attempt ledger: {ledger}"
    )
    return {
        "tool_calls": tool_calls,
        "marker": marker,
        "attempts": attempts[-interval:],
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
