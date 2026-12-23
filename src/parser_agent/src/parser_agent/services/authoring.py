"""LLM-authoring controller with injected agent runner and deterministic replay."""

from collections.abc import Callable
import json
from pathlib import Path
from uuid import uuid4

from parser_agent.domain.models.requirements import ExtractionRequirement
from parser_agent.services.runtime import RuntimeParser, runtime


class AuthoringParser:
    """Coordinate bounded parser research without depending on the agent layer.

    Entry points inject the concrete agent factory and observation runner. The
    controller owns case/result handling and always replays through RuntimeParser.
    """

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
        diagnosis: dict | None = None,
        runtime_run_id: str | None = None,
    ) -> dict:
        case_ids: list[str] = []
        before = self.runtime.load_active()
        trace_path = Path(trace_dir) / "api-research" / f"{uuid4().hex}.jsonl"
        trace_metrics: dict = {}
        try:
            response, research_id = runner(
                agent_factory(target_mode),
                raw,
                show_response=False,
                show_tools=False,
                compact_tools=True,
                diagnosis=diagnosis,
                trace_path=trace_path,
                trace_context={
                    "source": "parser_api",
                    "target_mode": target_mode,
                    "runtime_run_id": runtime_run_id,
                },
                trace_metrics=trace_metrics,
                case_started=lambda case: case_ids.append(case["case_id"]),
                target_mode=target_mode,
            )
        except Exception as error:
            return {
                "ok": False,
                "error": "authoring_failed",
                "exception_type": type(error).__name__,
                "case_id": case_ids[0] if case_ids else None,
            }
        if response.parser_id is None or response.decision == "unknown":
            return {
                "ok": False,
                "error": "authoring_incomplete",
                "response": response.model_dump(mode="json"),
                "research_id": research_id,
                "case_id": case_ids[0] if case_ids else None,
            }
        parsed = self.runtime.parse(raw, response.parser_id)
        if not parsed.get("ok"):
            return {
                "ok": False,
                "error": "authoring_replay_failed",
                "research_id": research_id,
                "case_id": case_ids[0] if case_ids else None,
                "parser": parsed,
            }
        after = self.runtime.load_active()
        return {
            "ok": True,
            "response": response.model_dump(mode="json"),
            "research_id": research_id,
            "trace_id": trace_metrics.get("trace_id"),
            "case_id": case_ids[0] if case_ids else None,
            "parser": parsed,
            "base_release": before.version,
            "active_release": after.version,
            "open_feedback": len(self.runtime.list_feedback("open", agent="parser")),
        }

    def research_requirement(
        self,
        current: ExtractionRequirement,
        checkpoint: Callable[[dict], None],
        *,
        target_mode: str,
        trace_dir: str | Path,
        runner: Callable,
        agent_factory: Callable,
    ) -> dict:
        trace_metrics: dict = {}

        def started(case: dict) -> None:
            checkpoint({"stage": "case_started", "case_id": case["case_id"]})

        response, research_id = runner(
            agent_factory(target_mode),
            current.evidence[0],
            show_response=False,
            show_tools=False,
            compact_tools=True,
            guidance=json.dumps(
                {
                    "kind": "extraction_requirement",
                    "requirement": current.model_dump(mode="json"),
                },
                ensure_ascii=False,
            ),
            trace_path=Path(trace_dir) / "requirements" / f"{uuid4().hex}.jsonl",
            trace_context={
                "source": "parser_requirement",
                "target_mode": target_mode,
                "runtime_run_id": current.runtime_run_id,
                "requirement_id": current.requirement_id,
            },
            trace_metrics=trace_metrics,
            case_started=started,
            target_mode=target_mode,
        )
        after = self.runtime.load_active()
        parsed = self.runtime.parse(current.evidence[0], current.parser_id)
        return {
            "ok": bool(
                response.parser_id == current.parser_id
                and response.decision != "unknown"
                and parsed.get("ok")
                and after.version > current.base_parser_release
            ),
            "error": None if parsed.get("ok") else "requirement_research_failed",
            "parser_release": after.version,
            "case_id": getattr(response, "case_id", None),
            "research_id": research_id,
            "draft_id": getattr(response, "draft_id", None),
            "trace_id": trace_metrics.get("trace_id"),
            "parse": parsed,
        }


authoring = AuthoringParser(runtime)
