from langchain.agents import create_agent

from normalization_agent.agent.middleware import NormalizationMetricsMiddleware, handle_normalization_tool_errors
from normalization_agent.agent.prompts import PROMPT_VERSION, system_prompt
from normalization_agent.services.workbench import normalization_work
from normalization_agent.domain.models.registry import NormalizationSnapshot
from parser_agent.agent.model import make_model
from parser_agent.domain import RegistrySnapshot


NORMALIZATION_AGENT_RECURSION_LIMIT = 100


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
) -> dict:
    from normalization_agent.agent.loop import run_suggest
    return run_suggest(
        message,
        raw,
        parser_id,
        work,
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
        context=context,
        allow_save=allow_save,
        allow_publish=allow_publish,
        case_id=case_id,
        agent_factory=create_agent,
        model_factory=make_model,
        recursion_limit=NORMALIZATION_AGENT_RECURSION_LIMIT,
        system_prompt=system_prompt(),
    )


__all__ = [
    "suggest",
    "normalization_work",
    "NORMALIZATION_AGENT_RECURSION_LIMIT",
    "NormalizationMetricsMiddleware",
    "PROMPT_VERSION",
    "handle_normalization_tool_errors",
    "system_prompt",
]
