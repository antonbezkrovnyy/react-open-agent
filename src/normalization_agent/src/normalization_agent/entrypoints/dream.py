"""CLI for durable normalization Dream review/apply and autonomous watch."""
import argparse
import json
import time

from normalization_agent.entrypoints import dream_runner


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trigger", default="manual")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--discover", action="store_true", help="Enable evidence-backed LLM discovery in apply mode")
    parser.add_argument("--force", action="store_true", help="Bypass due and retry-time guards")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=60, help="Watch polling interval")
    parser.add_argument("--max-age-seconds", type=int, default=86400, help="Independent DreamTrigger time threshold")
    parser.add_argument("--review-profiles", type=int, default=1, help="Material inputs required before the time threshold")
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--stale-after-seconds", type=int, default=3600)
    parser.add_argument("--pinned", action="store_true", help="Exempt this run's DB artifacts from retention")
    return parser


def _positive(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    values = (
        args.interval_seconds,
        args.max_age_seconds,
        args.review_profiles,
        args.max_attempts,
        args.stale_after_seconds,
    )
    if any(value < 1 for value in values):
        parser.error("interval, age, profile threshold, attempts and lease values must be positive")


def _run(args: argparse.Namespace) -> dict:
    return dream_runner.maybe_run(
        trigger=args.trigger,
        apply=args.apply,
        threshold=args.review_profiles,
        max_age_seconds=args.max_age_seconds,
        max_attempts=args.max_attempts,
        force=args.force,
        force_discovery=args.discover,
        pinned=args.pinned,
        lease_seconds=args.stale_after_seconds,
    )


def watch(args: argparse.Namespace) -> None:
    while True:
        report = _run(args)
        if report["due"]:
            print(json.dumps(report, ensure_ascii=False, indent=2, default=str), flush=True)
        try:
            time.sleep(args.interval_seconds)
        except KeyboardInterrupt:
            break


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _positive(args, parser)
    if args.watch:
        args.trigger = "watch"
        watch(args)
        return 0
    report = _run(args)
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
