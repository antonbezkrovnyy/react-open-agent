import re

from langchain.agents.middleware import wrap_tool_call
from pydantic import ValidationError

from parser_agent.domain import ERROR_CATALOG
from .loop import error_response, validation_error_response

# Сообщение-«код» (как в services.semantic.error_detail): нести прозу исключения
# в LLM и feedback запрещено — переносим только код.
CODE_LIKE = re.compile(r"[A-Za-z0-9_:.\-]{1,80}")


def _error_code_from(error: Exception) -> str:
    message = str(error).strip()
    if CODE_LIKE.fullmatch(message):
        if message in ERROR_CATALOG:
            return message
        return next(
            (spec.code for spec in ERROR_CATALOG.values()
             if spec.dynamic and (message == spec.code or message.startswith(f"{spec.code}:"))),
            "tool_execution_failed",
        )
    return "tool_execution_failed"


def _with_recovery(code: str, fallback: str, *, exception_type: str | None = None) -> str:
    # error_response всегда отдаёт JSON-строку — аннотация когда-то врала
    # (dict), из-за чего валидация ToolMessage(content=...) ломалась в типах.
    spec = ERROR_CATALOG.get(code)
    details = {"meaning": spec.meaning} if spec is not None else {}
    if exception_type is not None:
        details["exception_type"] = exception_type
    recovery = spec.recovery if spec is not None and spec.recovery else fallback
    return error_response(code, recovery, **details)


@wrap_tool_call
def handle_tool_errors(request, handler):
    from langchain.messages import ToolMessage
    try:
        return handler(request)
    except ValidationError as error:
        content = validation_error_response(
            error,
            code="invalid_tool_arguments",
            message="Исправь аргументы вызова по схеме; не меняй остальной ход исследования.",
        )
    except Exception as error:
        content = _with_recovery(
            _error_code_from(error),
            f"Инструмент не выполнен ({type(error).__name__}); не повторяй тот же вызов, зафиксируй ограничение через feedback.",
            exception_type=type(error).__name__,
        )
    return ToolMessage(
        content=content,
        tool_call_id=request.tool_call["id"],
        name=request.tool_call["name"],
        status="error",
    )
