"""Stable taxonomy system prompt and short untrusted observation prompt."""

import json
from importlib.resources import files

from agent_core.prompting import escape_log_markers, prompt_hash  # noqa: F401
from taxonomy_agent.domain.models.mapping import MappingDefinition
from taxonomy_agent.domain.models.response import TaxonomyResponse


PROMPT_VERSION = "taxonomy-v14"


def load_prompt(filename: str) -> str:
    return files(__package__).joinpath(filename).read_text(encoding="utf-8")


TAXONOMY_SYSTEM_PROMPT = load_prompt("taxonomy_system.md")
TAXONOMY_OBSERVATION_PROMPT = load_prompt("taxonomy_observation.md")


def system_prompt(taxonomy: str = "mp_siem_8.0") -> str:
    """Return stable legacy instructions or consciously selected 28.0 reference guidance."""
    mapping_schema = MappingDefinition.model_json_schema()
    mapping_schema["required"] = ["mappings", "unused_normalized_reasons"]
    mapping_schema["properties"].pop("evidence")
    mapping_schema["$defs"] = {
        name: definition
        for name, definition in mapping_schema["$defs"].items()
        if name in {"MappingCondition", "MappingRule"}
    }
    mapping_schema["description"] = (
        "Scoped mapping input; the controller attaches the observation and computes ordinary evidence deterministically"
    )
    template = TAXONOMY_SYSTEM_PROMPT
    if taxonomy == "mp_siem_28.0":
        template = template.replace("all 666 documents", "all 923 documents")
        template = template.replace("datafield1..10", "datafield1..20")
    return (
        template
        + "\n\nupsert_mapping JSON schema:\n"
        + json.dumps(mapping_schema, ensure_ascii=False)
        + "\n\nTaxonomyResponse JSON schema:\n"
        + json.dumps(TaxonomyResponse.model_json_schema(), ensure_ascii=False)
    )


def observation_prompt(
    message: str,
    raw: str,
    parser_id: str,
    *,
    context: dict | None = None,
    case_id: str | None = None,
    available_mapping: bool = False,
) -> str:
    """Keep per-run facts short and isolate untrusted RAW from instructions."""
    return (
        TAXONOMY_OBSERVATION_PROMPT
        .replace("{task}", message)
        .replace("{parser_id}", parser_id)
        .replace("{case_id}", case_id or "NONE (case tools are unavailable; do not guess a case_id)")
        .replace("{available_mapping}", str(available_mapping).lower())
        .replace("{context}", json.dumps(context or {}, ensure_ascii=False))
        .replace("{log}", escape_log_markers(raw))
    )


__all__ = [
    "PROMPT_VERSION",
    "TAXONOMY_OBSERVATION_PROMPT",
    "TAXONOMY_SYSTEM_PROMPT",
    "escape_log_markers",
    "observation_prompt",
    "prompt_hash",
    "system_prompt",
]
