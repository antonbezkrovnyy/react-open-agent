import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time

from parser_agent.config import Settings
from parser_agent.services import feedback
from parser_agent.services.runtime import runtime
from parser_agent.agent.cli import make_agent
from parser_agent.agent.modes import add_target_mode_argument, standalone_target_mode
from parser_agent.agent.metrics import make_model_metrics
from parser_agent.agent.observation import run_observation
from parser_agent.engine import execute_observation


def append_progress(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({
            "at": datetime.now(timezone.utc).isoformat(),
            **event,
        }, ensure_ascii=False) + "\n")
        stream.flush()


def metrics_delta(before: dict, after: dict) -> dict:
    return {
        key: after[key] - before[key]
        for key in ("model_calls", "input_tokens", "output_tokens", "total_tokens")
    }


def main() -> None:
    settings = Settings.from_env(require_database=False)
    parser = argparse.ArgumentParser(description="Parser Registry research and replay")
    parser.add_argument("file", type=Path)
    parser.add_argument("--run-name", default=settings.run_name)
    parser.add_argument("--start-line", type=int)
    parser.add_argument("--end-line", type=int)
    parser.add_argument("--reset-progress", action="store_true")
    add_target_mode_argument(parser)
    args = parser.parse_args()
    selected_mode = standalone_target_mode(args.target_mode)
    if selected_mode == "mp":
        from parser_agent.entrypoints import mp_corpus

        return mp_corpus.main()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.run_name):
        parser.error("run-name может содержать только буквы, цифры, _ и -")
    progress_path = Path("tmp") / f"{args.run_name}.progress.jsonl"
    if args.reset_progress:
        progress_path.unlink(missing_ok=True)
    source_lines = [line for line in args.file.read_text(encoding="utf-8").splitlines() if line.strip()]
    source_total = len(source_lines)
    start_line = args.start_line or 1
    end_line = args.end_line or source_total
    if not 1 <= start_line <= end_line <= source_total:
        parser.error("требуется 1 <= start-line <= end-line <= source_total")
    lines = source_lines[start_line - 1:end_line]
    prior_researched = 0
    if progress_path.exists():
        for line in progress_path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if start_line <= event.get("line", 0) <= end_line:
                prior_researched += event.get("status") == "researched"

    snapshot = runtime.load_active()
    dream_auto = settings.dream_auto
    dream_apply_auto = settings.dream_apply_auto
    dream_threshold = settings.dream_review_parsers
    model_metrics = make_model_metrics()
    agent = None
    started = time.monotonic()
    covered = 0
    researched = 0
    failures = []
    observation_metrics = []
    analysis_reports = []

    open_feedback = runtime.list_feedback("open")

    def refresh_feedback() -> None:
        nonlocal open_feedback
        open_feedback = runtime.list_feedback("open")

    def fail(index: int, raw: str, category: str, error: str) -> None:
        saved = feedback.runner_problem(
            agent="parser",
            category=category,
            message=f"Строка {index}: {error}",
            evidence=[raw],
        )
        failures.append({"line": index, "raw": raw, "category": category, "error": error, "feedback_id": saved["id"]})
        refresh_feedback()
        append_progress(progress_path, {
            "line": index, "status": "failed", "raw": raw,
            "failure": failures[-1],
        })

    def recover(raw: str) -> None:
        nonlocal open_feedback
        matched = [item for item in open_feedback if raw in item["evidence"]]
        for item in matched:
            runtime.resolve_feedback(item["id"], "RAW покрывается active Registry Release.")
        if matched:
            resolved_ids = {item["id"] for item in matched}
            open_feedback = [item for item in open_feedback if item["id"] not in resolved_ids]
        for failure in failures:
            if failure["raw"] == raw:
                failure["recovered"] = True

    for offset, raw in enumerate(lines):
        index = start_line + offset
        try:
            selected = execute_observation(snapshot, raw)
        except Exception as error:
            fail(index, raw, "dispatch_failed", f"{type(error).__name__}: {error}")
            continue
        if selected["dispatch_status"] == "covered":
            covered += 1
            recover(raw)
            result = selected["result"]
            append_progress(progress_path, {
                "line": index, "status": "covered", "raw": raw,
                "parser_id": selected["parser_id"], "captures": result["captures"],
                "residual": result["residual"],
            })
            print(f"[{index}/{source_total}] COVERED {selected['parser_id']}", flush=True)
            continue
        if selected["dispatch_status"] == "ambiguous":
            fail(index, raw, "ambiguous_parser", "multiple_parsers_matched")
            continue
        if agent is None:
            from parser_agent.services.semantic import preflight
            semantic_preflight = preflight()
            if not semantic_preflight["ok"]:
                raise RuntimeError(f"semantic_preflight_failed:{semantic_preflight}")
        before = dict(model_metrics)
        trace_metrics = {}
        try:
            if agent is None:
                agent = make_agent(selected_mode)
            response, research_id = run_observation(
                agent,
                raw,
                show_response=False,
                show_tools=True,
                compact_tools=True,
                model_metrics=model_metrics,
                diagnosis=selected.get("diagnosis"),
                trace_context={"line": index, "run_name": args.run_name, "target_mode": selected_mode},
                trace_metrics=trace_metrics,
                target_mode=selected_mode,
            )
            snapshot = runtime.load_active()
            if dream_auto or dream_apply_auto:
                from parser_agent.entrypoints import dream_runner

                scheduled = dream_runner.maybe_run(
                    trigger="corpus",
                    apply=dream_apply_auto,
                    threshold=dream_threshold,
                    target_mode=selected_mode,
                )
                if scheduled["due"]:
                    print(f"[{index}/{source_total}] DREAM {json.dumps(scheduled, ensure_ascii=False)}", flush=True)
            researched += 1
            from parser_agent.entrypoints import trace_analysis

            analysis = trace_analysis.maybe_run(trigger="corpus")
            if analysis["due"]:
                run = analysis["run"]
                analysis_reports.append({
                    "analysis_id": run["analysis_id"],
                    "status": run["status"],
                    "error": run["error"],
                })
                print(f"[{index}/{source_total}] TRACE_ANALYSIS {run['status']} {run['analysis_id']}", flush=True)
            metric = metrics_delta(before, model_metrics)
            observation_metrics.append({"line": index, "research_id": research_id, "metrics": metric, "trace": trace_metrics})
            append_progress(progress_path, {
                "line": index, "status": "researched", "raw": raw,
                "research_id": research_id, "parser_id": response.parser_id,
                "model_metrics": metric, "trace": trace_metrics,
            })
            print(f"[{index}/{source_total}] RESEARCHED {response.parser_id}", flush=True)
        except Exception as error:
            fail(index, raw, "research_failed", f"{type(error).__name__}: {error}")

    uncovered = []
    ambiguous = []
    usage = {}
    for offset, raw in enumerate(lines):
        index = start_line + offset
        try:
            selected = execute_observation(snapshot, raw)
        except Exception as error:
            fail(index, raw, "verification_failed", f"{type(error).__name__}: {error}")
            continue
        if selected["dispatch_status"] == "covered":
            usage[selected["parser_id"]] = usage.get(selected["parser_id"], 0) + 1
            recover(raw)
        elif selected["dispatch_status"] == "ambiguous":
            ambiguous.append(index)
            fail(index, raw, "ambiguous_parser", "multiple_parsers_matched")
        else:
            uncovered.append(index)
            fail(index, raw, "uncovered_raw", "no_parser_matched")

    unresolved = [item for item in failures if not item.get("recovered")]
    counts = runtime.counts()
    summary = {
        "file": str(args.file),
        "run_name": args.run_name,
        "registry_format": "bricks-v1",
        "database": "postgresql",
        "target_mode": selected_mode,
        "total_lines": len(lines),
        "source_start_line": start_line,
        "source_end_line": end_line,
        "covered_without_model": len(lines) - prior_researched - researched,
        "researched_with_model": prior_researched + researched,
        "covered_this_run": covered,
        "researched_this_run": researched,
        "metrics_scope": "current_run",
        "parser_ok": bool(snapshot.version and not uncovered and not ambiguous and not unresolved and not counts["blocking_feedback"]),
        "uncovered_lines": uncovered,
        "ambiguous_lines": ambiguous,
        "failures": failures,
        **counts,
        "usage": usage,
        "research_results": runtime.research_count(),
        "observation_metrics": observation_metrics,
        "trace_analysis_runs": analysis_reports,
        **model_metrics,
        "duration_seconds": round(time.monotonic() - started, 3),
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }
    if dream_auto or dream_apply_auto:
        from parser_agent.entrypoints import dream_runner

        dream = dream_runner.maybe_run(
            trigger="corpus",
            apply=dream_apply_auto,
            raws=lines,
            threshold=dream_threshold,
            force=True,
            target_mode=selected_mode,
        )
        dream_path = Path("tmp") / f"{args.run_name}.dream.json"
        dream_path.write_text(json.dumps(dream, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        summary["dream"] = {
            "path": str(dream_path),
            "ok": dream["ok"],
            "runs": dream["runs"],
        }
    maintenance_ok = dream["ok"] if (dream_auto or dream_apply_auto) else True
    summary["maintenance_ok"] = maintenance_ok
    summary["ok"] = summary["parser_ok"] and maintenance_ok
    mode = "initial" if researched else "replay"
    summary_path = Path("tmp") / f"{args.run_name}.{mode}.summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    append_progress(progress_path, {"status": "completed", "mode": mode, "summary": summary})
    print(f"COMPLETE {json.dumps(summary, ensure_ascii=False)}", flush=True)
    if not summary["ok"]:
        raise RuntimeError(f"corpus_acceptance_failed:{summary_path}")


if __name__ == "__main__":
    main()
