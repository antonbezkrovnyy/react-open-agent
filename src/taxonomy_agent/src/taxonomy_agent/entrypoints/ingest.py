"""Persistent typed Taxonomy ingestion outbox and autonomous Native/MP worker."""

import argparse
import json
from pathlib import Path
import time

from taxonomy_agent.services.ingestion import (
    enqueue_normalized,
    get_ingestion,
    list_ingestion,
    process_pending,
)


def _json_object(value: str) -> dict:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError("invalid_tool_arguments")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("normalized", nargs="?", help="NormalizationResult JSON object, or @path/to/result.json")
    parser.add_argument("--mode", choices=("native", "mp"), default="native")
    parser.add_argument("--taxonomy", choices=("mp_siem_8.0", "mp_siem_28.0"), default=None)
    parser.add_argument("--task", default="")
    parser.add_argument("--record-id", default="")
    parser.add_argument("--tenant-id", default="")
    parser.add_argument("--received-timestamp", default="")
    parser.add_argument("--raw-reference", default="")
    parser.add_argument("--enqueue-only", action="store_true")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=5)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--stale-after-seconds", type=int, default=3600)
    parser.add_argument("--show", default="")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--status", default=None)
    return parser


def _normalized(value: str) -> dict:
    if value.startswith("@"):
        return _json_object(Path(value[1:]).read_text(encoding="utf-8"))
    return _json_object(value)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if min(args.interval_seconds, args.limit, args.max_attempts, args.stale_after_seconds) < 1:
        parser.error("interval, limit, attempts and stale lease must be positive")
    if args.show:
        stored = get_ingestion(args.show)
        print(json.dumps(stored or {"ok": False, "error": "taxonomy_ingestion_not_found"},
                         ensure_ascii=False, indent=2, default=str))
        return 0 if stored is not None else 1
    if args.list:
        print(json.dumps({"ok": True, "items": list_ingestion(args.status, args.limit, args.mode)},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    queued = None
    if args.normalized is not None:
        factory_record = {
            "record_id": args.record_id,
            "tenant_id": args.tenant_id,
            "received_timestamp": args.received_timestamp,
            "raw_reference": args.raw_reference,
        }
        try:
            queued = enqueue_normalized(
                _normalized(args.normalized), mode=args.mode, task=args.task, factory_record=factory_record,
                taxonomy=args.taxonomy,
            )
        except ValueError as error:
            parser.error(str(error))
        print(json.dumps(queued, ensure_ascii=False, indent=2, default=str))
    if args.watch:
        while True:
            report = process_pending(
                args.limit, mode=args.mode, taxonomy=args.taxonomy,
                lease_seconds=args.stale_after_seconds, max_attempts=args.max_attempts,
            )
            if report["processed"]:
                print(json.dumps(report, ensure_ascii=False, indent=2, default=str), flush=True)
            try:
                time.sleep(args.interval_seconds)
            except KeyboardInterrupt:
                break
        return 0
    if queued is not None and not args.enqueue_only:
        report = process_pending(
            1, ingestion_id=queued["ingestion_id"], mode=args.mode, taxonomy=args.taxonomy,
            lease_seconds=args.stale_after_seconds, max_attempts=args.max_attempts,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        return 0 if report["ok"] else 1
    if queued is None and not args.watch:
        parser.error("provide a NormalizationResult, --watch, --list or --show")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
