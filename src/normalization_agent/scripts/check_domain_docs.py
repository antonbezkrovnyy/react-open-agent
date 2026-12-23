"""Проверка документации домена (движок — общее ядро agent_core.checks,
зеркало scripts/check_domain_docs.py парсера):
у каждой pydantic-модели есть докстринг, у каждого публичного поля — Field(description=...).

Запуск: uv run python scripts/check_domain_docs.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.checks import main_domain_docs  # noqa: E402

from normalization_agent.domain.models import (  # noqa: E402
    analysis,
    case,
    dream,
    errors,
    registry,
    response,
    tool_results,
    transformations,
)

# Модели/поля без description по согласованию — пусто: весь домен описан.
ALLOW_MISSING: set[str] = set()

if __name__ == "__main__":
    modules = (analysis, registry, response, errors, case, transformations, dream, tool_results)
    sys.exit(main_domain_docs(modules, ALLOW_MISSING))
