import argparse
import json
import os
from pathlib import Path
import re
import time

from dotenv import load_dotenv
from checkpoint import trajectory_checkpoint
import httpx2
from langchain.agents import create_agent
from langchain.agents.middleware import wrap_tool_call
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_deepseek import ChatDeepSeek
from pydantic import ValidationError

import registry_storage
from registry_prompts import REGISTRY_RESEARCH_PROMPT, REGISTRY_SYSTEM_PROMPT
from registry_tools import REGISTRY_TOOLS
import feedback
from registry_schemas import ParserResponse
from trajectory import TrajectoryRecorder
from validation import check_response


def positive_limit(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


def make_model() -> ChatDeepSeek:
    load_dotenv()
    timeout = float(os.getenv("PARSER_AI_TIMEOUT_SECONDS", "120"))
    if timeout <= 0:
        raise ValueError("PARSER_AI_TIMEOUT_SECONDS must be positive")
    return ChatDeepSeek(
        model=os.getenv("PARSER_AI_MODEL", "gpt-jet"),
        base_url=os.getenv("PARSER_AI_BASE_URL", "https://api.neuraldeep.ru/v1"),
        api_key=os.getenv("PARSER_AI_API_KEY"),
        temperature=0,
        timeout=httpx2.Timeout(timeout),
        max_retries=5,
        streaming=True,
    )


def make_model_metrics() -> dict:
    return {
        "model_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "token_usage_status": "unavailable",
    }


def record_model_metrics(metrics: dict | None, message: BaseMessage) -> None:
    if metrics is None or not isinstance(message, AIMessage):
        return
    metrics["model_calls"] += 1
    usage = message.usage_metadata or {}
    if not usage:
        return
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        value = usage.get(key)
        if isinstance(value, int):
            metrics[key] += value
    metrics["token_usage_status"] = "available" if usage.get("total_tokens") is not None else "partial"


def error_response(code: str, message: str, **details) -> str:
    return json.dumps({
        "ok": False,
        "error": code,
        "message": message,
        **details,
    }, ensure_ascii=False, default=str)


def validation_error_response(error: ValidationError) -> str:
    details = [{
        "parameter": ".".join(str(part) for part in item["loc"]) or "arguments",
        "problem": item["msg"],
        "received": repr(item.get("input"))[:500],
    } for item in error.errors()]
    return error_response(
        "invalid_response",
        "Исправь только ParserResponse по схеме; не повторяй исследование.",
        invalid_parameters=details,
    )


def agent_limits() -> dict:
    return {
        "max_model_calls": positive_limit("PARSER_AGENT_MAX_MODEL_CALLS", 40),
        "max_tool_calls": positive_limit("PARSER_AGENT_MAX_TOOL_CALLS", 80),
        "deadline_seconds": positive_limit("PARSER_AGENT_DEADLINE_SECONDS", 600),
    }


def check_agent_limits(budget_metrics: dict, tool_calls: int, started: float, limits: dict) -> None:
    if budget_metrics["model_calls"] > limits["max_model_calls"]:
        raise RuntimeError("agent_model_call_limit")
    if tool_calls > limits["max_tool_calls"]:
        raise RuntimeError("agent_tool_call_limit")
    if time.monotonic() - started > limits["deadline_seconds"]:
        raise RuntimeError("agent_deadline_exceeded")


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
                details={"validation_errors": error.errors()},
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


def run_observation(
    agent,
    raw: str,
    show_response: bool = True,
    show_tools: bool = True,
    compact_tools: bool = False,
    model_metrics: dict | None = None,
    diagnosis: dict | None = None,
    trace_path: Path | None = None,
    trace_context: dict | None = None,
    trace_metrics: dict | None = None,
) -> tuple[ParserResponse, int]:
    if trace_path is None:
        trace_path = Path(os.getenv("PARSER_TRACE_PATH", "research/bricks.traces.jsonl"))
    trajectory = TrajectoryRecorder(trace_path, trace_context)
    prompt = REGISTRY_RESEARCH_PROMPT.replace("{log}", raw)
    if diagnosis is not None:
        prompt += (
            "\n\nДетерминированная diagnosis для непокрытой RAW. Изменяй только failed layer "
            "или недостающий кирпичик, не переписывай совпавшие части.\n"
            + json.dumps(diagnosis, ensure_ascii=False)
        )
    trajectory.record("observation_start", raw=raw, prompt=prompt, diagnosis=diagnosis)
    try:
        response = run_step(
            agent,
            [HumanMessage(content=prompt)],
            raw,
            show_response=show_response,
            show_tools=show_tools,
            compact_tools=compact_tools,
            model_metrics=model_metrics,
            trajectory=trajectory,
        )
        saved = registry_storage.save_research(response)
        trajectory.record("research_saved", research_id=saved["id"])
    except Exception as error:
        trajectory.record("trace_error", error=f"{type(error).__name__}: {error}")
        if trace_metrics is not None:
            trace_metrics.clear()
            trace_metrics.update(trajectory.summary())
        feedback.runner_problem(
            agent="parser",
            category="research_failed",
            message=f"Исследование завершилось ошибкой: {type(error).__name__}: {error}",
            evidence=[raw],
            details={"exception_type": type(error).__name__},
        )
        raise
    if trace_metrics is not None:
        trace_metrics.clear()
        trace_metrics.update(trajectory.summary())
    print(f"Research result saved: id={saved['id']}")
    print(f"Trace saved: id={trajectory.trace_id} path={trace_path}")
    return response, saved["id"]


def make_agent():
    return create_agent(
        make_model(),
        tools=REGISTRY_TOOLS,
        middleware=[handle_tool_errors, trajectory_checkpoint],
        system_prompt=REGISTRY_SYSTEM_PROMPT + json.dumps(ParserResponse.model_json_schema(), ensure_ascii=False),
    )


@wrap_tool_call
def handle_tool_errors(request, handler):
    from langchain.messages import ToolMessage
    try:
        return handler(request)
    except ValidationError as error:
        content = validation_error_response(error)
    except Exception as error:
        content = error_response(
            "tool_execution_failed",
            f"Инструмент не выполнен: {type(error).__name__}: {error}",
        )
    return ToolMessage(
        content=content,
        tool_call_id=request.tool_call["id"],
        name=request.tool_call["name"],
        status="error",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Registry-native parser agent 1.0.0")
    parser.add_argument("raw", nargs="?", help="RAW-строка; без аргумента запускается диалог.")
    args = parser.parse_args()
    agent = make_agent()
    if args.raw is not None:
        run_observation(agent, args.raw)
        return
    print("\nRegistry parser 1.0.0. Каждая строка — независимое наблюдение. /exit — выход.")
    while True:
        try:
            raw = input("\nRAW: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if raw == "/exit":
            break
        if raw:
            run_observation(agent, raw)


if __name__ == "__main__":
    main()
