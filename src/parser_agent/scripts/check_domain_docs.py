"""Проверка документации домена: у каждой pydantic-модели есть докстринг,
у каждого публичного поля — Field(description=...).

Запуск: python scripts/check_domain_docs.py  (или: just domain-docs)
"""
import sys
from pathlib import Path

from pydantic import BaseModel
from pydantic.fields import FieldInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from parser_agent.domain.models import case, contracts, errors, issues, primitives, registry, research, tool_results  # noqa: E402

# Модели/поля без description по согласованию (служебные поля-дискриминаторы,
# union-поля, описанные в докстринге модели).
ALLOW_MISSING = {
    "LayerBase.source",
    "PatternLayer.codec",
    "PatternLayer.kind",
    "CodecLayer.composite",
    "CodecLayer.kind",
}


def collect_models(module):
    return [
        obj for obj in vars(module).values()
        if isinstance(obj, type) and issubclass(obj, BaseModel) and obj is not BaseModel
    ]


def check_model(model):
    problems = []
    if not (model.__doc__ or "").strip():
        problems.append(f"{model.__name__}: нет докстринга")
    for name, field in model.model_fields.items():
        key = f"{model.__name__}.{name}"
        if not isinstance(field, FieldInfo):
            continue
        if not (field.description or "").strip() and key not in ALLOW_MISSING:
            problems.append(f"{key}: нет description")
    return problems


def main():
    problems = []
    seen = set()
    for module in (registry, research, contracts, tool_results, issues, errors, case, primitives):
        for model in collect_models(module):
            if model in seen:
                continue
            seen.add(model)
            problems.extend(check_model(model))

    if problems:
        print(f"❌ Найдено {len(problems)} проблем с документированностью домена:")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    print("✅ Документация домена полная: все модели и поля описаны.")
    return 0


if __name__ == "__main__":
    sys.exit(main())