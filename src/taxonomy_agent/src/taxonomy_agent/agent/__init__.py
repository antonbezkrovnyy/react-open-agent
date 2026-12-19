"""Public LLM taxonomy research entrypoint."""

from collections.abc import Callable
from typing import Any

from langchain.agents import create_agent

from taxonomy_agent.agent.loop import run_suggest
from taxonomy_agent.agent.modes import TargetMode
from taxonomy_agent.agent.model import make_model
from taxonomy_agent.services.runtime import TaxonomyService


def suggest(
    service: TaxonomyService,
    parser_id: str,
    raw: str,
    task: str = "Create or validate the MP SIEM mapping for this normalized event.",
    *,
    target_mode: TargetMode = "native",
    mp_formula: str | None = None,
    mp_task: str | None = None,
    **kwargs,
) -> dict:
    """Run the default LangChain agent while preserving injectable test factories."""
    agent_factory: Callable[..., Any] = kwargs.pop("agent_factory", create_agent)
    model_factory: Callable[[], Any] = kwargs.pop("model_factory", make_model)
    return run_suggest(
        service,
        parser_id,
        raw,
        task,
        agent_factory=agent_factory,
        model_factory=model_factory,
        target_mode=target_mode,
        mp_formula=mp_formula,
        mp_task=mp_task,
        **kwargs,
    )


__all__ = ["make_model", "run_suggest", "suggest"]
