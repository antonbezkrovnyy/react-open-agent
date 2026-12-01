import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time

import agent
import corpus
import dag_adapter
import storage


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, payload: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    for attempt in range(50):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(0.05)


def append_progress(path: Path, event: dict) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"at": utcnow(), **event}, ensure_ascii=False, default=str) + "\n")
        stream.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="Research one diagnosis group in an isolated Registry.")
    parser.add_argument("--job", type=Path, required=True)
    args = parser.parse_args()
    job = json.loads(args.job.read_text(encoding="utf-8"))
    os.environ["RESEARCH_DB"] = job["database"]
    status_path = Path(job["status_path"])
    candidate_path = Path(job["candidate_path"])
    progress_path = Path(job["progress"])
    group_id = job["group_id"]
    metrics = agent.make_model_metrics()
    started = time.monotonic()
    by_line = {source["line"]: source["raw"] for source in job["lines"]}
    ordered_lines = list(dict.fromkeys([
        *job.get("representative_lines", []),
        *sorted(by_line),
    ]))
    model_agent = agent.make_agent()
    status = {
        "group_id": group_id,
        "status": "researching",
        "attempt": job["attempt"],
        "pid": os.getpid(),
        "heartbeat_at": utcnow(),
        "current_line": None,
    }
    write_json(status_path, status)
    observations = []
    try:
        for line in ordered_lines:
            raw = by_line[line]
            status["current_line"] = line
            status["heartbeat_at"] = utcnow()
            write_json(status_path, status)
            before = dict(metrics)
            matches = corpus.matching_parsers(raw, dispatch="dag")
            if matches and not corpus.ambiguous_family_matches(matches):
                append_progress(progress_path, {
                    "group_id": group_id,
                    "line": line,
                    "status": "covered",
                    "matches": matches,
                    "raw": raw,
                })
                continue
            trace_metrics = {}
            response, research_id = agent.run_observation(
                model_agent,
                raw,
                show_response=False,
                show_tools=True,
                compact_tools=True,
                model_metrics=metrics,
                diagnosis=dag_adapter.diagnose(raw),
                trace_context={"group_id": group_id, "line": line, "attempt": job["attempt"]},
                trace_metrics=trace_metrics,
            )
            observation = {
                "group_id": group_id,
                "line": line,
                "status": "researched",
                "research_id": research_id,
                "metrics": {
                    key: metrics[key] - before[key]
                    for key in ("model_calls", "input_tokens", "output_tokens", "total_tokens")
                },
                "trace": trace_metrics,
                "raw": raw,
            }
            observations.append(observation)
            append_progress(progress_path, observation)
        uncovered = []
        ambiguous = []
        for line, raw in by_line.items():
            matches = corpus.matching_parsers(raw, dispatch="dag")
            if corpus.ambiguous_family_matches(matches):
                ambiguous.append(line)
            elif not matches:
                uncovered.append(line)
        revisions = storage.list_parser_revisions()
        candidate = {
            "group_id": group_id,
            "attempt": job["attempt"],
            "status": "candidate" if not uncovered and not ambiguous else "failed",
            "database": job["database"],
            "base_registry_hash": job.get("base_registry_hash"),
            "observations": observations,
            "uncovered_lines": sorted(uncovered),
            "ambiguous_lines": sorted(ambiguous),
            "families": len({item["family_id"] for item in revisions}),
            "parser_revisions": len(revisions),
            "metrics": metrics,
            "duration_seconds": round(time.monotonic() - started, 3),
            "completed_at": utcnow(),
        }
        write_json(candidate_path, candidate)
        status["status"] = candidate["status"]
        status["heartbeat_at"] = utcnow()
        write_json(status_path, status)
        if uncovered or ambiguous:
            raise RuntimeError(f"worker acceptance failed: uncovered={uncovered}, ambiguous={ambiguous}")
    except Exception as error:
        failure = {
            "group_id": group_id,
            "attempt": job["attempt"],
            "status": "failed",
            "error": f"{type(error).__name__}: {error}",
            "database": job["database"],
            "observations": observations,
            "metrics": metrics,
            "duration_seconds": round(time.monotonic() - started, 3),
            "completed_at": utcnow(),
        }
        write_json(candidate_path, failure)
        status["status"] = "failed"
        status["error"] = failure["error"]
        status["heartbeat_at"] = utcnow()
        write_json(status_path, status)
        raise


if __name__ == "__main__":
    main()
