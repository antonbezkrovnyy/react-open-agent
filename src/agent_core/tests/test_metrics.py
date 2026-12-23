from langchain_core.messages import AIMessage, HumanMessage

from agent_core.metrics import MetricsMiddleware, make_model_metrics, record_model_metrics


def _ai(usage=None):
    message = AIMessage(content="ok")
    if usage is not None:
        message.usage_metadata = usage
    return message


def test_metrics_start_empty_and_survive_none():
    metrics = make_model_metrics()
    assert metrics == {
        "model_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "token_usage_status": "unavailable",
    }
    record_model_metrics(None, _ai({"input_tokens": 1, "total_tokens": 1}))


def test_record_counts_only_ai_messages():
    metrics = make_model_metrics()
    record_model_metrics(metrics, HumanMessage(content="hi"))
    assert metrics["model_calls"] == 0


def test_record_accumulates_and_reports_honest_usage_status():
    metrics = make_model_metrics()
    record_model_metrics(metrics, _ai({"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}))
    record_model_metrics(metrics, _ai({"input_tokens": 5}))
    assert metrics["model_calls"] == 2
    assert metrics["input_tokens"] == 15
    assert metrics["output_tokens"] == 2
    assert metrics["total_tokens"] == 12
    # второй вызов без total — статус честно становится partial, не available
    assert metrics["token_usage_status"] == "partial"
    record_model_metrics(metrics, _ai({"input_tokens": 1, "total_tokens": 1}))
    assert metrics["token_usage_status"] == "available"


def test_metrics_middleware_uses_shared_recorder():
    metrics = make_model_metrics()
    middleware = MetricsMiddleware(metrics)
    state = {"messages": [_ai({"input_tokens": 3, "output_tokens": 2, "total_tokens": 5})]}

    assert middleware.after_model(state, None) is None
    assert metrics["model_calls"] == 1
    assert metrics["total_tokens"] == 5
