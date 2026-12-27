"""XP-only observation authoring; no Native Registry draft, release or research save."""

from collections.abc import Callable
from pathlib import Path

from langchain_core.messages import HumanMessage

from parser_agent.config import Settings
from parser_agent.domain.mp.response import MpParserResponse
from parser_agent.services import feedback
from parser_agent.services.mp import cases as mp_cases
from parser_agent.services.runtime import runtime
from parser_agent.services.observation_traces import durable_trajectory as TrajectoryRecorder

from .loop import run_step
from .prompts import PROMPT_VERSION, observation_prompt, prompt_hash


def run_mp_observation(
    agent,
    raw: str,
    *,
    show_response: bool = True,
    show_tools: bool = True,
    compact_tools: bool = False,
    model_metrics: dict | None = None,
    trace_path: Path | None = None,
    trace_context: dict | None = None,
    trace_metrics: dict | None = None,
    guidance: str | None = None,
    case_started: Callable[[dict], None] | None = None,
    mp_formula: str | None = None,
    mp_task: str | None = None,
) -> tuple[MpParserResponse, str]:
    case = runtime.start_case(raw, base_release=0)
    if mp_formula is not None:
        attached = mp_cases.fill_form(case["case_id"], mp_formula=mp_formula)
        assert attached["ok"], attached
    if case_started is not None:
        case_started(case)
    if trace_path is None:
        trace_path = Path(Settings.from_env(require_database=False).trace_path)
    trajectory_context = {"case_id": case["case_id"], **(trace_context or {})}
    trace_start_offset = trace_path.stat().st_size if trace_path.exists() else 0
    trajectory = TrajectoryRecorder(trace_path, trajectory_context, {
        "case_id": case["case_id"],
        "runtime_run_id": trajectory_context.get("runtime_run_id"),
    })
    prompt = observation_prompt(
        raw,
        case["case_id"],
        target_mode="mp",
        mp_formula=mp_formula,
        mp_task=mp_task,
    )
    if guidance is not None:
        prompt += "\n\nДополнительная typed задача; выполни её только через XP formula и official replay.\n" + guidance
    trajectory.record(
        "observation_start",
        raw=raw,
        prompt=prompt,
        prompt_version=PROMPT_VERSION,
        prompt_sha256=prompt_hash(prompt),
        system_prompt_sha256=getattr(agent, "system_prompt_sha256", None),
        target_mode="mp",
        guidance=guidance,
    )
    trace_status = "failed"
    try:
        response = run_step(
            agent,
            [HumanMessage(content=prompt)],
            raw,
            case["case_id"],
            show_response=show_response,
            show_tools=show_tools,
            compact_tools=compact_tools,
            model_metrics=model_metrics,
            trajectory=trajectory,
            response_type=MpParserResponse,
        )
        if not runtime.case_was_submitted(case["case_id"], response):
            raise RuntimeError("case_submit_required")
        trajectory.record("case_submitted", case_id=case["case_id"], formula_sha256=response.formula_sha256)
        trace_status = "succeeded"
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
    finally:
        trajectory.close()
        runtime.persist_observation_trace(
            trace_id=trajectory.trace_id,
            case_id=case["case_id"],
            status=trace_status,
            path=trace_path,
            start_offset=trace_start_offset,
        )
    if trace_metrics is not None:
        trace_metrics.clear()
        trace_metrics.update(trajectory.summary())
    print(f"XP case submitted: id={case['case_id']}")
    print(f"Trace saved: id={trajectory.trace_id} path={trace_path}")
    return response, case["case_id"]
