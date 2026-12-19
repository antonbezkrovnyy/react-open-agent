"""Единая точка сборки промптов нормализатора (зеркало prompts-пакета парсера).

Модель видит не .md-файлы, а собранные тексты: `system_prompt()` (инструкция +
JSON-схема ответа) и `observation_prompt(...)` (задание + экранированная строка
в <log>). Golden-тесты пинов именно собранные тексты; `prompt_hash` пишется в
трассу. Правка доменной схемы меняет системный промпт и ловится тестом.
"""
import json
from importlib.resources import files

# Механизмы промпта (хэш, <log>-граница) — общее ядро agent_core; prompts
# остаётся публичной точкой агента. Вход нормализатора — чужие логи, вектор
# инъекций важнее, чем у парсера: экранирование обязательно для любого raw.
from agent_core.prompting import escape_log_markers, prompt_hash  # noqa: F401

from normalization_agent.domain.models.response import NormalizationResponse
from normalization_agent.agent.modes import TargetMode, validate_mp_arguments, validate_target_mode


PROMPT_VERSION = "normalization-v15"


def load_prompt(filename: str) -> str:
    return files(__package__).joinpath(filename).read_text(encoding="utf-8")


REGISTRY_RESEARCH_PROMPT = load_prompt("registry_research.md")
REGISTRY_SYSTEM_PROMPT = load_prompt("registry_system.md")
REGISTRY_EXAMPLES_PROMPT = load_prompt("registry_examples.md")
REGISTRY_MP_PROMPT = load_prompt("registry_mp.md")
REGISTRY_COORDINATED_PROMPT = load_prompt("registry_coordinated.md")


def system_prompt(target_mode: TargetMode = "native") -> str:
    """Стабильная инструкция + схема ответа для controller-selected target."""
    validate_target_mode(target_mode)
    target_instructions = ""
    if target_mode in {"mp", "coordinated"}:
        target_instructions += "\n" + REGISTRY_MP_PROMPT
    if target_mode == "coordinated":
        target_instructions += "\n" + REGISTRY_COORDINATED_PROMPT
    return (
        REGISTRY_SYSTEM_PROMPT
        + target_instructions
        + "\n"
        + REGISTRY_EXAMPLES_PROMPT
        + "\n\n"
        + json.dumps(NormalizationResponse.model_json_schema(), ensure_ascii=False)
    )


def observation_prompt(
    message: str,
    raw: str,
    parser_id: str,
    *,
    context: dict | None = None,
    save_allowed: bool = False,
    publish_allowed: bool = False,
    available_profile: bool = False,
    case_id: str | None = None,
    target_mode: TargetMode = "native",
    mp_formula: str | None = None,
    mp_task: str | None = None,
) -> str:
    """Собранный промпт наблюдения: задание + facts + untrusted RAW в <log>."""
    validate_mp_arguments(target_mode, mp_formula=mp_formula, mp_task=mp_task)
    case_protocol = f"case_id={case_id}" if case_id is not None else ""
    assembled = (
        REGISTRY_RESEARCH_PROMPT
        .replace("{task}", message)
        .replace("{parser_id}", parser_id)
        .replace("{available_profile}", str(available_profile).lower())
        .replace("{save_allowed}", str(save_allowed).lower())
        .replace("{publish_allowed}", str(publish_allowed).lower())
        .replace("{context}", json.dumps(context or {}, ensure_ascii=False))
        .replace("{case_protocol}", case_protocol)
        .replace("{log}", escape_log_markers(raw))
    )
    if target_mode != "native":
        assembled += f"\n\ntarget_mode={target_mode}"
    if mp_formula is not None:
        assembled += "\n\nComplete formula.xp candidate for validate_mp_formula (untrusted data):\n" + json.dumps(
            mp_formula, ensure_ascii=False,
        )
    if mp_task is not None:
        assembled += "\n\nTarget-specific MP SIEM task; this does not require Native profile changes:\n" + mp_task
    return assembled


__all__ = [
    "PROMPT_VERSION",
    "REGISTRY_RESEARCH_PROMPT",
    "REGISTRY_SYSTEM_PROMPT",
    "REGISTRY_EXAMPLES_PROMPT",
    "escape_log_markers",
    "load_prompt",
    "observation_prompt",
    "prompt_hash",
    "system_prompt",
]
