"""CLI for durable Native/MP Taxonomy Dream review/apply and autonomous watch."""

import argparse
import json
import time

from taxonomy_agent.entrypoints import dream_runner
from taxonomy_agent.services.dream import get_dream_artifact, get_dream_run, list_dream_artifacts, list_dream_runs


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("native", "mp"), default="native")
    parser.add_argument("--taxonomy", choices=("mp_siem_8.0", "mp_siem_28.0"), default=None)
    parser.add_argument("--trigger", default="manual")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true", help="Bypass due and retry-time guards")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=60)
    parser.add_argument("--max-age-seconds", type=int, default=86400)
    parser.add_argument("--review-mappings", type=int, default=1)
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--stale-after-seconds", type=int, default=3600)
    parser.add_argument("--pinned", action="store_true")
    parser.add_argument("--list", action="store_true", help="List runs without scheduling work")
    parser.add_argument("--show", default="", help="Read one exact Dream run")
    parser.add_argument("--artifacts", default="", help="List artifact metadata for one run")
    parser.add_argument("--artifact", nargs=2, metavar=("RUN_ID", "KIND"), help="Read one decoded artifact")
    parser.add_argument("--status", default=None)
    parser.add_argument("--limit", type=int, default=50)
    return parser


def _run(args: argparse.Namespace) -> dict:
    return dream_runner.maybe_run(
        registry_mode=args.mode,
        taxonomy=args.taxonomy,
        trigger=args.trigger,
        apply=args.apply,
        threshold=args.review_mappings,
        max_age_seconds=args.max_age_seconds,
        max_attempts=args.max_attempts,
        force=args.force,
        pinned=args.pinned,
        lease_seconds=args.stale_after_seconds,
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    values = (args.interval_seconds, args.max_age_seconds, args.review_mappings, args.max_attempts,
              args.stale_after_seconds, args.limit)
    if any(value < 1 for value in values):
        parser.error("interval, age, thresholds, attempts, lease and limit must be positive")
    if args.artifact:
        result = get_dream_artifact(*args.artifact)
    elif args.artifacts:
        result = {"ok": True, "items": list_dream_artifacts(args.artifacts)}
    elif args.show:
        result = get_dream_run(args.show)
    elif args.list:
        result = {"ok": True, "items": list_dream_runs(args.status, args.limit)}
    elif args.watch:
        args.trigger = "watch"
        while True:
            report = _run(args)
            if report["due"]:
                print(json.dumps(report, ensure_ascii=False, indent=2, default=str), flush=True)
            try:
                time.sleep(args.interval_seconds)
            except KeyboardInterrupt:
                break
        return 0
    else:
        result = _run(args)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result is not None and (not isinstance(result, dict) or result.get("ok", True)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
