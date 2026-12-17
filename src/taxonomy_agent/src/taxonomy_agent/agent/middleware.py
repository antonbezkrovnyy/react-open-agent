"""Tool exception containment and model metrics for the taxonomy loop."""

import json
import re

from langchain.agents.middleware import AgentMiddleware, wrap_tool_call
from langchain.messages import ToolMessage
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from agent_core.metrics import record_model_metrics
from taxonomy_agent.agent.validation import validation_error_response
from taxonomy_agent.domain import explain_error
from taxonomy_agent.services.research import capability_problem


CODE_LIKE = re.compile(r"[A-Za-z0-9_:.-]{1,100}")


def _error_code(error: Exception) -> str:
    message = str(error).strip()
    if CODE_LIKE.fullmatch(message) and explain_error(message) is not None:
        return message.split(":", 1)[0]
    return "tool_execution_failed"


@wrap_tool_call
def handle_taxonomy_tool_errors(request, handler):
    try:
        return handler(request)
    except ValidationError as error:
        return ToolMessage(
            content=validation_error_response(error, exception_type=type(error).__name__),
            tool_call_id=request.tool_call["id"],
            name=request.tool_call["name"],
            status="error",
        )
    except Exception as error:
        code = _error_code(error)
        spec = explain_error(code)
        try:
            capability_problem(
                category=code,
                goal="Execute a taxonomy tool without losing the controlled ReAct loop",
                attempt=json.dumps(request.tool_call.get("args", {}), ensure_ascii=False, default=str),
                run_id=None,
                case_id=None,
                tool_name=request.tool_call["name"],
                error=f"{type(error).__name__}: {error}",
                proposed_contract="Return a structured tool error and add a regression test.",
            )
        except Exception:
            pass
        content = {
            "ok": False,
            "error": code,
            "recovery": spec.recovery if spec is not None else "Report capability feedback; do not repeat unchanged arguments.",
            "message": f"{type(error).__name__}: {error}",
            "exception_type": type(error).__name__,
        }
        return ToolMessage(
            content=json.dumps(content, ensure_ascii=False),
            tool_call_id=request.tool_call["id"],
            name=request.tool_call["name"],
            status="error",
        )


class TaxonomyMetricsMiddleware(AgentMiddleware):
    def __init__(self, metrics: dict):
        super().__init__()
        self.metrics = metrics

    def after_model(self, state, runtime):
        message = state["messages"][-1]
        if isinstance(message, AIMessage):
            record_model_metrics(self.metrics, message)
        return None
