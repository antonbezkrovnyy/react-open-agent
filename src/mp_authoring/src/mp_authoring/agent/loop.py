"""The bounded loop: one LLM context drives the whole chain until publish or honest failure."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from mp_authoring.agent.prompts import system_prompt
from mp_authoring.agent.session import MpAuthoringSession
from mp_authoring.agent.tools import build_tools
from mp_authoring.config import settings


class BudgetExceeded(RuntimeError):
    pass


def _check_budget(state: dict, started: float) -> None:
    if state["model_calls"] >= settings.agent_max_model_calls:
        raise BudgetExceeded("agent_model_call_limit")
    if state["tool_calls"] >= settings.agent_max_tool_calls:
        raise BudgetExceeded("agent_tool_call_limit")
    if time.monotonic() - started >= settings.agent_deadline_seconds:
        raise BudgetExceeded("agent_deadline_exceeded")


def _trajectory(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"at": datetime.now(UTC).isoformat(), **event}, ensure_ascii=False, default=str) + "\n")


def _fold_history(messages: list, aggressive: bool = False) -> None:
    """Truncates old tool results in-place (context hygiene).

    Keeps the last 10 tool messages full (6 under aggressive fold); older ones
    collapse to a 600-char digest.
    """
    keep = 6 if aggressive else 10
    tool_indices = [index for index, message in enumerate(messages) if isinstance(message, ToolMessage)]
    for index in tool_indices[:-keep]:
        content = messages[index].content
        if isinstance(content, str) and len(content) > 600:
            messages[index].content = content[:600] + "…[folded]"


def run_chain(session: MpAuthoringSession, model: Any) -> dict:
    """Runs the loop; returns {"ok", "published", "error", "budget", "tool_calls"}."""
    trace_path = Path(settings.trace_dir) / f"{session.run_id}.jsonl"
    tools = build_tools(session)
    tools_by_name = {item.name: item for item in tools}
    model_with_tools = model.bind_tools(tools)
    state = {"model_calls": 0, "tool_calls": 0}
    started = time.monotonic()
    messages: list = [
        SystemMessage(content=system_prompt()),
        HumanMessage(content=(
            f"Проведи эту строку через весь конвейер и опубликуй цепочку.\n\n"
            f"RAW:\n{session.raw}\n\n"
            f"Текущее состояние (dispatch): {json.dumps(session.dispatch, ensure_ascii=False, default=str)}\n\n"
            f"Финальный ответ — только JSON вида "
            f'{{"published": bool, "parser_id": str|null, "stages": {{...}}, "error": str|null, "limitations": [...]}}.'
        )),
    ]
    _trajectory(trace_path, {"event": "trace_start", "run_id": session.run_id, "raw": session.raw[:400]})
    error: str | None = None
    try:
        while True:
            _check_budget(state, started)
            _fold_history(messages)
            state["model_calls"] += 1
            _trajectory(trace_path, {"event": "model_call", "index": state["model_calls"]})
            provider_waits = 0
            while True:
                try:
                    response = model_with_tools.invoke(messages)
                    break
                except Exception as provider_error:  # noqa: BLE001 - provider containment
                    text = str(provider_error)
                    if "429" in text or "rate limit" in text.lower():
                        provider_waits += 1
                        if provider_waits > 5:
                            raise
                        time.sleep(90)
                        continue
                    if "too long" in text.lower() or "пределе" in text:
                        _fold_history(messages, aggressive=True)
                        provider_waits += 1
                        if provider_waits > 2:
                            raise
                        continue
                    provider_waits += 1
                    if provider_waits > 2:
                        raise
                    time.sleep(15)
            messages.append(response)
            tool_calls = getattr(response, "tool_calls", None) or []
            if not tool_calls:
                content = response.text() if callable(getattr(response, "text", None)) else str(response.content)
                parsed: dict | None = None
                try:
                    parsed = json.loads(content)
                except ValueError:
                    start = content.find("{")
                    end = content.rfind("}")
                    if start >= 0 and end > start:
                        try:
                            parsed = json.loads(content[start:end + 1])
                        except ValueError:
                            parsed = None
                if isinstance(parsed, dict) and parsed.get("published") is not None:
                    _trajectory(trace_path, {"event": "final", "published": parsed.get("published")})
                    return {
                        "ok": bool(session.published),
                        "published": parsed,
                        "session_published": session.published,
                        "error": None if session.published else "chain_not_published",
                        "budget": {**state, "elapsed_seconds": round(time.monotonic() - started, 1)},
                    }
                messages.append(HumanMessage(content=(
                    "Финальный ответ должен быть JSON с полем published. "
                    "Если цепочка не опубликована — продолжай работу инструментами или верни JSON с "
                    '"published": false и кодом ошибки.'
                )))
                continue
            for call in tool_calls:
                state["tool_calls"] += 1
                _check_budget(state, started)
                name = call.get("name", "")
                args = call.get("args", {}) or {}
                signature = json.dumps({"name": name, "args": args}, sort_keys=True, default=str)
                _trajectory(trace_path, {"event": "tool_call", "name": name, "args_keys": sorted(args)})
                try:
                    result = tools_by_name[name].invoke(args)
                except BudgetExceeded:
                    raise
                except Exception as error:  # noqa: BLE001 - tool containment
                    result = json.dumps({"ok": False, "error": "tool_execution_failed", "exception_type": type(error).__name__}, ensure_ascii=False)
                result_text = str(result)[:24000]
                _trajectory(trace_path, {"event": "tool_result", "name": name, "result": result_text[:2000]})
                messages.append(ToolMessage(content=result_text, tool_call_id=call.get("id", name)))
                failed = '"ok": false' in result_text[:400].lower() or '"ok":false' in result_text[:400].lower()
                if failed:
                    state.setdefault("failed_calls", {})
                    if signature in state["failed_calls"]:
                        messages.append(HumanMessage(content=(
                            f"Вызов {name} с ИДЕНТИЧНЫМИ аргументами уже завершался этой же ошибкой. "
                            "Повторять бессмысленно: измени аргументы, используй другой инструмент или "
                            "заверши работу финальным JSON с published=false и точным кодом ошибки."
                        )))
                        _trajectory(trace_path, {"event": "identical_retry_blocked", "name": name})
                    else:
                        state["failed_calls"][signature] = True
    except BudgetExceeded as error:
        error = str(error)
    result = {
        "ok": bool(session.published),
        "published": session.published,
        "error": error or ("chain_not_published" if not session.published else None),
        "budget": {**state, "elapsed_seconds": round(time.monotonic() - started, 1)},
    }
    _trajectory(trace_path, {"event": "trace_end", **{k: v for k, v in result.items() if k != "published"}})
    return result
