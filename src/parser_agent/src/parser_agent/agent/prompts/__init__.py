import json
from importlib.resources import files

# Механизмы промпта (хэш, <log>-граница) — общее ядро; prompts остаётся
# публичной точкой агента: cli/observation/тесты импортируют их отсюда.
from agent_core.prompting import escape_log_markers, prompt_hash  # noqa: F401

from parser_agent.domain.models import ParserResponse


PROMPT_VERSION = "registry-v3"


def load_prompt(filename: str) -> str:
    return files(__package__).joinpath(filename).read_text(encoding="utf-8")


REGISTRY_RESEARCH_PROMPT = load_prompt("registry_research.md")
REGISTRY_SYSTEM_PROMPT = load_prompt("registry_system.md")
REGISTRY_EXAMPLES_PROMPT = load_prompt("registry_examples.md")


def system_prompt() -> str:
    """Собранный системный промпт: инструкция + схема ответа. Golden пинит именно
    собранный текст — правка домена меняет схему и ловится тестом, а не молча
    уходит модели."""
    return (
        REGISTRY_SYSTEM_PROMPT
        + "\n"
        + REGISTRY_EXAMPLES_PROMPT
        + "\n\n"
        + json.dumps(ParserResponse.model_json_schema(), ensure_ascii=False)
    )


def observation_prompt(raw: str, case_id: str) -> str:
    """Динамический контекст наблюдения: экранированная RAW + case_id.
    Стабильные правила живут в system prompt и не дублируются здесь."""
    prompt = REGISTRY_RESEARCH_PROMPT.replace("{log}", escape_log_markers(raw))
    return prompt + (
        f"\n\ncase_id={case_id}\n"
        "Используй его в save_draft, preview_draft, remove_components, validate_draft, "
        "publish_draft, set_case и submit."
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
