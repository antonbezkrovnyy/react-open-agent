import json

from langchain.agents.middleware import AgentMiddleware, wrap_tool_call
from langchain.messages import ToolMessage
from langchain_core.messages import AIMessage

from normalization_agent.storage.feedback import capability_problem
from parser_agent.agent.metrics import record_model_metrics


@wrap_tool_call
def handle_normalization_tool_errors(request, handler):
    try:
        return handler(request)
    except Exception as error:
        try:
            capability_problem(
                "tool_execution_failed",
                "Выполнить normalization tool без потери управляемого ReAct-контура",
                json.dumps(request.tool_call.get("args", {}), ensure_ascii=False, default=str),
                tool_name=request.tool_call["name"],
                error=f"{type(error).__name__}: {error}",
                proposed_contract="Вернуть structured tool error и добавить regression test; не менять код автоматически.",
            )
        except Exception:
            pass
        return ToolMessage(
            content=json.dumps({
                "ok": False,
                "error": "tool_execution_failed",
                "message": f"{type(error).__name__}: {error}",
                "recovery": "Исправь аргументы или остановись с Capability Feedback; не повторяй неизменённый вызов.",
            }, ensure_ascii=False),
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
