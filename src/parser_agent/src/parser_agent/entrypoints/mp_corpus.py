"""XP-only Cisco corpus research and official replay, without Native Registry."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time

from parser_agent.config import Settings
from parser_agent.services import feedback
from parser_agent.services.mp import cases as mp_cases, runtime as mp_runtime
from parser_agent.services.runtime import runtime
from parser_agent.agent.cli import make_agent
from parser_agent.agent.metrics import make_model_metrics
from parser_agent.agent.observation import run_observation


def append_progress(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), **event}, ensure_ascii=False) + "\n")
        stream.flush()


def metrics_delta(before: dict, after: dict) -> dict:
    return {
        key: after[key] - before[key]
        for key in ("model_calls", "input_tokens", "output_tokens", "total_tokens")
    }


def main() -> None:
    settings = Settings.from_env(require_database=False)
    parser = argparse.ArgumentParser(description="XP-only Parser research and official replay")
    parser.add_argument("file", type=Path)
    parser.add_argument("--run-name", default=settings.run_name)
    parser.add_argument("--target-mode", choices=["mp"], default="mp")
    parser.add_argument("--start-line", type=int)
    parser.add_argument("--end-line", type=int)
    parser.add_argument("--reset-progress", action="store_true")
    args = parser.parse_args()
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

    model_metrics = make_model_metrics()
    agent = None
    started = time.monotonic()
    covered = 0
    researched = 0
    failures = []
    observation_metrics = []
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
        append_progress(progress_path, {"line": index, "status": "failed", "raw": raw, "failure": failures[-1]})

    def recover(raw: str) -> None:
        nonlocal open_feedback
        matched = [item for item in open_feedback if raw in item["evidence"]]
        for item in matched:
            runtime.resolve_feedback(item["id"], "RAW нормализуется через validated XP formula.")
        if matched:
            resolved_ids = {item["id"] for item in matched}
            open_feedback = [item for item in open_feedback if item["id"] not in resolved_ids]
        for failure in failures:
            if failure["raw"] == raw:
                failure["recovered"] = True

    def cover(index: int, raw: str, selected: dict) -> None:
        nonlocal covered
        covered += 1
        recover(raw)
        append_progress(progress_path, {
            "line": index,
            "status": "covered",
            "raw": raw,
            "parser_id": selected["parser_id"],
            "case_id": selected["case_id"],
            "observation": selected["observation"],
        })
        print(f"[{index}/{source_total}] XP_COVERED {selected['parser_id']}", flush=True)

    def replay_offsets(offsets: list[int], failure_category: str) -> dict[int, dict]:
        if not offsets:
            return {}
        try:
            selected = mp_runtime.execute_observations([lines[offset] for offset in offsets])
        except Exception as error:
            for offset in offsets:
                index = start_line + offset
                fail(index, lines[offset], failure_category, f"{type(error).__name__}: {error}")
            return {}
        return dict(zip(offsets, selected, strict=True))

    def reject_non_unknown(offset: int, selected: dict) -> bool:
        if selected["status"] == "unknown":
            return False
        index = start_line + offset
        fail(
            index,
            lines[offset],
            "ambiguous_parser" if selected["status"] == "ambiguous" else "dispatch_failed",
            selected["status"],
        )
        return True

    for batch_start in range(0, len(lines), 100):
        offsets = list(range(batch_start, min(batch_start + 100, len(lines))))
        selected = replay_offsets(offsets, "dispatch_failed")
        unknown = []
        for offset in offsets:
            result = selected.get(offset)
            if result is None:
                continue
            index = start_line + offset
            if result["ok"]:
                cover(index, lines[offset], result)
            elif reject_non_unknown(offset, result):
                continue
            else:
                unknown.append(offset)

        while unknown:
            offset = unknown.pop(0)
            index = start_line + offset
            raw = lines[offset]
            before = dict(model_metrics)
            trace_metrics = {}
            try:
                if agent is None:
                    agent = make_agent("mp")
                response, case_id = run_observation(
                    agent,
                    raw,
                    show_response=False,
                    show_tools=True,
                    compact_tools=True,
                    model_metrics=model_metrics,
                    trace_context={"line": index, "run_name": args.run_name, "target_mode": "mp"},
                    trace_metrics=trace_metrics,
                    target_mode="mp",
                )
                if response.decision == "unknown" or not response.parser_id:
                    raise RuntimeError("authoring_incomplete")
                researched += 1
                metric = metrics_delta(before, model_metrics)
                observation_metrics.append({"line": index, "case_id": case_id, "metrics": metric, "trace": trace_metrics})
                append_progress(progress_path, {
                    "line": index,
                    "status": "researched",
                    "raw": raw,
                    "case_id": case_id,
                    "parser_id": response.parser_id,
                    "formula_sha256": response.formula_sha256,
                    "model_metrics": metric,
                    "trace": trace_metrics,
                })
                print(f"[{index}/{source_total}] XP_RESEARCHED {response.parser_id}", flush=True)
            except Exception as error:
                fail(index, raw, "research_failed", f"{type(error).__name__}: {error}")

            selected = replay_offsets(unknown, "dispatch_failed")
            remaining = []
            for pending in unknown:
                result = selected.get(pending)
                if result is None:
                    continue
                if result["ok"]:
                    cover(start_line + pending, lines[pending], result)
                elif reject_non_unknown(pending, result):
                    continue
                else:
                    remaining.append(pending)
            unknown = remaining

    uncovered = []
    ambiguous = []
    usage = {}
    verified = replay_offsets(list(range(len(lines))), "verification_failed")
    for offset, raw in enumerate(lines):
        index = start_line + offset
        selected = verified.get(offset)
        if selected is None:
            continue
        if selected["ok"]:
            usage[selected["parser_id"]] = usage.get(selected["parser_id"], 0) + 1
            recover(raw)
        elif selected["status"] == "ambiguous":
            ambiguous.append(index)
            fail(index, raw, "ambiguous_parser", "multiple_formulas_normalized")
        elif selected["status"] == "error":
            fail(index, raw, "verification_failed", selected.get("error", "error"))
        else:
            uncovered.append(index)
            fail(index, raw, "uncovered_raw", "no_formula_normalized")

    unresolved = [item for item in failures if not item.get("recovered")]
    candidates = mp_cases.validated_candidates()
    blocking_feedback = len(runtime.list_feedback("open"))
    summary = {
        "file": str(args.file),
        "run_name": args.run_name,
        "target_mode": "mp",
        "runtime": "official_rcc_normalizer_cli",
        "replay_batch_size": 100,
        "external_acceptance": "not_run",
        "total_lines": len(lines),
        "source_start_line": start_line,
        "source_end_line": end_line,
        "covered_without_model": len(lines) - prior_researched - researched,
        "researched_with_model": prior_researched + researched,
        "covered_this_run": covered,
        "researched_this_run": researched,
        "metrics_scope": "current_run",
        "parser_ok": bool(candidates and not uncovered and not ambiguous and not unresolved and not blocking_feedback),
        "uncovered_lines": uncovered,
        "ambiguous_lines": ambiguous,
        "failures": failures,
        "validated_formulas": len(candidates),
        "families": len({item["family"] for item in candidates}),
        "parsers": len({item["parser_id"] for item in candidates}),
        "blocking_feedback": blocking_feedback,
        "usage": usage,
        "observation_metrics": observation_metrics,
        **model_metrics,
        "duration_seconds": round(time.monotonic() - started, 3),
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }
    summary["ok"] = summary["parser_ok"]
    mode = "initial" if researched else "replay"
    summary_path = Path("tmp") / f"{args.run_name}.{mode}.summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    append_progress(progress_path, {"status": "completed", "mode": mode, "summary": summary})
    print(f"COMPLETE {json.dumps(summary, ensure_ascii=False)}", flush=True)
    if not summary["ok"]:
        raise RuntimeError(f"corpus_acceptance_failed:{summary_path}")


if __name__ == "__main__":
    main()
