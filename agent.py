import argparse
import json
import os
from pathlib import Path
import re

from dotenv import load_dotenv
from checkpoint import trajectory_checkpoint
import httpx2
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_deepseek import ChatDeepSeek
from pydantic import ValidationError

import feedback
import runtime
from prompts import (
    RESEARCH_BATCH_PROMPT,
    RESEARCH_BATCH_SYSTEM_PROMPT,
    RESEARCH_PROMPT,
    SYSTEM_PROMPT,
)
from schemas import ResearchBatch, ResearchBatchResponse, Response
import storage
from trajectory import TrajectoryRecorder
from tools import TOOLS, error_response, handle_tool_errors, validation_error_response
from validation import check_batch_response, check_response, resolve_response_parser


def make_model() -> ChatDeepSeek:
    load_dotenv()
    return ChatDeepSeek(
        model=os.getenv("PARSER_AI_MODEL", "gpt-jet"),
        base_url=os.getenv("PARSER_AI_BASE_URL", "https://api.neuraldeep.ru/v1"),
        api_key=os.getenv("PARSER_AI_API_KEY"),
        temperature=0,
        timeout=httpx2.Timeout(None),
        max_retries=5,
        streaming=True,
    )


def unwrap_json_fence(content: str) -> str:
    stripped = content.strip()
    lines = stripped.splitlines()
    if (
        len(lines) >= 2
        and lines[0].strip().lower() in {"```", "```json"}
        and lines[-1].strip() == "```"
    ):
        return "\n".join(lines[1:-1]).strip()
    return stripped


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


def run_step(
    agent,
    history: list[BaseMessage],
    raw: str,
    show_response: bool = True,
    show_tools: bool = True,
    compact_tools: bool = False,
    model_metrics: dict | None = None,
    trajectory: TrajectoryRecorder | None = None,
) -> Response:
    if trajectory is not None:
        trajectory.record("step_start", raw=raw)
    messages = history
    runner_feedback_ids = []
    while True:
        final_state = None
        for chunk in agent.stream(
            {"messages": messages},
            stream_mode=["updates", "values", "custom"],
            version="v2",
        ):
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
                record_model_metrics(model_metrics, message)
                if isinstance(message, AIMessage) and show_tools:
                    for call in message.tool_calls:
                        details = "" if compact_tools else f" {call['args']}"
                        print(f"Tool: {call['name']}{details}", flush=True)
                elif isinstance(message, ToolMessage) and show_tools and not compact_tools:
                    print(f"Tool result: {message.content}", flush=True)

        if final_state is None:
            raise RuntimeError("Агент не вернул финальное состояние")
        content = next(
            (
                message.content
                for message in reversed(final_state["messages"])
                if isinstance(message, AIMessage) and message.content
            ),
            None,
        )
        try:
            response = Response.model_validate_json(unwrap_json_fence(content or ""))
        except ValidationError as error:
            recovery = (
                "Не повторяй исследование и не вызывай инструменты. Исправь только финальный "
                "Response и верни полный JSON-объект без markdown и пояснений."
            )
            reported = feedback.runner_problem(
                agent="parser",
                category="invalid_response",
                message="Parser-агент вернул Response, не соответствующий схеме.",
                recovery=recovery,
                evidence=[raw],
                details={"validation_errors": error.errors()},
            )
            runner_feedback_ids.append(reported["id"])
            if trajectory is not None:
                trajectory.record(
                    "runner_feedback",
                    category="invalid_response",
                    feedback_id=reported["id"],
                    validation_errors=error.errors(),
                )
            messages = list(final_state["messages"])
            messages.append(HumanMessage(content=validation_error_response(
                error,
                recovery=recovery,
            )))
            continue
        response, problem = resolve_response_parser(response)
        if problem is None:
            problem = check_response(response, raw)
        if problem:
            reported = feedback.runner_problem(
                agent="parser",
                category=problem["error"],
                message=problem["message"],
                recovery=problem["recovery"],
                evidence=[raw],
                details=problem["details"],
            )
            runner_feedback_ids.append(reported["id"])
            if trajectory is not None:
                trajectory.record(
                    "runner_feedback",
                    category=problem["error"],
                    feedback_id=reported["id"],
                    details=problem["details"],
                )
            messages = list(final_state["messages"])
            messages.append(HumanMessage(content=error_response(
                problem["error"],
                problem["message"],
                recovery=problem["recovery"],
                details=problem["details"],
            )))
            continue
        feedback.resolve_recovered(
            runner_feedback_ids,
            "Финальный Response прошёл независимую проверку схемы, RAW и сохранения.",
        )
        if trajectory is not None:
            trajectory.record("response_accepted", response=response.model_dump(mode="json"))
        history.append(AIMessage(content=response.model_dump_json()))
        if show_response:
            print(f"Агент: {response.model_dump_json(indent=2)}")
        return response


