"""MEMORY-чекпойнт: bounded ledger, persisted/unsaved workspace и structured trace payload."""
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from normalization_agent.agent.checkpoint import checkpoint_for_messages, checkpoint_middleware


def messages_for_checkpoint(case_id: str | None = None) -> list:
    messages = [HumanMessage(content=f"case_id={case_id}")] if case_id is not None else []
    for index in range(10):
        messages.append(AIMessage(content="", tool_calls=[
            {"id": f"c{index}", "name": "search_fields", "args": {"query": f"q{index}"}, "type": "tool_call"},
        ]))
        messages.append(ToolMessage(content='{"ok": true}', tool_call_id=f"c{index}", name="search_fields"))
    return messages


def status(case_id: str = "case-workspace") -> dict:
    return {
        "ok": True,
        "status": "open",
        "verdict_preview": {"verdict": "extend", "parser_id": "test.auth", "normalize_errors": []},
        "filled": {"reason": False, "draft": True},
        "outstanding": ["reason"],
        "next_action": f"set_case(case_id='{case_id}', reason=...)",
        "workspace": {
            "parser_id": "test.auth",
            "parser_release": 3,
            "base_release": 2,
            "state_hash": "draft-hash",
            "verdict": "extend",
            "outstanding": ["reason"],
            "working_draft": {"draft_id": "draft-current", "status": "draft"},
            "published_draft": None,
        },
    }


def test_checkpoint_fires_every_interval_only_once():
    messages = messages_for_checkpoint()
    checkpoint = checkpoint_for_messages(messages)
    assert checkpoint is not None
    assert checkpoint["tool_calls"] == 10
    assert "Attempt ledger" in checkpoint["prompt"] and "MEMORY" in checkpoint["prompt"]
    assert "не более 8 строк" in checkpoint["prompt"]
    assert (
        "inspect → preview_normalization → upsert → validate_draft → preview replay → "
        "save draft контроллером → submit"
    ) in checkpoint["prompt"]
    # как middleware: вставленный промпт с маркером виден advance'у — повтор не дублируется
    messages.append(HumanMessage(content=checkpoint["prompt"]))
    assert checkpoint_for_messages(messages) is None


def test_checkpoint_uses_latest_literal_case_id_and_adds_workspace():
    messages = messages_for_checkpoint("case-old")
    messages.insert(1, HumanMessage(content="case_id=case-workspace"))
    seen = []

    def provider(case_id):
        seen.append(case_id)
        return status(case_id)

    checkpoint = checkpoint_for_messages(messages, status_provider=provider)
    assert seen == ["case-workspace"]
    assert checkpoint["workspace"]["case_id"] == "case-workspace"
    assert checkpoint["workspace"]["working_draft"]["draft_id"] == "draft-current"
    assert checkpoint["workspace"]["verdict"] == "extend"
    assert "детерминированный workspace" in checkpoint["prompt"].lower()


def test_checkpoint_handles_missing_case_and_unavailable_status():
    missing = checkpoint_for_messages(
        messages_for_checkpoint("missing"), status_provider=lambda _: {"ok": False, "error": "case_not_found"},
    )
    assert missing["workspace"] is None

    def unavailable(_):
        raise ValueError("storage unavailable")

    failed = checkpoint_for_messages(messages_for_checkpoint("unavailable"), status_provider=unavailable)
    assert failed["workspace"] == {"unavailable": "ValueError"}


def test_checkpoint_middleware_emits_same_structured_payload_to_callback_and_stream():
    streamed = []
    callbacks = []
    middleware = checkpoint_middleware(status_provider=status, on_checkpoint=callbacks.append)
    update = middleware.before_model(
        {"messages": messages_for_checkpoint("case-workspace")},
        SimpleNamespace(stream_writer=streamed.append),
    )
    assert streamed == callbacks
    assert callbacks[0]["workspace"]["state_hash"] == "draft-hash"
    assert callbacks[0]["marker"] == "TRAJECTORY_CHECKPOINT:10"
    assert update["messages"][0].content.startswith("TRAJECTORY_CHECKPOINT:10\n")


def test_invoke_loop_records_checkpoint_and_marks_session_work_unsaved(monkeypatch, tmp_path):
    import json

    from normalization_agent import agent as normalization_agent
    from normalization_agent.services import cases
    from normalization_agent.services.workbench import normalization_work
    from tests.agent_support import accepted, fake_model
    from tests.test_normalization import RAW, runtime_snapshot

    parser_snapshot, normalization_snapshot = runtime_snapshot()
    captured = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            messages = messages_for_checkpoint()
            messages.insert(0, payload["messages"][0])
            update = captured["middleware"][2].before_model(
                {"messages": messages}, SimpleNamespace(stream_writer=lambda _: None),
            )
            assert update is not None
            tools = {item.name: item for item in captured["tools"]}
            return {"messages": [accepted(tools, "test.auth", "Checkpoint trace only.")]}

    def create(model, tools, system_prompt, middleware=None, **_):
        captured["middleware"] = middleware
        captured["tools"] = tools
        return FakeAgent()

    fake_model(monkeypatch)
    monkeypatch.setattr(normalization_agent, "create_agent", create)
    monkeypatch.setattr(cases, "case_status", lambda _: status())
    monkeypatch.setattr(cases, "get_case", lambda _: {
        "case_id": "case-workspace",
        "status": "submitted",
        "parser_id": "test.auth",
        "raw": RAW,
        "context": {"reference_time": "2026-12-04T12:00:00+03:00"},
        "form": {},
    })
    monkeypatch.setattr(cases, "derive_verdict", lambda *_args, **_kwargs: {
        "verdict": "extend", "parser_id": "test.auth", "normalize_errors": [],
    })
    trace = tmp_path / "checkpoint.trace.jsonl"
    normalization_agent.suggest(
        "Проверь checkpoint trace",
        RAW,
        "test.auth",
        normalization_work(normalization_snapshot, "test.auth"),
        parser_snapshot=parser_snapshot,
        normalization_snapshot=normalization_snapshot,
        case_id="case-workspace",
        trajectory_path=trace,
    )
    rows = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    event = next(row for row in rows if row["event"] == "trajectory_checkpoint")
    workspace = event["workspace"]
    assert workspace["state_hash"] == normalization_snapshot.content_hash()
    assert workspace["working_draft"]["status"] == "unsaved"
    assert workspace["working_draft"]["draft_id"] is None
    assert workspace["verdict"] == "extend"
