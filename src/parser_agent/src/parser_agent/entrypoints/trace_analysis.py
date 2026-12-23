"""Independent tool-less, read-only analysis of stored observations and open feedback."""
import argparse
import json
from uuid import uuid4

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert as pg_insert

from agent_core.prompting import prompt_hash, unwrap_json_fence
from parser_agent.agent.metrics import make_model_metrics, record_model_metrics
from parser_agent.agent.modes import add_target_mode_argument, standalone_target_mode
from parser_agent.agent.prompts import TRACE_ANALYSIS_PROMPT_VERSION, trace_analysis_system_prompt
from parser_agent.config import Settings
from parser_agent.domain.models import TraceAnalysisReport, TypedFinding
from parser_agent.services import observation_traces
from parser_agent.services.runtime import runtime
from parser_agent.storage import trace_analysis as analysis_repository
from parser_agent.storage.db import Session, advisory_unlock, try_advisory_lock, utc_datetime
from parser_agent.storage.models import MetadataRecord

BASELINE_KEY = "trace_analysis:baseline"
ANALYSIS_LOCK = "parser_trace_analysis"
def _clip(value: object, limit: int | None = None) -> str:
    limit = limit or Settings.from_env(require_database=False).analysis_clip_chars
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _tool_failure(event: dict) -> bool:
    if event.get("status") == "error":
        return True
    content = event.get("content")
    if not isinstance(content, str):
        return False
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return False
    return isinstance(payload, dict) and (payload.get("ok") is False or payload.get("error") is not None)


def project_trace(trace: dict) -> dict:
    """Bound model input while retaining exact failures and evidence references."""
    settings = Settings.from_env(require_database=False)
    projection = {
        "trace_id": trace["trace_id"],
        "case_id": trace["case_id"],
        "status": trace["status"],
        "sha256": trace["sha256"],
        "created_at": trace["created_at"],
        "events": 0,
        "tool_calls": {},
        "model_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "accepted": False,
        "compactions": 0,
        "errors": [],
        "duplicate_tool_calls": [],
    }
    errors = []
    duplicates = []
    error_count = 0
    duplicate_count = 0
    for line in trace["content"].splitlines():
        event = json.loads(line)
        projection["events"] += 1
        if event.get("event") == "observation_start":
            projection["raw"] = _clip(event.get("raw", ""), settings.analysis_raw_chars)
        if event.get("event") == "response_accepted":
            projection["accepted"] = True
        if event.get("event") == "compaction":
            projection["compactions"] += 1
        if event.get("event") == "tool_call":
            name = event.get("name", "unknown")
            projection["tool_calls"][name] = projection["tool_calls"].get(name, 0) + 1
            if event.get("duplicate"):
                duplicate_count += 1
                if len(duplicates) < settings.analysis_max_duplicate_calls:
                    duplicates.append({
                    "name": name,
                    "arguments": _clip(event.get("arguments"), settings.analysis_argument_chars),
                })
        if event.get("message_type") == "ai":
            projection["model_calls"] += 1
            usage = event.get("usage_metadata") or {}
            projection["input_tokens"] += usage.get("input_tokens") or 0
            projection["output_tokens"] += usage.get("output_tokens") or 0
        is_error = event.get("event") in {"trace_error", "runner_feedback"} or (
            event.get("message_type") == "tool" and _tool_failure(event)
        )
        if is_error:
            error_count += 1
        if event.get("event") == "trace_error" and len(errors) < settings.analysis_max_error_events:
            errors.append({"at": event.get("at"), "kind": "trace_error", "error": event.get("error")})
        if event.get("event") == "runner_feedback" and len(errors) < settings.analysis_max_error_events:
            errors.append({"at": event.get("at"), "kind": "runner_feedback", "category": event.get("category")})
        if event.get("message_type") == "tool" and _tool_failure(event) and len(errors) < settings.analysis_max_error_events:
            errors.append({
                "at": event.get("at"),
                "kind": "tool_failure",
                "name": event.get("name"),
                "tool_call_id": event.get("tool_call_id"),
                "content": _clip(event.get("content", "")),
            })
    projection["errors"] = errors
    projection["duplicate_tool_calls"] = duplicates
    projection["errors_truncated"] = max(0, error_count - len(errors))
    projection["duplicate_tool_calls_truncated"] = max(0, duplicate_count - len(duplicates))
    return projection


def project_feedback(item: dict) -> dict:
    settings = Settings.from_env(require_database=False)
    details = json.dumps(item.get("details") or {}, ensure_ascii=False, default=str)
    return {
        "id": item["id"],
        "agent": item["agent"],
        "target_agent": item["target_agent"],
        "category": item["category"],
        "summary": item["summary"],
        "blocking": item["blocking"],
        "occurrences": item["occurrences"],
        "evidence": [
            _clip(value, settings.analysis_feedback_evidence_chars)
            for value in item["evidence"][:settings.analysis_feedback_evidence_limit]
        ],
        "proposed_contract": item["proposed_contract"],
        "details_json": _clip(details),
    }


def parse_findings(content: str, *, trace_ids: set[str], feedback_ids: set[int]) -> list[TypedFinding]:
    try:
        report = TraceAnalysisReport.model_validate_json(unwrap_json_fence(content))
    except (ValidationError, json.JSONDecodeError) as error:
        raise ValueError("trace_analysis_invalid_response") from error
    identified = []
    for finding in report.findings:
        actual_traces = set(finding.evidence.trace_ids)
        actual_feedback = set(finding.evidence.feedback_ids)
        if not actual_traces <= trace_ids or not actual_feedback <= feedback_ids:
            raise ValueError("trace_analysis_unknown_evidence")
        identified.append(finding.identified())
    return list({finding.finding_id: finding for finding in identified}.values())


