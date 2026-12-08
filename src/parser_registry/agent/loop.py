import json
import re
import time

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from pydantic import ValidationError

from parser_registry.domain.models import ParserResponse
from parser_registry.services import feedback
from .trajectory import TrajectoryRecorder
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


def validation_error_response(error: ValidationError) -> str:
    details = [{
        "parameter": ".".join(str(part) for part in item["loc"]) or "arguments",
        "problem": item["msg"],
        "received": repr(item.get("input"))[:500],
    } for item in validation_error_details(error)]
    return error_response(
        "invalid_response",
        "Исправь только ParserResponse по схеме; не повторяй исследование.",
        invalid_parameters=details,
    )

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
    limits = agent_limits()
    started = time.monotonic()
    budget_metrics = make_model_metrics()
    tool_calls = 0
    pending_tool_operations = {}
    failed_tool_operations = set()
    while True:
        check_agent_limits(budget_metrics, tool_calls, started, limits)
        if budget_metrics["model_calls"] >= limits["max_model_calls"]:
            raise RuntimeError("agent_model_call_limit")
        final_state = None
        for chunk in agent.stream(
            {"messages": messages},
            stream_mode=["updates", "values", "custom"],
            version="v2",
        ):
            check_agent_limits(budget_metrics, tool_calls, started, limits)
            if chunk["type"] == "custom":
                if trajectory is not None:
                    trajectory.record("trajectory_checkpoint", **chunk["data"])
                continue
            if chunk["type"] == "values":
                final_state = chunk["data"]
                continue
            for source, update in chunk["data"].items():
                if source not in ("model", "tools"):
                    continue
                message = update["messages"][-1]
                if trajectory is not None:
                    trajectory.record_message(source, message)
                record_model_metrics(budget_metrics, message)
                record_model_metrics(model_metrics, message)
                check_agent_limits(budget_metrics, tool_calls, started, limits)
                if isinstance(message, AIMessage):
                    for call in message.tool_calls:
                        tool_calls += 1
                        pending_tool_operations[call["id"]] = json.dumps({
                            "name": call["name"],
                            "args": call["args"],
                        }, sort_keys=True, default=str)
                        if show_tools:
                            details = "" if compact_tools else f" {call['args']}"
                            print(f"Tool: {call['name']}{details}", flush=True)
                    check_agent_limits(budget_metrics, tool_calls, started, limits)
                elif isinstance(message, ToolMessage):
                    signature = pending_tool_operations.pop(message.tool_call_id, None)
                    try:
                        payload = json.loads(message.content)
                    except (TypeError, json.JSONDecodeError):
                        payload = {}
                    if not isinstance(payload, dict):
                        payload = {}
                    failed = (
                        getattr(message, "status", None) == "error"
                        or payload.get("ok") is False
                        or payload.get("error") is not None
                    )
                    if failed and signature is not None:
                        if signature in failed_tool_operations:
                            raise RuntimeError("repeated_failed_tool_operation")
                        failed_tool_operations.add(signature)
                    if show_tools and not compact_tools:
                        print(f"Tool result: {message.content}", flush=True)
        if final_state is None:
            raise RuntimeError("Агент не вернул финальное состояние")
        content = next((
            message.content
            for message in reversed(final_state["messages"])
            if isinstance(message, AIMessage) and message.content
        ), None)
        try:
            response = ParserResponse.model_validate_json(unwrap_json_fence(content or ""))
        except ValidationError as error:
            recovery = "Исправь только финальный ParserResponse без markdown и пояснений."
            reported = feedback.runner_problem(
                agent="parser",
                category="invalid_response",
                message="Parser-агент вернул ParserResponse вне схемы.",
                recovery=recovery,
                evidence=[raw],
                details={"validation_errors": validation_error_details(error)},
            )
            runner_feedback_ids.append(reported["id"])
            if trajectory is not None:
                trajectory.record("runner_feedback", category="invalid_response", feedback_id=reported["id"])
            messages = list(final_state["messages"])
            messages.append(HumanMessage(content=validation_error_response(error)))
            continue
        issue = check_response(response, raw)
        if issue:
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
