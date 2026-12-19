"""Require docstrings and Field descriptions for every public domain model."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.checks import main_domain_docs  # noqa: E402
from rule_orchestration.domain.models import bundle, errors, evidence, extraction, facts, operations, rule  # noqa: E402


if __name__ == "__main__":
    sys.exit(main_domain_docs((bundle, errors, evidence, extraction, facts, operations, rule), set()))
