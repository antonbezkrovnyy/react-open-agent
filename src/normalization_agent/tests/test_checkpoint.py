"""MEMORY-чекпойнт цикла: срабатывает каждые N tool-вызовов и не дублируется."""
from langchain_core.messages import AIMessage


def test_checkpoint_fires_every_interval_only_once():
    from langchain_core.messages import HumanMessage, ToolMessage

    from normalization_agent.agent.checkpoint import checkpoint_for_messages

    messages = []
    for index in range(10):
        messages.append(AIMessage(content="", tool_calls=[
            {"id": f"c{index}", "name": "search_fields", "args": {"query": f"q{index}"}, "type": "tool_call"},
        ]))
        messages.append(ToolMessage(content='{"ok": true}', tool_call_id=f"c{index}", name="search_fields"))
    checkpoint = checkpoint_for_messages(messages)
    assert checkpoint is not None
    assert checkpoint["tool_calls"] == 10
    assert "Attempt ledger" in checkpoint["prompt"] and "MEMORY" in checkpoint["prompt"]
    # как middleware: вставленный промпт с маркером виден advance'у — повтор не дублируется
    messages.append(HumanMessage(content=checkpoint["prompt"]))
    assert checkpoint_for_messages(messages) is None
