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


def system_prompt() -> str:
    """Собранный системный промпт: инструкция + схема ответа. Golden пинит именно
    собранный текст — правка домена меняет схему и ловится тестом, а не молча
    уходит модели."""
    return REGISTRY_SYSTEM_PROMPT + "\n\n" + json.dumps(ParserResponse.model_json_schema(), ensure_ascii=False)


def observation_prompt(raw: str, case_id: str) -> str:
    """Собранный промпт наблюдения: экранированная RAW в <log> + протокол формы.
    Единственная точка сборки — и CLI, и тесты видят ровно текст модели."""
    prompt = REGISTRY_RESEARCH_PROMPT.replace("{log}", escape_log_markers(raw))
    return prompt + (
        f"\n\nНаблюдение идёт через форму case_id={case_id}."
        " Заполни set_case (log_description, reason, report при extend/new_branch);"
        " черновик привязывай save_draft(case_id=...)."
        " Перед submit проверь готовность case_status; итог завершай submit(case_id)"
        " — decision и parser_id выводит система, не объявляй их."
    )


__all__ = [
    "PROMPT_VERSION",
    "REGISTRY_RESEARCH_PROMPT",
    "REGISTRY_SYSTEM_PROMPT",
    "escape_log_markers",
    "load_prompt",
    "observation_prompt",
    "prompt_hash",
    "system_prompt",
]
