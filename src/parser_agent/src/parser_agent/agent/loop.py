from dataclasses import dataclass, field
import json
import re
import time

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from pydantic import ValidationError

from parser_agent.domain.models import ParserResponse
from parser_agent.services import feedback
from .tools import MUTATING_TOOLS
from agent_core.trajectory import TrajectoryRecorder
from .validation import check_response

from .limits import agent_limits, check_agent_limits
from .metrics import make_model_metrics, record_model_metrics


def error_response(code: str, message: str, **details) -> str:
    return json.dumps({
        "ok": False,
        "error": code,
        "message": message,
        **details,
    }, ensure_ascii=False, default=str)

def validation_error_details(error: ValidationError) -> list[dict]:
    """JSON-safe форма ошибок: ctx может содержать ValueError и не сериализуется в JSONB."""
    return json.loads(error.json())


def validation_error_response(
    error: ValidationError,
    code: str = "invalid_response",
    message: str = "Исправь только ParserResponse по схеме; не повторяй исследование.",
) -> str:
    details = [{
        "parameter": ".".join(str(part) for part in item["loc"]) or "arguments",
        "problem": item["msg"],
        "received": repr(item.get("input"))[:500],
    } for item in validation_error_details(error)]
    return error_response(code, message, invalid_parameters=details)


@dataclass
class _RunState:
    limits: dict
    started: float
    budget: dict
    tool_calls: int = 0
    pending_tool_operations: dict[str, tuple[str, str]] = field(default_factory=dict)
    failed_tool_operations: dict[str, int] = field(default_factory=dict)
    notified_tool_operations: set[str] = field(default_factory=set)
    mutation_generation: int = 0
    pending_correction: str | None = None
    submitted_response: dict | None = None


def _check_limits(state: _RunState) -> None:
    check_agent_limits(state.budget, state.tool_calls, state.started, state.limits)


def _tool_payload(message: ToolMessage) -> dict:
    content = message.content if isinstance(message.content, str) else json.dumps(message.content, default=str)
    try:
        payload = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _guard_repeated_failure(state: _RunState, name: str, signature: str) -> None:
    """Повтор провала с теми же аргументами — коррективный сигнал модели.

    Убивать прогон вправе только повтор МУТИРУЮЩЕЙ операции: провал read-only
    инструмента — диагностические данные, а не отказ агента.
    """
    generation = state.failed_tool_operations.get(signature)
    if generation != state.mutation_generation:
        state.failed_tool_operations[signature] = state.mutation_generation
        state.notified_tool_operations.discard(signature)
        return
    if name in MUTATING_TOOLS and signature in state.notified_tool_operations:
        raise RuntimeError("repeated_failed_tool_operation")
    state.notified_tool_operations.add(signature)
    state.pending_correction = (
        f"Повторный вызов {name} с теми же аргументами снова завершился ошибкой. "
        "Измени аргументы, используй другой инструмент или зафиксируй ограничение через feedback."
    )


def _handle_tool_result(
    message: ToolMessage,
    state: _RunState,
    show_tools: bool,
    compact_tools: bool,
) -> None:
    operation = state.pending_tool_operations.pop(message.tool_call_id, None)
    payload = _tool_payload(message)
    failed = (
        getattr(message, "status", None) == "error"
        or payload.get("ok") is False
        or payload.get("error") is not None
    )
    if operation is not None:
        name, signature = operation
        if failed:
            _guard_repeated_failure(state, name, signature)
        else:
            state.failed_tool_operations.pop(signature, None)
            state.notified_tool_operations.discard(signature)
            if name in MUTATING_TOOLS:
                state.mutation_generation += 1
    if payload.get("submitted") is True and payload.get("response") is not None:
        # Форма собрана submit-ом: итоговый ответ пришёл из case, цикл завершён.
        state.submitted_response = payload["response"]
    if show_tools and not compact_tools:
        print(f"Tool result: {message.content}", flush=True)


def _handle_message(
    source: str,
    message,
    state: _RunState,
    trajectory: TrajectoryRecorder | None,
    show_tools: bool,
    compact_tools: bool,
    model_metrics: dict | None,
) -> None:
    if trajectory is not None:
        trajectory.record_message(source, message)
    record_model_metrics(state.budget, message)
    record_model_metrics(model_metrics, message)
    _check_limits(state)
    if isinstance(message, AIMessage):
        for call in message.tool_calls:
            state.tool_calls += 1
            state.pending_tool_operations[call["id"] or ""] = (call["name"], json.dumps({
                "name": call["name"],
                "args": call["args"],
            }, sort_keys=True, default=str))
            if show_tools:
                details = "" if compact_tools else f" {call['args']}"
                print(f"Tool: {call['name']}{details}", flush=True)
        _check_limits(state)
    elif isinstance(message, ToolMessage):
        _handle_tool_result(message, state, show_tools, compact_tools)


