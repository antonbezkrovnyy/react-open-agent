"""Low-level bounded MP research loop; public controller lives in services.authoring."""

from taxonomy_agent.agent.loop import run_suggest
from taxonomy_agent.agent.model import make_model


TAXONOMY_AGENT_RECURSION_LIMIT = 400


__all__ = ["TAXONOMY_AGENT_RECURSION_LIMIT", "make_model", "run_suggest"]
