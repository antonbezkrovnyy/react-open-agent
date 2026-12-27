"""Dual-mode Native/MP taxonomy runtime and authoring CLI."""

import argparse
import json
from pathlib import Path
from typing import cast
from uuid import UUID

from pydantic import ValidationError

from agent_core.trajectory import TrajectoryRecorder
from normalization_agent.domain.models.registry import NormalizationResult
from taxonomy_agent.domain.models.factory import FactoryRecordMetadata
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services import research as research_service
from taxonomy_agent.services.authoring import AuthoringMpTaxonomy, AuthoringNativeTaxonomy
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy
from taxonomy_agent.storage.db import ensure_schema


def _json_object(value: str) -> dict:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError("expected a JSON object")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="taxonomy-agent", description="Native/MP normalized-event taxonomy agent")
    parser.add_argument("--mode", dest="runtime_mode", choices=["native", "mp"], default="native")
    parser.add_argument("--taxonomy", choices=["mp_siem_8.0", "mp_siem_28.0"], default=None)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("status")
    mapping = commands.add_parser("map")
    mapping.add_argument("--parser-id", required=True)
    mapping.add_argument("--raw", required=True)
    mapping.add_argument("--context", type=_json_object, default={})
    mapping.add_argument("--task")
    mapping.add_argument("--target-mode", choices=["native", "mp"], default="native")
    mapping.add_argument("--mp-task")
    mapping.add_argument("--mp-formula")
    mapping.add_argument("--case-id")
    mapping.add_argument("--case-less", action="store_true")
    mapping.add_argument("--save", action="store_true")
    mapping.add_argument("--publish", action="store_true")
    mapping.add_argument("--trace", type=Path)
    mapping.add_argument("--record-id", type=UUID)
    mapping.add_argument("--tenant-id")
    mapping.add_argument("--received-timestamp")
    mapping.add_argument("--raw-reference")
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument("--kind", choices=["", "field", "value", "category"], default="")
    search.add_argument("--mode", dest="search_mode", choices=["exact", "semantic", "hybrid"], default="hybrid")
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


def _native_metadata(args: argparse.Namespace) -> tuple[FactoryRecordMetadata | None, dict | None]:
    values = {
        "record_id": args.record_id,
        "tenant_id": args.tenant_id,
        "received_timestamp": args.received_timestamp,
        "raw_reference": args.raw_reference,
    }
    missing = [name for name, value in values.items() if value is None]
    if missing:
        return None, {"ok": False, "error": "factory_record_metadata_required", "fields": missing}
    try:
        return FactoryRecordMetadata.model_validate(values), None
    except ValidationError as error:
        return None, {"ok": False, "error": "invalid_tool_arguments", "message": str(error)}


def _with_trace(args: argparse.Namespace, operation) -> dict:
    recorder = None
    if args.trace is not None:
        if args.trace.exists():
            args.trace.write_text("", encoding="utf-8")
        recorder = TrajectoryRecorder(args.trace, {"parser_id": args.parser_id, "case_id": args.case_id})
    try:
        result = operation(recorder)
    finally:
        if recorder is not None:
            recorder.close()
    if recorder is not None:
        result["trace"] = recorder.summary()
    return result


def _native_map(service: RuntimeNativeTaxonomy, args: argparse.Namespace, metadata: FactoryRecordMetadata) -> dict:
    if args.case_id or args.case_less or args.mp_task or args.mp_formula:
        return {
            "ok": False,
            "error": "invalid_tool_arguments",
            "message": "Native map creates its own case and does not accept MP or external-case arguments.",
        }

    def operation(recorder):
        normalized = NormalizationResult.model_validate(
            service.normalization_service.normalize(args.parser_id, args.raw, args.context),
        )
        if not normalized.ok:
            return normalized.model_dump(mode="json")
        return AuthoringNativeTaxonomy(service).research_normalized(
            normalized,
            record_id=metadata.record_id,
            tenant_id=metadata.tenant_id,
            received_timestamp=metadata.received_timestamp,
            raw_reference=metadata.raw_reference,
            parser_release=service.normalization_service.parser_snapshot.version,
            normalization_release=service.normalization_service.snapshot.version,
            task=args.task
            or "Create or validate the Native event and reusable modules for this normalized observation.",
            trajectory=recorder,
            allow_save=args.save,
            allow_publish=args.publish,
        )

    return _with_trace(args, operation)


def _mp_map(service: RuntimeMpTaxonomy, args: argparse.Namespace) -> dict:
    if args.case_id and args.case_less:
        return {"ok": False, "error": "invalid_tool_arguments", "message": "Use --case-id or --case-less, not both."}

    def operation(recorder):
        return AuthoringMpTaxonomy(service).research(
            args.parser_id,
            args.raw,
            args.task or "Create or validate the MP SIEM mapping for this normalized event.",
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

    return _with_trace(args, operation)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.runtime_mode == "mp" and args.taxonomy is None:
        print(json.dumps({"ok": False, "error": "taxonomy_reference_required"}, ensure_ascii=False))
        return 1
    metadata = None
    if args.command == "map" and args.runtime_mode == "native":
        metadata, error = _native_metadata(args)
        if error is not None:
            result = error
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
            return 1
    if args.command == "init":
        ensure_schema()
        result = {"ok": True, "status": "migrated"}
    else:
        service = (
            RuntimeNativeTaxonomy() if args.runtime_mode == "native" else RuntimeMpTaxonomy(taxonomy=args.taxonomy)
        )
        if args.command == "status":
            result = service.status()
        elif args.command == "search" and args.runtime_mode == "mp":
            result = cast(RuntimeMpTaxonomy, service).search_taxonomy(
                args.query, args.kind, args.search_mode, args.limit
            )
        elif args.command == "map":
            if args.runtime_mode == "native":
                assert metadata is not None
                result = _native_map(cast(RuntimeNativeTaxonomy, service), args, metadata)
            else:
                result = _mp_map(cast(RuntimeMpTaxonomy, service), args)
        elif args.command == "draft-save" and args.runtime_mode == "mp":
            snapshot = TaxonomySnapshot.model_validate(json.loads(args.snapshot.read_text(encoding="utf-8")))
            result = cast(RuntimeMpTaxonomy, service).save_draft(
                snapshot,
                normalization_release=args.normalization_release,
                base_release=args.base_release,
            )
        elif args.command == "draft-publish":
            result = service.publish_draft(args.draft_id)
        elif args.command == "research":
            if args.research_id is not None:
                result = research_service.get_research(args.research_id) or {
                    "ok": False,
                    "error": "taxonomy_research_not_found",
                }
            else:
                result = research_service.list_research(args.parser_id, args.status, args.limit)
        elif args.command in {"search", "draft-save"}:
            result = {
                "ok": False,
                "error": "invalid_tool_arguments",
                "message": f"{args.command} is available only in MP mode.",
            }
        else:
            raise AssertionError(args.command)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
