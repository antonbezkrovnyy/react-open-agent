"""Require docstrings and Field descriptions for every taxonomy domain model."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.checks import main_domain_docs  # noqa: E402
from taxonomy_agent.domain.mp import artifact as mp_artifact  # noqa: E402
from taxonomy_agent.domain.mp import siem as mp_siem  # noqa: E402
from taxonomy_agent.domain.models import (  # noqa: E402
    analysis,
    case,
    dream,
    errors,
    factory,
    factory_event,
    factory_projection,
    factory_research,
    mapping,
    requirements,
    response,
    search,
    taxonomy,
    tool_results,
)


if __name__ == "__main__":
    modules = (
        taxonomy,
        mapping,
        mp_siem,
        search,
        errors,
        analysis,
        case,
        dream,
        factory,
        factory_event,
        factory_projection,
        factory_research,
        mp_artifact,
        requirements,
        response,
        tool_results,
    )
    sys.exit(main_domain_docs(modules, set()))
