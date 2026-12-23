import argparse
from functools import partial
import json
from pathlib import Path

from normalization_agent.storage.db import ensure_schema
from normalization_agent.services.authoring import AuthoringNormalization
from normalization_agent.services.runtime import RuntimeNormalization


def _json_object(value: str) -> dict:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError("expected a JSON object")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="normalization-agent", description="Standalone Normalization Registry service")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("status")
    commands.add_parser("coverage")
    search = commands.add_parser("search")
    search.add_argument("kind", choices=["field", "lookup", "transform", "component", "profile"])
    search.add_argument("--query", default="")
    search.add_argument("--mode", choices=["exact", "semantic", "hybrid"], default="hybrid")
    search.add_argument("--limit", type=int, default=12)
    inspect = commands.add_parser("inspect")
    inspect.add_argument("kind", choices=["field", "lookup", "transform", "component", "profile"])
    inspect.add_argument("entity_id")

    ingest = commands.add_parser("ingest")
    ingest.add_argument("--parser-id", required=True)
    ingest.add_argument("--raw", required=True)
    ingest.add_argument("--context", type=_json_object, default={})
    ingest.add_argument("--expected", type=_json_object, default={})

    normalize = commands.add_parser("normalize")
    normalize.add_argument("--parser-id")
    normalize.add_argument("--raw")
    normalize.add_argument("--evidence-id")
    normalize.add_argument("--context", type=_json_object, default={})

    evidence_list = commands.add_parser("evidence-list")
    evidence_list.add_argument("--parser-id", default="")
    evidence_list.add_argument("--limit", type=int, default=100)
    evidence_get = commands.add_parser("evidence")
    evidence_get.add_argument("evidence_id")

    research = commands.add_parser("research")
    research.add_argument("evidence_id")
    research.add_argument("--task", required=True)
    research.add_argument("--target-mode", choices=["native", "mp"], default="native")
    research.add_argument("--mp-task")
    research.add_argument("--mp-formula")
    research.add_argument("--save", action="store_true")
    research.add_argument("--publish", action="store_true")
    batch = commands.add_parser("batch")
    batch.add_argument("--family", default="")
    batch.add_argument("--limit", type=int)
    batch.add_argument("--save", action="store_true")
    batch.add_argument("--publish", action="store_true")
    research_search = commands.add_parser("research-search")
    research_search.add_argument("--query", default="")
    research_search.add_argument("--parser-id", default="")
    research_search.add_argument("--limit", type=int, default=12)
    research_list = commands.add_parser("research-list")
    research_list.add_argument("--parser-id", default="")
    research_list.add_argument("--status", default="")
    research_list.add_argument("--limit", type=int, default=100)
    research_get = commands.add_parser("research-show")
    research_get.add_argument("research_id", type=int)

    draft_save = commands.add_parser("draft-save")
    draft_save.add_argument("work", type=Path)
    draft_publish = commands.add_parser("draft-publish")
    draft_publish.add_argument("draft_id")
    commands.add_parser("draft-list")
    commands.add_parser("release-list")

    requirement_list = commands.add_parser("requirement-list")
    requirement_list.add_argument("--status", default="")
    requirement_list.add_argument("--parser-id", default="")
    requirement_get = commands.add_parser("requirement-show")
    requirement_get.add_argument("requirement_id")
    requirement_action = commands.add_parser("requirement-action")
    requirement_action.add_argument("requirement_id")
    requirement_action.add_argument("action", choices=["accept", "implement", "regression_pass", "activate", "revalidate", "reject"])
    requirement_action.add_argument("--note", default="")

    feedback_list = commands.add_parser("feedback-list")
    feedback_list.add_argument("--status", default="open")
    feedback_list.add_argument("--category", default="")
    feedback_resolve = commands.add_parser("feedback-resolve")
    feedback_resolve.add_argument("feedback_id", type=int)
    feedback_resolve.add_argument("--resolution", required=True)

    dream = commands.add_parser("dream")
    dream.add_argument("--apply", action="store_true")
    dream.add_argument("--discover", action="store_true")
    dream.add_argument("--force", action="store_true", help="Пропустить DreamTrigger и retry-time проверки")
    dream.add_argument("--trigger", default="manual")
    dream.add_argument("--watch", action="store_true")
    dream.add_argument("--interval-seconds", type=int, default=60)
    dream.add_argument("--max-age-seconds", type=int, default=86400)
    dream.add_argument("--review-profiles", type=int, default=1)
    dream.add_argument("--max-attempts", type=int, default=2)
    dream.add_argument("--stale-after-seconds", type=int, default=3600)
    dream.add_argument("--pinned", action="store_true")
    dream_list = commands.add_parser("dream-list")
    dream_list.add_argument("--status", default=None)
    dream_list.add_argument("--limit", type=int, default=100)
    dream_show = commands.add_parser("dream-show")
    dream_show.add_argument("dream_run_id")
    dream_artifacts = commands.add_parser("dream-artifacts")
    dream_artifacts.add_argument("dream_run_id")
    dream_artifact = commands.add_parser("dream-artifact")
    dream_artifact.add_argument("dream_run_id")
    dream_artifact.add_argument("kind")
    return parser


