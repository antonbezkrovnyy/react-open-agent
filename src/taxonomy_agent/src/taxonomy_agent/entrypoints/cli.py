"""Standalone taxonomy registry, mapping research and draft controller CLI."""

import argparse
import json
from pathlib import Path

from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.runtime import RuntimeMpTaxonomy
from taxonomy_agent.storage.db import ensure_schema


def _json_object(value: str) -> dict:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError("expected a JSON object")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="taxonomy-agent", description="Normalized-event to MP SIEM taxonomy agent")
    parser.add_argument("--taxonomy", choices=["mp_siem_8.0", "mp_siem_28.0"], default="mp_siem_8.0")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("status")
    mapping = commands.add_parser("map")
    mapping.add_argument("--parser-id", required=True)
    mapping.add_argument("--raw", required=True)
    mapping.add_argument("--context", type=_json_object, default={})
    mapping.add_argument("--task", default="Create or validate the MP SIEM mapping for this normalized event.")
    mapping.add_argument("--target-mode", choices=["native", "mp"], default="native")
    mapping.add_argument("--mp-task")
    mapping.add_argument("--mp-formula")
    mapping.add_argument("--case-id")
    mapping.add_argument("--case-less", action="store_true")
    mapping.add_argument("--save", action="store_true")
    mapping.add_argument("--publish", action="store_true")
    mapping.add_argument("--trace", type=Path)
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument("--kind", choices=["", "field", "value", "category"], default="")
    search.add_argument("--mode", choices=["exact", "semantic", "hybrid"], default="hybrid")
    search.add_argument("--limit", type=int, default=12)
    draft_save = commands.add_parser("draft-save")
    draft_save.add_argument("snapshot", type=Path)
    draft_save.add_argument("--normalization-release", type=int)
    draft_save.add_argument("--base-release", type=int)
    draft_publish = commands.add_parser("draft-publish")
    draft_publish.add_argument("draft_id")
    research = commands.add_parser("research")
    research.add_argument("research_id", nargs="?", type=int)
    research.add_argument("--parser-id", default="")
    research.add_argument("--status", default="")
    research.add_argument("--limit", type=int, default=100)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "init":
        ensure_schema()
        result = {"ok": True, "status": "migrated"}
    else:
        service = RuntimeMpTaxonomy(taxonomy=args.taxonomy)
        if args.command == "status":
            result = service.status()
        elif args.command == "search":
            result = service.search_taxonomy(args.query, args.kind, args.mode, args.limit)
        elif args.command == "map":
            if args.case_id and args.case_less:
                result = {"ok": False, "error": "invalid_tool_arguments", "message": "Use --case-id or --case-less, not both."}
            else:
                from taxonomy_agent.services.authoring import AuthoringMpTaxonomy
                recorder = None
                if args.trace is not None:
                    from agent_core.trajectory import TrajectoryRecorder
                    if args.trace.exists():
                        args.trace.write_text("", encoding="utf-8")
                    recorder = TrajectoryRecorder(args.trace, {"parser_id": args.parser_id, "case_id": args.case_id})
                try:
                    result = AuthoringMpTaxonomy(service).research(
                        args.parser_id,
                        args.raw,
                        args.task,
                        context=args.context,
                        case_id=args.case_id,
                        create_case=not args.case_id and not args.case_less,
                        allow_save=args.save,
                        allow_publish=args.publish,
                        trajectory=recorder,
                        target_mode=args.target_mode,
                        mp_task=args.mp_task,
                        mp_formula=args.mp_formula,
                    )
                    if recorder is not None:
                        result["trace"] = recorder.summary()
                finally:
                    if recorder is not None:
                        recorder.close()
        elif args.command == "draft-save":
            snapshot = TaxonomySnapshot.model_validate(json.loads(args.snapshot.read_text(encoding="utf-8")))
            result = service.save_draft(
                snapshot,
                normalization_release=args.normalization_release,
                base_release=args.base_release,
            )
        elif args.command == "draft-publish":
            result = service.publish_draft(args.draft_id)
        elif args.command == "research":
            if args.research_id is not None:
                result = service.research(args.research_id) or {"ok": False, "error": "taxonomy_research_not_found"}
            else:
                result = service.research_list(args.parser_id, args.status, args.limit)
        else:
            raise AssertionError(args.command)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