def common_affix_lengths(left: str, right: str) -> tuple[int, int]:
    prefix = 0
    for left_char, right_char in zip(left, right):
        if left_char != right_char:
            break
        prefix += 1
    suffix = 0
    max_suffix = min(len(left), len(right)) - prefix
    while suffix < max_suffix and left[-1 - suffix] == right[-1 - suffix]:
        suffix += 1
    return prefix, suffix


def changed_span(value: str, prefix: int, suffix: int) -> str:
    end = len(value) - suffix if suffix else len(value)
    return value[prefix:end]


def stable_dispatch_mismatch(raw: str, family: dict) -> bool:
    observed = re.findall(r"%[A-Za-z]+-\d+-(\d+)", raw)
    if not observed:
        return False
    for rule in family["constraints"]:
        if rule.get("field") != "msg_id" or rule.get("equals") is None:
            continue
        expected = re.findall(r"\d+", str(rule["equals"]))
        if expected and expected[-1] not in observed:
            return True
    return False


def sibling_evidence_diff(raw: str, diagnosis: dict | None) -> dict | None:
    if os.getenv("PARSER_SIBLING_DIFF", "0").lower() not in {"1", "true", "yes"}:
        return None
    diagnosis = diagnosis or {}
    attempts = diagnosis.get("attempts", [])
    informative = diagnosis.get("depth", 0) > 0 or any(
        attempt.get("captures") or attempt.get("matched")
        for attempt in attempts
    )
    if not informative:
        return None
    bundle_id = diagnosis.get("bundle_id", "")
    if not bundle_id or "@" not in bundle_id:
        return None
    family_id, revision_text = bundle_id.rsplit("@", 1)
    try:
        revision = int(revision_text)
    except ValueError:
        return None
    saved = storage.get_family(family_id, revision)
    if not saved["ok"] or not saved["family"]["evidence"]:
        return None
    family = saved["family"]
    if stable_dispatch_mismatch(raw, family):
        return None
    try:
        raw_result = runtime.execute_family(family, raw)
    except Exception:
        return None
    ranked = []
    for evidence in dict.fromkeys(family["evidence"]):
        prefix, suffix = common_affix_lengths(raw, evidence)
        ranked.append((-(prefix + suffix), evidence, prefix, suffix))
    siblings = []
    for _, evidence, prefix, suffix in sorted(ranked)[:2]:
        try:
            evidence_result = runtime.execute_family(family, evidence)
        except Exception:
            continue
        raw_captures = raw_result["captures"].keys()
        evidence_captures = evidence_result["captures"].keys()
        siblings.append({
            "evidence": evidence,
            "common_prefix_length": prefix,
            "common_suffix_length": suffix,
            "raw_change": changed_span(raw, prefix, suffix),
            "evidence_change": changed_span(evidence, prefix, suffix),
            "missing_captures": sorted(evidence_captures - raw_captures),
            "additional_captures": sorted(raw_captures - evidence_captures),
        })
    if not siblings:
        return None
    return {"family_id": family_id, "revision": revision, "siblings": siblings}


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
) -> tuple[Response, int]:
    if trace_path is None:
        trace_path = Path(os.getenv("RESEARCH_DB", "research/log_research.db")).with_suffix(".traces.jsonl")
    trajectory = TrajectoryRecorder(trace_path, trace_context)
    prompt = RESEARCH_PROMPT.format(log=raw)
    sibling_diff = sibling_evidence_diff(raw, diagnosis)
    if diagnosis is not None:
        prompt += (
            "\n\nДетерминированная NodeDiagnosis для непокрытой RAW. Используй её для исследования "
            "только failed layer: parent captures, input_path/input_value, sibling attempts и "
            "matched/residual. Не переписывай опубликованные узлы, которые уже совпали.\n"
            + json.dumps(diagnosis, ensure_ascii=False)
        )
    if sibling_diff is not None:
        prompt += (
            "\n\nКомпактный diff против ближайших Evidence сохранённой Family. Общие affixes не повторяются: "
            "raw_change/evidence_change показывают только изменённые фрагменты, а missing/additional_captures — "
            "различия в их наборах. Сравни diff с failed layer и сначала проверь minimal revision существующей "
            "Family; одного lexical variation недостаточно для new_family. Не выполняй отдельные повторные "
            "executions старой Evidence только ради diff: новую RAW проверь execution, а старую Evidence передай "
            "в evaluate_candidate. Отдельный negative probe делай только для конкретной границы нового span.\n"
            + json.dumps(sibling_diff, ensure_ascii=False)
        )
    trajectory.record(
        "observation_start",
        raw=raw,
        prompt=prompt,
        diagnosis=diagnosis,
        sibling_diff=sibling_diff,
    )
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
        saved = storage.save_research(response.model_dump(mode="json"))
        trajectory.record("research_saved", research_id=saved["id"])
    except Exception as error:
        trajectory.record("trace_error", error=f"{type(error).__name__}: {error}")
        if trace_metrics is not None:
            trace_metrics.clear()
            trace_metrics.update(trajectory.summary())
        feedback.runner_problem(
            agent="parser",
            category="research_failed",
            message=f"Исследование parser-агента завершилось ошибкой: {type(error).__name__}: {error}",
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


def run_batch_step(
    agent,
    history: list[BaseMessage],
    batch: ResearchBatch,
    show_response: bool = True,
    show_tools: bool = True,
    compact_tools: bool = False,
    model_metrics: dict | None = None,
    trajectory: TrajectoryRecorder | None = None,
) -> ResearchBatchResponse:
    messages = history
    while True:
        final_state = None
        for chunk in agent.stream(
            {"messages": messages},
            stream_mode=["updates", "values", "custom"],
            version="v2",
        ):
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
                record_model_metrics(model_metrics, message)
                if isinstance(message, AIMessage) and show_tools:
                    for call in message.tool_calls:
                        details = "" if compact_tools else f" {call['args']}"
                        print(f"Tool: {call['name']}{details}", flush=True)
                elif isinstance(message, ToolMessage) and show_tools and not compact_tools:
                    print(f"Tool result: {message.content}", flush=True)

        if final_state is None:
            raise RuntimeError("Агент не вернул финальное состояние")
        content = next(
            (
                message.content
                for message in reversed(final_state["messages"])
                if isinstance(message, AIMessage) and message.content
            ),
            None,
        )
        try:
            response = ResearchBatchResponse.model_validate_json(unwrap_json_fence(content or ""))
        except ValidationError as error:
            messages = list(final_state["messages"])
            messages.append(HumanMessage(content=validation_error_response(
                error,
                recovery=(
                    "Не повторяй исследование и не вызывай инструменты. Исправь только финальный "
                    "ResearchBatchResponse и верни полный JSON-объект без markdown и пояснений."
                ),
            )))
            continue
        problem = check_batch_response(response, batch)
        if problem:
            messages = list(final_state["messages"])
            messages.append(HumanMessage(content=error_response(
                problem["error"],
                problem["message"],
                recovery=problem["recovery"],
                details=problem["details"],
            )))
            continue
        history.append(AIMessage(content=response.model_dump_json()))
        if show_response:
            print(f"Агент: {response.model_dump_json(indent=2)}")
        return response


def run_research_batch(
    agent,
    batch: ResearchBatch,
    show_response: bool = True,
    show_tools: bool = True,
    compact_tools: bool = False,
    model_metrics: dict | None = None,
) -> tuple[ResearchBatchResponse, list[int]]:
    response = run_batch_step(
        agent,
        [HumanMessage(content=RESEARCH_BATCH_PROMPT.format(batch=batch.model_dump_json()))],
        batch,
        show_response=show_response,
        show_tools=show_tools,
        compact_tools=compact_tools,
        model_metrics=model_metrics,
    )
    research_ids = []
    for group in response.groups:
        saved = storage.save_research(group.response.model_dump(mode="json"))
        research_ids.append(saved["id"])
        print(f"Research result saved: id={saved['id']} samples={group.sample_ids}")
    return response, research_ids


def make_agent():
    return create_agent(
        make_model(),
        tools=TOOLS,
        middleware=[handle_tool_errors, trajectory_checkpoint],
        system_prompt=SYSTEM_PROMPT + json.dumps(Response.model_json_schema(), ensure_ascii=False),
    )


def make_batch_agent():
    return create_agent(
        make_model(),
        tools=TOOLS,
        middleware=[handle_tool_errors, trajectory_checkpoint],
        system_prompt=RESEARCH_BATCH_SYSTEM_PROMPT + json.dumps(
            ResearchBatchResponse.model_json_schema(),
            ensure_ascii=False,
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Исследование одной RAW-строки лога.")
    parser.add_argument("raw", nargs="?", help="RAW-строка; без аргумента запускается диалог.")
    args = parser.parse_args()

    agent = make_agent()
    if args.raw is not None:
        run_observation(agent, args.raw)

    print("\nДиалог начат. Каждая строка — независимое наблюдение. /exit — выход.")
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
