import json
import re

from langchain.agents.middleware import AgentMiddleware, wrap_tool_call
from langchain.messages import ToolMessage
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from normalization_agent.domain import explain_error
from normalization_agent.storage.feedback import capability_problem
from agent_core.metrics import record_model_metrics


# Сообщение-«код» (как в services.semantic.error_detail): нести прозу исключения
# в LLM и feedback запрещено — переносим только код.
CODE_LIKE = re.compile(r"[A-Za-z0-9_:.-]{1,80}")


def _error_code_from(error: Exception) -> str:
    message = str(error).strip()
    if CODE_LIKE.fullmatch(message):
        spec = explain_error(message)
        if spec is not None:
            return spec.code
    return "tool_execution_failed"


def _with_recovery(code: str, fallback: str) -> dict:
    spec = explain_error(code)
    result: dict = {"ok": False, "error": code}
    if spec is not None:
        result["meaning"] = spec.meaning
        result["recovery"] = spec.recovery or fallback
    else:
        result["recovery"] = fallback
    return result


@wrap_tool_call
def handle_normalization_tool_errors(request, handler):
    try:
        return handler(request)
    except ValidationError as error:
        content = _with_recovery(
            "invalid_tool_arguments",
            "Исправь аргументы вызова по схеме; не меняй остальной ход наблюдения.",
        )
        content["validation_errors"] = json.loads(error.json())
        return ToolMessage(
            content=json.dumps(content, ensure_ascii=False),
            tool_call_id=request.tool_call["id"],
            name=request.tool_call["name"],
            status="error",
        )
    except Exception as error:
        code = _error_code_from(error)
        try:
            capability_problem(
                code if code != "tool_execution_failed" else "tool_execution_failed",
                "Выполнить normalization tool без потери управляемого ReAct-контура",
                json.dumps(request.tool_call.get("args", {}), ensure_ascii=False, default=str),
                tool_name=request.tool_call["name"],
                error=f"{type(error).__name__}: {error}",
                proposed_contract="Вернуть structured tool error и добавить regression test; не менять код автоматически.",
            )
        except Exception:
            pass
        content = _with_recovery(
            code,
            "Инструмент не выполнен; не повторяй тот же вызов, зафиксируй ограничение через feedback.",
        )
        content["message"] = f"{type(error).__name__}: {error}"
        return ToolMessage(
            content=json.dumps(content, ensure_ascii=False),
            tool_call_id=request.tool_call["id"],
            name=request.tool_call["name"],
            status="error",
        )


class NormalizationMetricsMiddleware(AgentMiddleware):
    def __init__(self, metrics: dict):
        super().__init__()
        self.metrics = metrics

    def after_model(self, state, runtime):
        message = state["messages"][-1]
        if isinstance(message, AIMessage):
            record_model_metrics(self.metrics, message)
        return None
