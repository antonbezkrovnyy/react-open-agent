"""Strict structured response parsing and compact tool validation recovery."""

import json

from langchain_core.messages import AIMessage
from pydantic import ValidationError

from agent_core.prompting import unwrap_json_fence
from taxonomy_agent.domain.models.response import TaxonomyResponse


def final_content(messages: list) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage) and isinstance(message.content, str) and message.content:
            return message.content
    return ""


def parse_response(content: str) -> TaxonomyResponse:
    return TaxonomyResponse.model_validate_json(unwrap_json_fence(content))


def completion_recovery(error: str, message: str, **details) -> str:
    return json.dumps({"ok": False, "error": error, "message": message, **details}, ensure_ascii=False, default=str)


def validation_recovery(error: ValidationError) -> str:
    return completion_recovery(
        "invalid_structured_response",
        "Return only a valid TaxonomyResponse JSON object; do not describe future actions.",
        details=json.loads(error.json()),
    )


def validation_error_response(error: ValidationError, **details) -> str:
    invalid_parameters = [{
        "parameter": ".".join(str(part) for part in item["loc"]) or "arguments",
        "problem": item["msg"],
        "received": repr(item.get("input"))[:300],
    } for item in json.loads(error.json())]
    return completion_recovery(
        "invalid_tool_arguments",
        "Correct only the listed tool arguments using the schema; do not repeat unchanged arguments.",
        invalid_parameters=invalid_parameters,
        **details,
    )
