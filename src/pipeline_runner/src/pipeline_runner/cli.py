"""CLI entrypoints: authoring run, deterministic replay, per-file verification."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from pipeline_runner.client import AgentClient, ExponentialBackoff
from pipeline_runner.config import Settings
from pipeline_runner.corpus import load_corpus
from pipeline_runner.journal import Journal
from pipeline_runner.orchestrator import ConcurrencyTracker, Orchestrator
from pipeline_runner.report import feedback_report, file_summary, replay_report, utilization_report


@dataclass
class FileRun:
    """Typed result of one corpus pass; journal carries resume/evidence state."""

    summary: dict[str, object]
    journal: Journal
    tracker: ConcurrencyTracker


def _build_clients(settings: Settings) -> tuple[AgentClient, AgentClient, AgentClient]:
    backoff = ExponentialBackoff(settings.backoff_base_seconds, settings.backoff_max_seconds)
    parser = AgentClient(
        "parser", settings.parser_url, settings.parser_bearer_token,
        settings.call_timeout_seconds, settings.research_timeout_seconds, backoff, settings.max_call_retries,
    )
    normalization = AgentClient(
        "normalization", settings.normalization_url, settings.normalization_bearer_token,
        settings.call_timeout_seconds, settings.research_timeout_seconds, backoff, settings.max_call_retries,
    )
    taxonomy = AgentClient(
        "taxonomy", settings.taxonomy_url, settings.taxonomy_bearer_token,
        settings.call_timeout_seconds, settings.research_timeout_seconds, backoff, settings.max_call_retries,
    )
    return parser, normalization, taxonomy


async def _run_file(
    settings: Settings,
    corpus_path: Path,
    *,
    authoring: bool,
    run_id: str,
) -> FileRun:
    parser, normalization, taxonomy = _build_clients(settings)
    journal = Journal(Path(settings.journal_dir) / f"{run_id}.journal.jsonl")
    try:
        corpus = load_corpus(corpus_path)
        orchestrator = Orchestrator(settings, parser, normalization, taxonomy, journal, run_id)
        summary = await orchestrator.run_corpus(corpus, authoring=authoring)
        return FileRun(summary=summary, journal=journal, tracker=orchestrator.tracker)
    finally:
        await parser.aclose()
        await normalization.aclose()
        await taxonomy.aclose()


async def _verify(
    settings: Settings,
    corpus_path: Path,
    run_id: str,
) -> dict[str, object]:
    """Authoring pass + deterministic replay pass + zero-feedback check for one file."""
    authoring_run = await _run_file(settings, corpus_path, authoring=True, run_id=run_id)
    baseline = authoring_run.journal.line_results()

    replay_id = f"{run_id}-replay"
    replay_run = await _run_file(settings, corpus_path, authoring=False, run_id=replay_id)
    results: dict[int, dict[str, object]] = {}
    for event in replay_run.journal.events():
        if event.get("event") == "line_result":
            results[event["line_number"]] = event

    replay = replay_report(authoring_run.journal, baseline, results)
    parser, normalization, taxonomy = _build_clients(settings)
    try:
        feedback = await feedback_report([parser, normalization, taxonomy])
    finally:
        await parser.aclose()
        await normalization.aclose()
        await taxonomy.aclose()

    report = file_summary([authoring_run.summary], replay, feedback)
    report["utilization"] = utilization_report(authoring_run.tracker.stats(), settings.concurrency)
    return report


def main(argv: list[str] | None = None) -> int:
    argument_parser = argparse.ArgumentParser(prog="pipeline-runner", description=__doc__)
    sub = argument_parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="one authoring or replay pass over a corpus file")
    run.add_argument("file", type=Path)
    run.add_argument("--replay", action="store_true", help="deterministic pass without LLM authoring")
    run.add_argument("--run-id", default=None)

    verify = sub.add_parser("verify", help="authoring + deterministic replay + zero-feedback verification")
    verify.add_argument("file", type=Path)
    verify.add_argument("--run-id", default=None)

    args = argument_parser.parse_args(argv)
    settings = Settings.from_env()
    run_id = args.run_id or uuid.uuid4().hex[:12]

    if args.command == "run":
        run_result = asyncio.run(_run_file(settings, args.file, authoring=not args.replay, run_id=run_id))
        print(json.dumps(run_result.summary, ensure_ascii=False, indent=2, sort_keys=True, default=str))
        return 0 if run_result.summary.get("ok") else 1
    report = asyncio.run(_verify(settings, args.file, run_id))
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
