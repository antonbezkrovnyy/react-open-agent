import argparse
import json
from pathlib import Path

from parser_registry.services import runtime
from parser_registry.services.dream import DreamProposal, DreamRequest


def load_proposals(paths: list[str]) -> list[DreamProposal]:
    proposals = []
    for path in paths:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        items = payload if isinstance(payload, list) else [payload]
        proposals.extend(DreamProposal.model_validate(item) for item in items)
    return proposals


def main() -> None:
    parser = argparse.ArgumentParser(description="Run read-only Dream consolidation for the active Parser Registry")
    parser.add_argument("--trigger", choices=["manual", "normalization", "automatic"], default="manual")
    parser.add_argument("--proposal", action="append", default=[], help="JSON file with DreamProposal (repeatable)")
    parser.add_argument("--requested-by", default="")
    parser.add_argument("--note", default="")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json", action="store_true", help="Print the full report instead of the summary")
    args = parser.parse_args()

    request = DreamRequest(
        trigger=args.trigger,
        requested_by=args.requested_by,
        note=args.note,
        proposals=load_proposals(args.proposal),
    )
    report = runtime.run_dream(request)
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload if args.json else json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
