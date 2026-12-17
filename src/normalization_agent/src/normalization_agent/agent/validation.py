import json

from langchain_core.messages import AIMessage
from pydantic import ValidationError

from normalization_agent.domain.models.response import NormalizationResponse
from agent_core.prompting import unwrap_json_fence


def final_content(messages: list) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage) and isinstance(message.content, str) and message.content:
            return message.content
    return ""


def parse_response(content: str) -> NormalizationResponse:
    return NormalizationResponse.model_validate_json(unwrap_json_fence(content))


def validation_recovery(error: ValidationError) -> str:
    return json.dumps({
        "ok": False,
        "error": "invalid_structured_response",
        "message": "Return only a valid NormalizationResponse JSON object; do not describe future actions.",
        "details": json.loads(error.json()),
    }, ensure_ascii=False, default=str)


def validation_error_response(
    error: ValidationError,
    *,
    code: str = "invalid_tool_arguments",
    message: str = "Исправь аргументы вызова по схеме; не меняй остальной ход наблюдения.",
    **details,
) -> str:
    """Компактная диагностика аргументов без полного Pydantic validation dump."""
    invalid_parameters = [{
        "parameter": ".".join(str(part) for part in item["loc"]) or "arguments",
        "problem": item["msg"],
        "received": repr(item.get("input"))[:500],
    } for item in json.loads(error.json())]
    return completion_recovery(code, message, invalid_parameters=invalid_parameters, **details)


def completion_recovery(error: str, message: str, **details) -> str:
    return json.dumps({
        "ok": False,
        "error": error,
        "message": message,
        **details,
    }, ensure_ascii=False, default=str)
