from datetime import datetime, timezone
from pathlib import Path

from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver

from normalization_agent.agent.middleware import NormalizationMetricsMiddleware, handle_normalization_tool_errors
from normalization_agent.agent.modes import TargetMode
from normalization_agent.agent.prompts import PROMPT_VERSION, prompt_hash, system_prompt
from normalization_agent.services.workbench import normalization_work
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.domain.models.transformations import SemanticCapability
from normalization_agent.agent.model import make_model
from agent_core.trajectory import TrajectoryRecorder
from parser_agent.domain import RegistrySnapshot


NORMALIZATION_AGENT_RECURSION_LIMIT = 200


def _make_agent(model, **kwargs):
    """Прод-сборка агента: InMemorySaver нужен НЕ для возобновления, а для
    читаемости kill-а: после GraphRecursionError partial-история достаётся из
    checkpointer (иначе трасса прогона остаётся слепой)."""
    return create_agent(model, checkpointer=InMemorySaver(), **kwargs)


def suggest(
    message: str,
    raw: str,
    parser_id: str,
    work: dict,
    parser_snapshot: RegistrySnapshot | None = None,
    normalization_snapshot: NormalizationSnapshot | None = None,
    context: dict | None = None,
    allow_save: bool = False,
    allow_publish: bool = False,
    case_id: str | None = None,
    trajectory_path: str | Path | None = None,
    trajectory: TrajectoryRecorder | None = None,
    trace_context: dict | None = None,
    checkpoint_interval: int = 10,
    target_mode: TargetMode = "native",
    mp_formula: str | None = None,
    mp_task: str | None = None,
    required_capabilities: list[SemanticCapability] | None = None,
) -> dict:
    from normalization_agent.agent.loop import run_suggest
    assembled_prompt = system_prompt(target_mode)
    # трасса — источник решений (урок фазы 4 парсера): prompt-хэш в трассу, чтобы прогон воспроизводился
    if trajectory is None and trajectory_path is not None:
        trajectory = TrajectoryRecorder(Path(trajectory_path), context={
            "agent": "normalization",
            "task": message,
            "parser_id": parser_id,
            "case_id": case_id,
            "target_mode": target_mode,
            "prompt_version": PROMPT_VERSION,
            "system_prompt_hash": prompt_hash(assembled_prompt),
            **(trace_context or {}),
        })
    try:
        observation_context = dict(context or {})
        if observation_context.get("reference_time") is None:
            observation_context["reference_time"] = datetime.now(timezone.utc).isoformat()
        result = run_suggest(
            message,
            raw,
            parser_id,
            work,
            parser_snapshot=parser_snapshot,
            normalization_snapshot=normalization_snapshot,
            context=observation_context,
            allow_save=allow_save,
            allow_publish=allow_publish,
            case_id=case_id,
            agent_factory=_make_agent,
            model_factory=make_model,
            recursion_limit=NORMALIZATION_AGENT_RECURSION_LIMIT,
            system_prompt=assembled_prompt,
            checkpoint_interval=checkpoint_interval,
            trajectory=trajectory,
            target_mode=target_mode,
            mp_formula=mp_formula,
            mp_task=mp_task,
            required_capabilities=required_capabilities,
        )
        if trajectory is not None:
            result["trace"] = trajectory.summary()
        return result
    finally:
        if trajectory is not None:
            trajectory.record("trace_summary", **trajectory.summary())
            trajectory.close()


__all__ = [
    "suggest",
    "normalization_work",
    "NORMALIZATION_AGENT_RECURSION_LIMIT",
    "NormalizationMetricsMiddleware",
    "PROMPT_VERSION",
    "handle_normalization_tool_errors",
    "system_prompt",
]
