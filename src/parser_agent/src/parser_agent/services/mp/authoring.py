"""XP-only authoring controller with official replay instead of Native Registry replay."""

from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from parser_agent.services.mp import runtime as mp_runtime
from parser_agent.services.runtime import RuntimeParser, runtime


def _mp_profile() -> str:
    """Lazy MP profile resolution: native composition roots never load the SDK."""
    from mp_siem_sdk import mp_profile_from_env

    return mp_profile_from_env()


class AuthoringMpParser:
    """Coordinate XP-only research without reading or publishing Native Registry state."""

    def __init__(self, parser_runtime: RuntimeParser) -> None:
        self.runtime = parser_runtime

    def research(
        self,
        *,
        raw: str,
        target_mode: str,
        trace_dir: str | Path,
        runner: Callable,
        agent_factory: Callable,
        runtime_run_id: str | None = None,
    ) -> dict:
        if target_mode != "mp":
            raise ValueError("invalid_tool_arguments")
        case_ids: list[str] = []
        trace_path = Path(trace_dir) / "api-mp-research" / f"{uuid4().hex}.jsonl"
        trace_metrics: dict = {}
        try:
            response, case_id = runner(
                agent_factory("mp"),
                raw,
                show_response=False,
                show_tools=False,
                compact_tools=True,
                trace_path=trace_path,
                trace_context={
                    "source": "parser_api",
                    "target_mode": "mp",
                    "runtime_run_id": runtime_run_id,
                },
                trace_metrics=trace_metrics,
                case_started=lambda case: case_ids.append(case["case_id"]),
                target_mode="mp",
            )
        except Exception as error:
            return {
                "ok": False,
                "error": "authoring_failed",
                "exception_type": type(error).__name__,
                "case_id": case_ids[0] if case_ids else None,
            }
        if response.decision == "unknown" or response.parser_id is None:
            return {
                "ok": False,
                "error": "authoring_incomplete",
                "response": response.model_dump(mode="json"),
                "case_id": case_id,
            }
        replayed = mp_runtime.execute_observation(raw)
        if not replayed.get("ok") or replayed.get("formula_sha256") != response.formula_sha256:
            return {
                "ok": False,
                "error": "authoring_replay_failed",
                "case_id": case_id,
                "parser": replayed,
            }
        return {
            "ok": True,
            "response": response.model_dump(mode="json"),
            "case_id": case_id,
            "trace_id": trace_metrics.get("trace_id"),
            "parser": replayed,
            "formula_sha256": response.formula_sha256,
            "profile": _mp_profile(),
            "open_feedback": len(self.runtime.list_feedback("open", agent="parser")),
        }


def _mp_profile() -> str:
    """Lazy MP profile resolution: native composition roots never load the SDK."""
    from mp_siem_sdk import mp_profile_from_env

    return mp_profile_from_env()


mp_authoring = AuthoringMpParser(runtime)