def _consume_stream(
    agent,
    messages: list[BaseMessage],
    state: _RunState,
    trajectory: TrajectoryRecorder | None,
    show_tools: bool,
    compact_tools: bool,
    model_metrics: dict | None,
) -> dict | None:
    final_state = None
    for chunk in agent.stream(
        {"messages": messages},
        stream_mode=["updates", "values", "custom"],
        version="v2",
    ):
        _check_limits(state)
        if chunk["type"] == "custom":
            if trajectory is not None:
                data = chunk["data"]
                if isinstance(data, dict) and data.get("kind") == "compaction":
                    trajectory.record("compaction", folded=data["folded"])
                else:
                    trajectory.record("trajectory_checkpoint", **data)
            continue
        if chunk["type"] == "values":
            final_state = chunk["data"]
            continue
        for source, update in chunk["data"].items():
            if source not in ("model", "tools"):
                continue
            if source == "model":
                messages = [update["messages"][-1]]
            else:
                # узел tools отдаёт по одному ToolMessage на каждый параллельный
                # вызов — учитывать обязаны все, иначе pending-операции утекают
                messages = list(update["messages"])
            for message in messages:
                _handle_message(
                    source,
                    message,
                    state,
                    trajectory,
                    show_tools,
                    compact_tools,
                    model_metrics,
                )
        if state.submitted_response is not None:
            # submit закрыл форму — дальнейшие шаги модели не нужны
            break
    return final_state


def _final_content(final_state: dict) -> str | None:
    for message in reversed(final_state["messages"]):
        if isinstance(message, AIMessage) and isinstance(message.content, str) and message.content:
            return message.content
    return None


def _validation_recovery(
    error: ValidationError,
    final_state: dict,
    raw: str,
    trajectory: TrajectoryRecorder | None,
    runner_feedback_ids: list[int],
) -> list[BaseMessage]:
    reported = feedback.runner_problem(
        agent="parser",
        category="invalid_response",
        message="Parser-агент вернул ParserResponse вне схемы.",
        recovery="Исправь только финальный ParserResponse без markdown и пояснений.",
        evidence=[raw],
        details={"validation_errors": validation_error_details(error)},
    )
    runner_feedback_ids.append(reported["id"])
    if trajectory is not None:
        trajectory.record("runner_feedback", category="invalid_response", feedback_id=reported["id"])
    messages = list(final_state["messages"])
    messages.append(HumanMessage(content=validation_error_response(error)))
    return messages


def _issue_recovery(
    issue: dict,
    final_state: dict,
    raw: str,
    trajectory: TrajectoryRecorder | None,
    runner_feedback_ids: list[int],
) -> list[BaseMessage]:
    reported = feedback.runner_problem(
        agent="parser",
        category=issue["error"],
        message=issue["message"],
        recovery=issue["recovery"],
        evidence=[raw],
        details=issue["details"],
    )
    runner_feedback_ids.append(reported["id"])
    if trajectory is not None:
        trajectory.record("runner_feedback", category=issue["error"], feedback_id=reported["id"])
    messages = list(final_state["messages"])
    messages.append(HumanMessage(content=error_response(
        issue["error"],
        issue["message"],
        recovery=issue["recovery"],
        details=issue["details"],
    )))
    return messages


def run_step(
    agent,
    history: list[BaseMessage],
    raw: str,
    show_response: bool = True,
    show_tools: bool = True,
    compact_tools: bool = False,
    model_metrics: dict | None = None,
    trajectory: TrajectoryRecorder | None = None,
) -> ParserResponse:
    if trajectory is not None:
        trajectory.record("step_start", raw=raw)
    messages = history
    runner_feedback_ids = []
    state = _RunState(limits=agent_limits(), started=time.monotonic(), budget=make_model_metrics())
    while True:
        _check_limits(state)
        if state.budget["model_calls"] >= state.limits["max_model_calls"]:
            raise RuntimeError("agent_model_call_limit")
        final_state = _consume_stream(
            agent, messages, state, trajectory, show_tools, compact_tools, model_metrics,
        )
        if state.submitted_response is not None:
            # форма собрана submit-ом: ответ уже прошёл раннер-гейт в инструменте
            response = ParserResponse.model_validate(state.submitted_response)
        else:
            if final_state is None:
                raise RuntimeError("Агент не вернул финальное состояние")
            if state.pending_correction is not None:
                messages = list(final_state["messages"])
                messages.append(HumanMessage(content=state.pending_correction))
                state.pending_correction = None
                continue
            try:
                response = ParserResponse.model_validate_json(unwrap_json_fence(_final_content(final_state) or ""))
            except ValidationError as error:
                messages = _validation_recovery(error, final_state, raw, trajectory, runner_feedback_ids)
                continue
            issue = check_response(response, raw)
            if issue:
                messages = _issue_recovery(issue, final_state, raw, trajectory, runner_feedback_ids)
                continue
        feedback.resolve_recovered(runner_feedback_ids, "ParserResponse прошёл Registry schema, execution и persistence checks.")
        if trajectory is not None:
            trajectory.record("response_accepted", response=response.model_dump(mode="json"))
        history.append(AIMessage(content=response.model_dump_json()))
        if show_response:
            print(f"Агент: {response.model_dump_json(indent=2)}")
        return response

def unwrap_json_fence(content: str) -> str:
    stripped = content.strip()
    blocks = list(re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.DOTALL | re.IGNORECASE))
    if blocks:
        return blocks[-1].group(1).strip()
    lines = stripped.splitlines()
    if len(lines) >= 2 and lines[0].strip().lower() in {"```", "```json"} and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return stripped
