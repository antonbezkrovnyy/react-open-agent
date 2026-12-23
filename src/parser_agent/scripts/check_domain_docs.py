"""Проверка документации домена (движок — общее ядро agent_core.checks):
у каждой pydantic-модели есть докстринг, у каждого публичного поля — Field(description=...).

Запуск: python scripts/check_domain_docs.py  (или: just domain-docs)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_core.checks import main_domain_docs  # noqa: E402

from parser_agent.domain.models import analysis, case, contracts, errors, issues, primitives, registry, requirements, research, tool_results  # noqa: E402

# Модели/поля без description по согласованию (служебные поля-дискриминаторы,
# union-поля, описанные в докстринге модели).
ALLOW_MISSING = {
    "LayerBase.source",
    "PatternLayer.codec",
    "PatternLayer.kind",
    "CodecLayer.composite",
    "CodecLayer.kind",
}

if __name__ == "__main__":
    modules = (registry, research, analysis, contracts, tool_results, issues, errors, case, requirements, primitives)
    sys.exit(main_domain_docs(modules, ALLOW_MISSING))
