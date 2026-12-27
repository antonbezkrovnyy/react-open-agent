from dataclasses import dataclass, field
import json
import time
from typing import Any, cast

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from pydantic import ValidationError

from parser_agent.domain.models import ParserResponse
from parser_agent.domain.mp.response import MpParserResponse
from parser_agent.services import feedback
from .tools import MUTATING_TOOLS, bind_observation_case
from agent_core.limits import AgentLimits, AgentMetrics
from agent_core.loop import RunState, handle_tool_result, register_tool_call
from agent_core.prompting import completion_recovery, unwrap_json_fence as unwrap_json_fence  # ре-экспорт для entrypoints/dream
from agent_core.trajectory import TrajectoryRecorder

from .limits import agent_limits, check_agent_limits
from .metrics import make_model_metrics, record_model_metrics


def error_response(code: str, message: str, **details) -> str:
    return completion_recovery(code, message, **details)

def validation_error_details(error: ValidationError) -> list[dict]:
    """JSON-safe форма ошибок: ctx может содержать ValueError и не сериализуется в JSONB."""
    return json.loads(error.json())


def validation_error_response(
    error: ValidationError,
    code: str = "invalid_response",
    message: str = "Исправь только ParserResponse по схеме; не повторяй исследование.",
) -> str:
    details = []
    for item in validation_error_details(error):
        detail = {
            "parameter": ".".join(str(part) for part in item["loc"]) or "arguments",
            "problem": item["msg"],
            "received": repr(item.get("input"))[:500],
        }
        if "parser_id_family_mismatch" in item["msg"]:
            detail["valid_example"] = {
                "parser_id": "vendor.product.message.variant",
                "family": "vendor.product.message",
            }
        details.append(detail)
    return error_response(code, message, invalid_parameters=details)


@dataclass
class _RunState(RunState):
    limits: dict[str, Any] = field(default_factory=dict)
    started: float = 0.0
    budget: dict[str, Any] = field(default_factory=dict)
    case_id: str = ""
    submitted_response: dict | None = None
    failed_validation: tuple[str, str] | None = None
    failed_validation_count: int = 0
    model_feedback_ids: list[int] = field(default_factory=list)


def _check_limits(state: _RunState) -> None:
    check_agent_limits(
        cast(AgentMetrics, state.budget),
        state.tool_calls,
        state.started,
        cast(AgentLimits, state.limits),
    )


def _handle_tool_result(
    message: ToolMessage,
    state: _RunState,
    show_tools: bool,
    compact_tools: bool,
) -> None:
    outcome = handle_tool_result(
        message,
        state,
        MUTATING_TOOLS,
        lambda name: (
            f"Повторный вызов {name} с теми же аргументами снова завершился ошибкой. "
            "Измени аргументы, используй другой инструмент или зафиксируй ограничение через feedback."
        ),
    )
    payload = outcome.payload
    if not outcome.failed and outcome.operation_name in {"save_draft", "remove_components"}:
        draft_id = payload.get("draft_id")
        if draft_id and (state.failed_validation is None or draft_id != state.failed_validation[0]):
            state.failed_validation = None
            state.failed_validation_count = 0
    if outcome.operation_name == "validate_draft":
        if payload.get("ok") is True:
            state.failed_validation = None
            state.failed_validation_count = 0
        elif payload.get("draft_id"):
            arguments = json.loads(outcome.operation[1])["args"] if outcome.operation is not None else {}
            signature = (payload["draft_id"], arguments.get("scope", "release"))
            if signature == state.failed_validation:
                state.failed_validation_count += 1
            else:
                state.failed_validation = signature
                state.failed_validation_count = 1
            if state.failed_validation_count >= 2:
                state.pending_correction = error_response(
                    "draft_validation_no_progress",
                    "Этот draft и scope уже дали failed validation. Не повторяй validate_draft или no-op save_draft: "
                    "сначала измени failing component по issues и получи новый draft_id.",
                    draft_id=payload["draft_id"],
                    scope=signature[1],
                    issues=[{
                        key: issue.get(key)
                        for key in ("kind", "name", "parser_id", "error")
                    } for issue in payload.get("issues", [])[:10]],
                )
    if not outcome.failed and outcome.operation_name == "feedback" and payload.get("id") is not None:
        arguments = json.loads(outcome.operation[1])["args"] if outcome.operation is not None else {}
        if arguments.get("action") == "report":
            state.model_feedback_ids.append(payload["id"])
    if payload.get("submitted") is True and payload.get("response") is not None:
        if outcome.operation_name == "submit" and payload.get("case_id") == state.case_id:
            # Только submit текущего case может завершить наблюдение.
            state.submitted_response = payload["response"]
        else:
            state.pending_correction = error_response(
                "case_scope_mismatch",
                "Submit не относится к текущему наблюдению.",
                expected_case_id=state.case_id,
            )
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
            register_tool_call(call, state)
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


def _resolve_model_feedback(response: ParserResponse | MpParserResponse, state: _RunState) -> None:
    """Close only feedback reported by this case after a proven non-unknown submit."""
    if response.decision != "unknown":
        feedback.resolve_recovered(
            state.model_feedback_ids,
            "Submit текущего case прошёл все Registry checks.",
        )


def run_step(
    agent,
    history: list[BaseMessage],
    raw: str,
    case_id: str,
    show_response: bool = True,
    show_tools: bool = True,
    compact_tools: bool = False,
    model_metrics: dict | None = None,
    trajectory: TrajectoryRecorder | None = None,
    response_type: type[ParserResponse] | type[MpParserResponse] = ParserResponse,
) -> Any:
    if trajectory is not None:
        trajectory.record("step_start", raw=raw, case_id=case_id)
    messages = history
    runner_feedback_ids = []
    state = _RunState(
        limits=agent_limits(),
        started=time.monotonic(),
        budget=make_model_metrics(),
        case_id=case_id,
    )
    with bind_observation_case(case_id):
        while True:
            _check_limits(state)
            if state.budget["model_calls"] >= state.limits["max_model_calls"]:
                raise RuntimeError("agent_model_call_limit")
            final_state = _consume_stream(
                agent, messages, state, trajectory, show_tools, compact_tools, model_metrics,
            )
            if state.submitted_response is not None:
                # Форма собрана submit-ом: ответ уже прошёл гейт в инструменте.
                response = response_type.model_validate(state.submitted_response)
            else:
                if final_state is None:
                    raise RuntimeError("Агент не вернул финальное состояние")
                if state.pending_correction is not None:
                    messages = list(final_state["messages"])
                    messages.append(HumanMessage(content=state.pending_correction))
                    state.pending_correction = None
                    continue
                issue = {
                    "error": "case_submit_required",
                    "message": "Текстовый финальный ответ не принимается: наблюдение завершается только submit текущего case.",
                    "recovery": f"Заполни форму и вызови submit(case_id='{case_id}').",
                    "details": {"case_id": case_id},
                }
                messages = _issue_recovery(issue, final_state, raw, trajectory, runner_feedback_ids)
                continue
            feedback.resolve_recovered(runner_feedback_ids, "Submit текущего case прошёл все Registry checks.")
            _resolve_model_feedback(response, state)
            if trajectory is not None:
                trajectory.record("response_accepted", case_id=case_id, response=response.model_dump(mode="json"))
            history.append(AIMessage(content=response.model_dump_json()))
            if show_response:
                print(f"Агент: {response.model_dump_json(indent=2)}")
            return response


