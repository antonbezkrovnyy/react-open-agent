"""Minimal real-LLM smoke: every agent persists AIMessage into its owning DB before final status."""

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp"
os.environ["PARSER_DATABASE_URL"] = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test"
os.environ["NORMALIZATION_DATABASE_URL"] = f"sqlite:///{TMP / 'durable-live-normalization.db'}"
os.environ["TAXONOMY_DATABASE_URL"] = f"sqlite:///{TMP / 'durable-live-taxonomy.db'}"


def run_parser() -> dict:
    from parser_agent.agent.model import make_model
    from parser_agent.services import observation_traces

    path = TMP / "durable-live-parser.jsonl"
    path.unlink(missing_ok=True)
    recorder = observation_traces.durable_trajectory(path, {"case_id": "live-parser"}, {
        "case_id": "live-parser",
        "runtime_run_id": "a" * 32,
    })
    response = make_model().invoke("Reply with exactly OK")
    recorder.record_message("agent", response)
    during = observation_traces.get(recorder.trace_id)
    assert during["status"] == "running" and "OK" in during["content"]
    recorder.close()
    observation_traces.save_from_file(
        trace_id=recorder.trace_id,
        case_id="live-parser",
        status="succeeded",
        path=path,
        start_offset=0,
    )
    return {"trace_id": recorder.trace_id, "during": during["status"], "after": "succeeded"}


def run_normalization() -> dict:
    from normalization_agent.agent.model import make_model
    from normalization_agent.services import traces as trace_service

    path = TMP / "durable-live-normalization.jsonl"
    path.unlink(missing_ok=True)
    recorder = trace_service.durable_trajectory(path, {"parser_id": "custom.event"}, {
        "runtime_run_id": "b" * 32,
        "case_id": "live-normalization",
        "research_id": None,
        "parser_id": "custom.event",
        "parser_release": 1,
        "normalization_release": 1,
    })
    response = make_model().invoke("Reply with exactly OK")
    recorder.record_message("agent", response)
    during = trace_service.get(recorder.trace_id)
    assert during["status"] == "running" and "OK" in during["content"]
    recorder.close()
    trace_service.save_from_file(
        trace_id=recorder.trace_id,
        path=path,
        runtime_run_id="b" * 32,
        case_id="live-normalization",
        research_id=None,
        parser_id="custom.event",
        status="succeeded",
        parser_release=1,
        normalization_release=1,
        retention=5,
    )
    return {"trace_id": recorder.trace_id, "during": during["status"], "after": "succeeded"}


def run_taxonomy() -> dict:
    from taxonomy_agent.agent.model import make_model
    from taxonomy_agent.services.durable_traces import durable_trajectory
    from taxonomy_agent.services import traces as trace_service

    path = TMP / "durable-live-taxonomy.jsonl"
    path.unlink(missing_ok=True)
    recorder = durable_trajectory(path, {"parser_id": "custom.event"}, {
        "runtime_run_id": "c" * 32,
        "case_id": "live-taxonomy",
        "research_id": None,
        "parser_id": "custom.event",
        "parser_release": 1,
        "normalization_release": 1,
        "taxonomy_release": 1,
    })
    response = make_model().invoke("Reply with exactly OK")
    recorder.record_message("agent", response)
    during = trace_service.get(recorder.trace_id)
    assert during["status"] == "running" and "OK" in during["content"]
    recorder.close()
    trace_service.save_from_file(
        trace_id=recorder.trace_id,
        path=path,
        runtime_run_id="c" * 32,
        case_id="live-taxonomy",
        research_id=None,
        parser_id="custom.event",
        status="succeeded",
        parser_release=1,
        normalization_release=1,
        taxonomy_release=1,
        retention=5,
    )
    return {"trace_id": recorder.trace_id, "during": during["status"], "after": "succeeded"}


def main() -> None:
    report = {
        "parser": run_parser(),
        "normalization": run_normalization(),
        "taxonomy": run_taxonomy(),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
