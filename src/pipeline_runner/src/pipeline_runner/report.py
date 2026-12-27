"""Run reports: deterministic replay comparison, open-feedback check, utilization."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pipeline_runner.client import AgentClient
from pipeline_runner.journal import Journal


def replay_report(journal: Journal, baseline: dict[int, dict[str, Any]], results: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Compare fresh deterministic results with the baseline journal (hash-level)."""
    mismatches: list[dict[str, Any]] = []
    checked = 0
    for line_number, baseline_event in baseline.items():
        result = results.get(line_number)
        if result is None:
            mismatches.append({"line_number": line_number, "kind": "missing_in_replay"})
            continue
        checked += 1
        for kind in ("parse_hash", "normalized_hash", "event_hash"):
            if baseline_event.get(kind) != result.get(kind):
                mismatches.append({"line_number": line_number, "kind": kind})
    return {
        "baseline_lines": len(baseline),
        "replayed_lines": len(results),
        "checked": checked,
        "mismatches": mismatches[:100],
        "mismatch_count": len(mismatches),
        "deterministic": not mismatches and len(baseline) == len(results),
    }


async def feedback_report(clients: list[AgentClient]) -> dict[str, Any]:
    """Open feedback per agent; zero open feedback is part of the run criterion."""
    report: dict[str, Any] = {}
    ok = True
    for client in clients:
        items = await client.open_feedback()
        entry: dict[str, Any] = {
            "open": len(items),
            "items": [
                {key: item.get(key) for key in ("id", "category", "summary", "blocking")}
                for item in items[:20]
            ],
        }
        report[client.name] = entry
        ok = ok and len(items) == 0
    report["ok"] = ok
    return report


def utilization_report(tracker_stats: dict[str, Any], budget: int) -> dict[str, Any]:
    """Actual LLM concurrency against the configured budget."""
    stats = dict(tracker_stats)
    stats["budget"] = budget
    stats["utilization_percent"] = round(100 * float(stats.get("avg_concurrent", 0)) / budget, 1)
    return stats


def file_summary(run_summaries: list[dict[str, Any]], replay: dict[str, Any], feedback: dict[str, Any]) -> dict[str, Any]:
    ok = all(summary.get("ok") for summary in run_summaries) and replay.get("deterministic", False) and feedback.get("ok", False)
    return {
        "ok": ok,
        "runs": [
            {key: summary[key] for key in (
                "file", "families_total", "families_ok", "lines_total", "covered", "normalized", "mapped",
                "llm_calls", "uncovered_lines", "ambiguous_lines", "concurrency",
            ) if key in summary}
            for summary in run_summaries
        ],
        "replay": replay,
        "feedback": feedback,
    }


def result_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
