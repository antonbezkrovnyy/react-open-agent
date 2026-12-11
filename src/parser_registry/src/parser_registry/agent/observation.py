import json
import os
from pathlib import Path

from langchain_core.messages import HumanMessage

from parser_registry.domain.models import ParserResponse
from parser_registry.services import feedback
from parser_registry.services.runtime import save_research
from .trajectory import TrajectoryRecorder

from .loop import run_step
from .prompts import PROMPT_VERSION, REGISTRY_RESEARCH_PROMPT, prompt_hash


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
        diagnosis=diagnosis,
        guidance=guidance,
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
        saved = save_research(response)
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
    finally:
        trajectory.close()
    if trace_metrics is not None:
        trace_metrics.clear()
        trace_metrics.update(trajectory.summary())
    print(f"Research result saved: id={saved['id']}")
    print(f"Trace saved: id={trajectory.trace_id} path={trace_path}")
    return response, saved["id"]