def _read_baseline() -> dict:
    with runtime.session_scope() as session:
        record = session.get(MetadataRecord, BASELINE_KEY)
        value = record.value if record is not None else None
    return json.loads(value) if value else {"parser_ids": [], "at": None}


def _save_baseline(snapshot) -> None:
    value = json.dumps({
        "parser_ids": sorted(item.parser_id for item in snapshot.parsers),
        "at": utc_datetime().isoformat(),
    })
    with runtime.session_scope() as session:
        session.execute(pg_insert(MetadataRecord).values(
            key=BASELINE_KEY,
            value=value,
        ).on_conflict_do_update(index_elements=[MetadataRecord.key], set_={"value": value}))


def _new_parser_ids(snapshot, baseline: dict) -> list[str]:
    previous = set(baseline.get("parser_ids", []))
    return sorted(item.parser_id for item in snapshot.parsers if item.parser_id not in previous)


def _run_once(snapshot, new_parser_ids: list[str], *, trigger: str, model=None, runtime_run_id: str | None = None) -> dict:
    settings = Settings.from_env(require_database=False)
    analysis_id = uuid4().hex
    retention = settings.analysis_retention_per_status
    traces = observation_traces.list_latest(per_status=retention, include_content=True)
    open_feedback = runtime.list_feedback("open", agent="parser", inbox=True)
    selected_feedback = open_feedback[:settings.analysis_max_open_feedback]
    trace_ids = [item["trace_id"] for item in traces]
    feedback_ids = [item["id"] for item in selected_feedback]
    evidence_input = {
        "base_release": snapshot.version,
        "runtime_run_id": runtime_run_id,
        "new_parser_ids": new_parser_ids,
        "trace_scope": f"latest_{retention}_succeeded_plus_{retention}_failed",
        "traces": [project_trace(item) for item in traces],
        "open_feedback": [project_feedback(item) for item in selected_feedback],
        "open_feedback_total": len(open_feedback),
        "open_feedback_complete": len(selected_feedback) == len(open_feedback),
    }
    with runtime.session_scope() as session:
        analysis_repository.create_run(
            session,
            analysis_id,
            trigger=trigger,
            base_release=snapshot.version,
            parser_ids=[item.parser_id for item in snapshot.parsers],
            new_parser_ids=new_parser_ids,
            trace_ids=trace_ids,
            feedback_ids=feedback_ids,
            runtime_run_id=runtime_run_id,
        )
    metrics = make_model_metrics()
    try:
        if model is None:
            from parser_agent.agent.model import make_model

            model = make_model()
        system = trace_analysis_system_prompt()
        response = model.invoke([
            SystemMessage(content=system),
            HumanMessage(content=json.dumps(evidence_input, ensure_ascii=False)),
        ])
        record_model_metrics(metrics, response)
        content = response.content if isinstance(response.content, str) else json.dumps(response.content, ensure_ascii=False)
        findings = parse_findings(
            content,
            trace_ids=set(trace_ids),
            feedback_ids=set(feedback_ids),
        )
        report = {
            "read_only": True,
            "prompt_version": TRACE_ANALYSIS_PROMPT_VERSION,
            "prompt_sha256": prompt_hash(system),
            "input": evidence_input,
            "findings": [item.model_dump(mode="json") for item in findings],
        }
        with runtime.session_scope() as session:
            analysis_repository.put_findings(session, analysis_id, findings)
            run = analysis_repository.finish_run(
                session,
                analysis_id,
                status="succeeded",
                report=report,
                metrics=metrics,
            )
        return {"ok": True, "due": True, "leader": True, "run": run}
    except Exception as error:
        code = str(error) if str(error) in {
            "trace_analysis_invalid_response", "trace_analysis_unknown_evidence",
        } else type(error).__name__
        report = {"read_only": True, "input": evidence_input, "findings": []}
        with runtime.session_scope() as session:
            run = analysis_repository.finish_run(
                session,
                analysis_id,
                status="failed",
                report=report,
                metrics=metrics,
                error=code,
            )
        return {"ok": False, "due": True, "leader": True, "run": run}


def maybe_run(
    *,
    trigger: str = "automatic",
    threshold: int | None = None,
    force: bool = False,
    model=None,
    runtime_run_id: str | None = None,
) -> dict:
    """Run after the configured number of new parser IDs; never advance baseline after failure."""
    threshold = (
        Settings.from_env(require_database=False).analysis_threshold if threshold is None else threshold
    )
    if threshold < 1:
        raise ValueError("trace_analysis_threshold_positive")
    with Session(runtime.engine()) as lock_session:
        if not try_advisory_lock(lock_session, ANALYSIS_LOCK):
            return {"ok": True, "due": False, "leader": False}
        try:
            snapshot = runtime.load_active()
            baseline = _read_baseline()
            new_parser_ids = _new_parser_ids(snapshot, baseline)
            if not force and len(new_parser_ids) < threshold:
                return {
                    "ok": True,
                    "due": False,
                    "leader": True,
                    "new_parser_ids": new_parser_ids,
                    "threshold": threshold,
                }
            result = _run_once(snapshot, new_parser_ids, trigger=trigger, model=model, runtime_run_id=runtime_run_id)
            if result["ok"]:
                _save_baseline(snapshot)
            return {**result, "new_parser_ids": new_parser_ids, "threshold": threshold}
        finally:
            advisory_unlock(lock_session, ANALYSIS_LOCK)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="Analyze even without five new parser IDs")
    parser.add_argument("--trigger", default="manual")
    add_target_mode_argument(parser)
    args = parser.parse_args()
    standalone_target_mode(args.target_mode)
    print(json.dumps(maybe_run(trigger=args.trigger, force=args.force), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
