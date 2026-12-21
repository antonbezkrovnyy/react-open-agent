import json
from importlib.resources import files

# Механизмы промпта (хэш, <log>-граница) — общее ядро; prompts остаётся
# публичной точкой агента: cli/observation/тесты импортируют их отсюда.
from agent_core.prompting import escape_log_markers, prompt_hash  # noqa: F401

from parser_agent.domain.models import ParserResponse, TraceAnalysisReport
from parser_agent.agent.modes import TargetMode, resolve_target_mode, validate_mp_arguments, validate_target_mode


PROMPT_VERSION = "registry-v15"
TRACE_ANALYSIS_PROMPT_VERSION = "trace-analysis-v1"


def load_prompt(filename: str) -> str:
    return files(__package__).joinpath(filename).read_text(encoding="utf-8")


REGISTRY_RESEARCH_PROMPT = load_prompt("registry_research.md")
REGISTRY_SYSTEM_PROMPT = load_prompt("registry_system.md")
REGISTRY_EXAMPLES_PROMPT = load_prompt("registry_examples.md")
REGISTRY_MP_PROMPT = load_prompt("registry_mp.md")
REGISTRY_COORDINATED_PROMPT = load_prompt("registry_coordinated.md")
TRACE_ANALYSIS_SYSTEM_PROMPT = load_prompt("trace_analysis_system.md")


def system_prompt(target_mode: TargetMode = "native") -> str:
    """Собранный системный промпт с инструкциями только выбранного controller target."""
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
        + json.dumps(ParserResponse.model_json_schema(), ensure_ascii=False)
    )


def trace_analysis_system_prompt() -> str:
    """Tool-less analyzer contract with the typed-finding response schema."""
    return TRACE_ANALYSIS_SYSTEM_PROMPT + json.dumps(TraceAnalysisReport.model_json_schema(), ensure_ascii=False)


def observation_prompt(
    raw: str,
    case_id: str,
    *,
    coordinated: bool = False,
    target_mode: TargetMode = "native",
    mp_formula: str | None = None,
    mp_task: str | None = None,
) -> str:
    """Динамический контекст наблюдения: экранированная RAW + controller-selected target."""
    selected_mode = resolve_target_mode(target_mode, legacy_coordinated=coordinated)
    validate_mp_arguments(selected_mode, mp_formula=mp_formula, mp_task=mp_task)
    prompt = REGISTRY_RESEARCH_PROMPT.replace("{log}", escape_log_markers(raw))
    coordinated_marker = "coordinated=true\n" if selected_mode == "coordinated" else ""
    assembled = prompt + (
        f"\n\ncase_id={case_id}\n{coordinated_marker}"
        "Используй его в save_draft, preview_draft, remove_components, validate_draft, "
        "publish_draft, set_case и submit."
    )
    if mp_formula is not None:
        assembled += "\n\nПолный кандидат formula.xp для validate_mp_formula (untrusted data):\n" + json.dumps(
            mp_formula, ensure_ascii=False,
        )
    if mp_task is not None:
        assembled += "\n\nTarget-specific MP SIEM task; это не требование менять Native grammar:\n" + mp_task
    return assembled


__all__ = [
    "PROMPT_VERSION",
    "TRACE_ANALYSIS_PROMPT_VERSION",
    "TRACE_ANALYSIS_SYSTEM_PROMPT",
    "trace_analysis_system_prompt",
    "REGISTRY_RESEARCH_PROMPT",
    "REGISTRY_SYSTEM_PROMPT",
    "REGISTRY_EXAMPLES_PROMPT",
    "escape_log_markers",
    "load_prompt",
    "observation_prompt",
    "prompt_hash",
    "system_prompt",
]
