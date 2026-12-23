from collections.abc import Callable
import json
from pathlib import Path

from langchain_core.messages import HumanMessage

from parser_agent.config import Settings
from parser_agent.domain.models import ParserResponse
from parser_agent.services import feedback
from parser_agent.services import runtime
from parser_agent.services.observation_traces import durable_trajectory as TrajectoryRecorder

from .loop import run_step
from .modes import StandaloneTargetMode, standalone_target_mode, validate_mp_arguments
from .prompts import PROMPT_VERSION, observation_prompt, prompt_hash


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
    guidance: str | None = None,
    case_started: Callable[[dict], None] | None = None,
    coordinated: bool = False,
    mp_formula: str | None = None,
    mp_task: str | None = None,
    target_mode: StandaloneTargetMode | None = None,
    _workflow_mode: bool = False,
) -> tuple[ParserResponse, int]:
    if _workflow_mode:
        selected_mode = "coordinated"
    else:
        if coordinated:
            raise ValueError("invalid_tool_arguments")
        selected_mode = standalone_target_mode(target_mode)
    validate_mp_arguments(selected_mode, mp_formula=mp_formula, mp_task=mp_task)
    if trace_path is None:
        trace_path = Path(Settings.from_env(require_database=False).trace_path)
    case = runtime.start_case(raw)
    if selected_mode == "coordinated":
        marked = runtime.fill_case(case["case_id"], coordinated=True)
        assert marked["ok"], marked
    if mp_formula is not None:
        attached = runtime.fill_case(case["case_id"], mp_formula=mp_formula)
        assert attached["ok"], attached
    if case_started is not None:
        case_started(case)
    trajectory_context = {"case_id": case["case_id"], **(trace_context or {})}
    trace_start_offset = trace_path.stat().st_size if trace_path.exists() else 0
    trajectory = TrajectoryRecorder(trace_path, trajectory_context, {
        "case_id": case["case_id"],
        "runtime_run_id": trajectory_context.get("runtime_run_id"),
    })
    prompt = observation_prompt(
        raw,
        case["case_id"],
        target_mode=selected_mode,
        mp_formula=mp_formula,
        mp_task=mp_task,
    )
    if diagnosis is not None:
        prompt += (
            "\n\nДетерминированная diagnosis для непокрытой RAW. Изменяй только failed layer "
            "или недостающий кирпичик, не переписывай совпавшие части.\n"
            + json.dumps(diagnosis, ensure_ascii=False)
        )
    if guidance is not None:
        prompt += (
            "\n\nДополнительная typed задача Dream. Выполни её через минимальный draft; "
            "не завершай reuse, пока требование не выполнено.\n"
            + guidance
        )
    trajectory.record(
        "observation_start",
        raw=raw,
        prompt=prompt,
        prompt_version=PROMPT_VERSION,
        prompt_sha256=prompt_hash(prompt),
        system_prompt_sha256=getattr(agent, "system_prompt_sha256", None),
        target_mode=selected_mode,
        diagnosis=diagnosis,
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
        )
        if not runtime.case_was_submitted(case["case_id"], response):
            raise RuntimeError("case_submit_required")
        saved = runtime.save_research(response)
        runtime.attach_case_research(case["case_id"], saved["id"])
        trajectory.record("case_submitted", case_id=case["case_id"], research_id=saved["id"])
        trajectory.record("research_saved", research_id=saved["id"])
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
    print(f"Research result saved: id={saved['id']}")
    print(f"Trace saved: id={trajectory.trace_id} path={trace_path}")
    return response, saved["id"]


def run_coordinated_observation(agent, raw: str, **kwargs) -> tuple[ParserResponse, int]:
    """Controller-only integration seam; standalone callers use run_observation(native|mp)."""
    if {"target_mode", "coordinated", "_workflow_mode"} & set(kwargs):
        raise ValueError("invalid_tool_arguments")
    return run_observation(agent, raw, coordinated=True, _workflow_mode=True, **kwargs)
