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


PROMPT_VERSION = "normalization-v9"


def load_prompt(filename: str) -> str:
    return files(__package__).joinpath(filename).read_text(encoding="utf-8")


REGISTRY_RESEARCH_PROMPT = load_prompt("registry_research.md")
REGISTRY_SYSTEM_PROMPT = load_prompt("registry_system.md")
REGISTRY_EXAMPLES_PROMPT = load_prompt("registry_examples.md")


def system_prompt() -> str:
    """Стабильная инструкция + примеры + схема ответа; golden пинит текст целиком."""
    return (
        REGISTRY_SYSTEM_PROMPT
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
) -> str:
    """Собранный промпт наблюдения: задание + facts + untrusted RAW в <log>."""
    case_protocol = f"case_id={case_id}" if case_id is not None else ""
    return (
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
