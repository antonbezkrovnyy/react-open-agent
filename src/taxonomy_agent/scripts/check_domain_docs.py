"""Require docstrings and Field descriptions for every taxonomy domain model."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.checks import main_domain_docs  # noqa: E402
from taxonomy_agent.domain.models import coordinated, errors, mapping, mp_siem, search, taxonomy  # noqa: E402


if __name__ == "__main__":
    sys.exit(main_domain_docs((taxonomy, mapping, coordinated, mp_siem, search, errors), set()))
