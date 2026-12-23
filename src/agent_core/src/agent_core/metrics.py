"""Метрики LLM-вызовов из usage_metadata (переехало из parser_agent.agent.metrics без изменений).

Форма словаря — контракт: циклы обоих агентов и трассы читают эти ключи.
"""

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, BaseMessage


def make_model_metrics() -> dict:
    return {
        "model_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "token_usage_status": "unavailable",
    }

def record_model_metrics(metrics: dict | None, message: BaseMessage) -> None:
    if metrics is None or not isinstance(message, AIMessage):
        return
    metrics["model_calls"] += 1
    usage = message.usage_metadata or {}
    if not usage:
        return
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        value = usage.get(key)
        if isinstance(value, int):
            metrics[key] += value
    metrics["token_usage_status"] = "available" if usage.get("total_tokens") is not None else "partial"


class MetricsMiddleware(AgentMiddleware):
    """Record the latest AI message through the same usage/token contract."""

    def __init__(self, metrics: dict):
        super().__init__()
        self.metrics = metrics

    def after_model(self, state, runtime):
        message = state["messages"][-1]
        if isinstance(message, AIMessage):
            record_model_metrics(self.metrics, message)
        return None
