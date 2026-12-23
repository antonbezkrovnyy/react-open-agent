"""Domain-neutral tool accounting and partial-history recovery for agent loops."""

from collections.abc import Callable
from dataclasses import dataclass, field
import json

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.messages.tool import ToolCall


@dataclass
class RunState:
    """Shared mutable ledger; agents subclass it only for domain-specific terminal state."""

    tool_calls: int = 0
    pending_tool_operations: dict[str, tuple[str, str]] = field(default_factory=dict)
    failed_tool_operations: dict[str, int] = field(default_factory=dict)
    notified_tool_operations: set[str] = field(default_factory=set)
    mutation_generation: int = 0
    pending_correction: str | None = None


@dataclass(frozen=True)
class ToolOutcome:
    """Neutral result handed to an optional agent-specific terminal-submission hook."""

    operation: tuple[str, str] | None
    operation_name: str | None
    payload: dict
    failed: bool


def tool_payload(message: ToolMessage) -> dict:
    content = message.content if isinstance(message.content, str) else json.dumps(message.content, default=str)
    try:
        payload = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def register_tool_call(call: ToolCall, state: RunState) -> None:
    """Register every parallel call before its ToolMessage can arrive."""
    state.tool_calls += 1
    state.pending_tool_operations[call["id"] or ""] = (
        call["name"],
        json.dumps({"name": call["name"], "args": call["args"]}, sort_keys=True, default=str),
    )


def handle_tool_result(
    message: ToolMessage,
    state: RunState,
    mutating: set[str],
    correction: str | Callable[[str], str],
) -> ToolOutcome:
    """Apply failure-generation accounting and stop only repeated failed mutations."""
    operation = state.pending_tool_operations.pop(message.tool_call_id, None)
    payload = tool_payload(message)
    failed = (
        getattr(message, "status", None) == "error"
        or payload.get("ok") is False
        or payload.get("error") is not None
    )
    if operation is not None:
        name, signature = operation
        if failed:
            generation = state.failed_tool_operations.get(signature)
            if generation != state.mutation_generation:
                state.failed_tool_operations[signature] = state.mutation_generation
                state.notified_tool_operations.discard(signature)
            else:
                if name in mutating and signature in state.notified_tool_operations:
                    raise RuntimeError("repeated_failed_tool_operation")
                state.notified_tool_operations.add(signature)
                state.pending_correction = correction(name) if callable(correction) else correction
        else:
            state.failed_tool_operations.pop(signature, None)
            state.notified_tool_operations.discard(signature)
            if name in mutating:
                state.mutation_generation += 1
    return ToolOutcome(
        operation=operation,
        operation_name=(operation[0] if operation is not None else message.name),
        payload=payload,
        failed=failed,
    )


def scan_tool_messages(
    messages: list,
    state: RunState,
    mutating: set[str],
    correction: str | Callable[[str], str],
    *,
    on_result: Callable[[ToolMessage, ToolOutcome], None] | None = None,
) -> None:
    """Consume every new AI/Tool message, including parallel calls and custom submit hooks."""
    for message in messages:
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                register_tool_call(call, state)
        elif isinstance(message, ToolMessage):
            outcome = handle_tool_result(message, state, mutating, correction)
            if on_result is not None:
                on_result(message, outcome)


def recover_partial_messages(agent, config: dict, trajectory=None) -> int:
    """Recover checkpointer history after GraphRecursionError without changing invoke semantics."""
    if getattr(agent, "checkpointer", None) is None:
        return 0
    try:
        snapshot = agent.get_state(config)
    except Exception:
        return 0
    partial = (snapshot.values or {}).get("messages") or []
    if trajectory is not None:
        for item in partial:
            trajectory.record_message("agent", item)
        trajectory.record("recursion_partial_recovered", messages=len(partial))
    return len(partial)
