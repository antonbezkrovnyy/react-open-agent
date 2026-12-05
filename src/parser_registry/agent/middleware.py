from langchain.agents.middleware import wrap_tool_call
from pydantic import ValidationError

from .loop import validation_error_response, error_response


@wrap_tool_call
def handle_tool_errors(request, handler):
    from langchain.messages import ToolMessage
    try:
        return handler(request)
    except ValidationError as error:
        content = validation_error_response(error)
    except Exception as error:
        content = error_response(
            "tool_execution_failed",
            f"Инструмент не выполнен: {type(error).__name__}: {error}",
        )
    return ToolMessage(
        content=content,
        tool_call_id=request.tool_call["id"],
        name=request.tool_call["name"],
        status="error",
    )
