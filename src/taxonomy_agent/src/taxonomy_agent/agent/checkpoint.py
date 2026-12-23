"""Bounded taxonomy checkpoints with deterministic workspace and trace callbacks."""

from collections.abc import Callable
import json
import re

from langchain.agents.middleware import before_model
from langchain_core.messages import HumanMessage
from agent_core.checkpoint import CheckpointState, CheckpointStore, bounded as core_bounded


CASE_ID = re.compile(r"case_id: ([A-Za-z0-9_-]+)")


def bounded(value: object, limit: int = 500) -> str:
    return core_bounded(value, limit)


_STORE = CheckpointStore()


def state_for(messages: list) -> CheckpointState:
    return _STORE.state_for(messages)


def _case_id(messages: list) -> str | None:
    matches = [match for message in messages if isinstance(message, HumanMessage) for match in CASE_ID.findall(str(message.content))]
    return matches[-1] if matches else None


def checkpoint_for_messages(
    messages: list,
    interval: int = 10,
    status_provider: Callable[[str], dict] | None = None,
) -> dict | None:
    with _STORE.lock:
        state = state_for(messages)
        calls = state.tool_calls
        if calls == 0 or calls % interval:
            return None
        marker = f"TRAJECTORY_CHECKPOINT:{calls}"
        if marker in state.markers:
            return None
        attempts = [dict(item) for item in state.attempts[-interval:]]
        workspace = None
        case_id = _case_id(messages)
        if status_provider is not None and case_id is not None:
            try:
                status = status_provider(case_id)
            except Exception as error:
                workspace = {"unavailable": type(error).__name__}
            else:
                if status.get("ok"):
                    workspace = {"case_status": status["status"], **status["workspace"]}
        prompt = (
            f"{marker}\nTaxonomy checkpoint. Use the deterministic workspace and attempt ledger as current memory. "
            "Do not write a MEMORY response, a final response or a blocked decision for this checkpoint. Continue "
            "the workflow now with one minimal next action and the appropriate tool call; do not repeat attempts "
            "without new information. Follow inspect → search_mappings → full reference search → one complete "
            "upsert → preview → validate → submit. Pending lookups and unfinished design are not blockers. Only "
            "after a successful submit, the final response remains clean TaxonomyResponse JSON.\n"
        )
        if workspace is not None:
            prompt += "Deterministic workspace: " + json.dumps(workspace, ensure_ascii=False) + "\n"
        prompt += "Attempt ledger: " + json.dumps(attempts, ensure_ascii=False)
        return {"tool_calls": calls, "marker": marker, "attempts": attempts, "workspace": workspace, "prompt": prompt}


def checkpoint_middleware(
    *,
    interval: int = 10,
    status_provider: Callable[[str], dict] | None = None,
    on_checkpoint: Callable[[dict], None] | None = None,
):
    @before_model
    def trajectory_checkpoint(state, runtime):
        checkpoint = checkpoint_for_messages(state["messages"], max(1, interval), status_provider)
        if checkpoint is None:
            return None
        payload = {key: checkpoint[key] for key in ("tool_calls", "marker", "attempts", "workspace") if checkpoint.get(key) is not None}
        if on_checkpoint is not None:
            on_checkpoint(payload)
        runtime.stream_writer(payload)
        return {"messages": [HumanMessage(content=checkpoint["prompt"])]}
    return trajectory_checkpoint