def run_batch(service: RuntimeNormalization, family: str, save: bool, publish: bool, limit: int | None) -> dict:
    """LLM batch — агентский слой; публикация собранного draft — библиотечный гейт."""
    from normalization_agent.agent.batch import run_normalization_batch

    if publish and not save:
        return {"ok": False, "error": "publish_requires_save"}
    result = run_normalization_batch(
        service.parser_snapshot,
        service.snapshot,
        family=family,
        save_draft=save,
        limit=limit,
    )
    if publish and result.get("ok") and result.get("draft"):
        publication = service.publish_draft(result["draft"]["draft_id"])
        result["publish"] = publication
        if not publication.get("ok"):
            result["ok"] = False
    elif publish:
        result["ok"] = False
        result["error"] = "batch_release_not_published"
    return result


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "init":
        ensure_schema()
        result = {"ok": True, "status": "migrated"}
    else:
        service = RuntimeNormalization()
        if args.command == "status":
            result = service.status()
        elif args.command == "coverage":
            result = service.coverage()
        elif args.command == "search":
            result = service.search(args.kind, args.query, args.mode, args.limit)
        elif args.command == "inspect":
            result = service.inspect(args.kind, args.entity_id)
        elif args.command == "ingest":
            result = service.ingest(args.parser_id, args.raw, args.context, args.expected)
        elif args.command == "normalize":
            if bool(args.evidence_id) == bool(args.parser_id or args.raw):
                result = {"ok": False, "error": "use_evidence_id_or_parser_id_with_raw"}
            elif args.evidence_id:
                result = service.normalize_evidence(args.evidence_id)
            elif not args.parser_id or not args.raw:
                result = {"ok": False, "error": "parser_id_and_raw_required"}
            else:
                result = service.normalize(args.parser_id, args.raw, args.context)
        elif args.command == "evidence-list":
            result = service.evidence_list(args.parser_id, args.limit)
        elif args.command == "evidence":
            result = service.evidence(args.evidence_id) or {"ok": False, "error": "normalization_evidence_not_found"}
        elif args.command == "research":
            from normalization_agent import agent as normalization_agent
            result = AuthoringNormalization(service).research(
                args.evidence_id,
                args.task,
                researcher=partial(
                    normalization_agent.suggest,
                    target_mode=args.target_mode,
                    mp_task=args.mp_task,
                    mp_formula=args.mp_formula,
                ),
                save=args.save,
                publish=args.publish,
            )
        elif args.command == "batch":
            result = run_batch(service, args.family, args.save, args.publish, args.limit)
        elif args.command == "research-search":
            result = service.research_search(args.query, args.parser_id, args.limit)
        elif args.command == "research-list":
            result = service.research_list(args.parser_id, args.status, args.limit)
        elif args.command == "research-show":
            result = service.research_detail(args.research_id) or {"ok": False, "error": "normalization_research_not_found"}
        elif args.command == "draft-save":
            result = service.save_draft(json.loads(args.work.read_text(encoding="utf-8")))
        elif args.command == "draft-publish":
            result = service.publish_draft(args.draft_id)
        elif args.command == "draft-list":
            result = service.drafts()
        elif args.command == "release-list":
            result = service.releases()
        elif args.command == "requirement-list":
            result = service.requirements(args.status, args.parser_id)
        elif args.command == "requirement-show":
            result = service.requirement(args.requirement_id) or {"ok": False, "error": "requirement_not_found"}
        elif args.command == "requirement-action":
            result = service.requirement_action(args.requirement_id, args.action, args.note)
        elif args.command == "feedback-list":
            result = service.feedback(args.status, args.category)
        elif args.command == "feedback-resolve":
            result = service.resolve_feedback(args.feedback_id, args.resolution)
        elif args.command == "dream":
            from normalization_agent.entrypoints.dream import main as dream_main

            forwarded = ["--trigger", args.trigger]
            for flag, enabled in (
                ("--apply", args.apply),
                ("--discover", args.discover),
                ("--force", args.force),
                ("--watch", args.watch),
                ("--pinned", args.pinned),
            ):
                if enabled:
                    forwarded.append(flag)
            for flag, value in (
                ("--interval-seconds", args.interval_seconds),
                ("--max-age-seconds", args.max_age_seconds),
                ("--review-profiles", args.review_profiles),
                ("--max-attempts", args.max_attempts),
                ("--stale-after-seconds", args.stale_after_seconds),
            ):
                forwarded.extend([flag, str(value)])
            return dream_main(forwarded)
        elif args.command == "dream-list":
            items = service.list_dream_runs(args.status, args.limit)
            result = {"ok": True, "items": items, "total": len(items)}
        elif args.command == "dream-show":
            result = service.get_dream_run(args.dream_run_id) or {"ok": False, "error": "normalization_dream_run_not_found"}
        elif args.command == "dream-artifacts":
            result = {"ok": True, "items": service.list_dream_artifacts(args.dream_run_id)}
        elif args.command == "dream-artifact":
            result = service.get_dream_artifact(args.dream_run_id, args.kind) or {
                "ok": False,
                "error": "normalization_dream_artifact_not_found",
            }
        else:
            raise AssertionError(args.command)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
