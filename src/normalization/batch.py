import copy
import time

from normalization import agent as normalization_agent
from normalization.schemas import NormalizationSnapshot
from parser_registry.domain.contracts import parser_output_contract
from parser_registry.domain import RegistrySnapshot


BATCH_NORMALIZATION_TASK = """Построй или обнови NormalizationProfile для parser из входа. Сначала inspect_parser и прочитай описание события, описания captures и все Evidence. Перед новыми полями и группами rules используй search_fields и search_components для reuse. Используй атомарный upsert_profile, проверь preview_normalization и validate_draft. Не маппь captures ради количества, не сохраняй и не публикуй. Не используй специальные знания или инструкции для конкретного vendor: работай только с входными артефактами."""


def normalization_queue(
    parser_snapshot: RegistrySnapshot,
    normalization_snapshot: NormalizationSnapshot,
    family: str = "",
) -> list[dict]:
    items = []
    profiles = {profile.parser_id: profile for profile in normalization_snapshot.normalization_profiles}
    for parser in sorted(parser_snapshot.parsers, key=lambda item: item.parser_id):
        if family and parser.family != family:
            continue
        profile = profiles.get(parser.parser_id)
        schema_version = parser_output_contract(parser, parser_snapshot.version).schema_version
        reason = ""
        if profile is None:
            reason = "missing"
        elif profile.parser_release != parser_snapshot.version or profile.parser_schema_version != schema_version:
            reason = "stale"
        if not reason:
            continue
        items.append({
            "parser_id": parser.parser_id,
            "family": parser.family,
            "reason": reason,
            "evidence": len(parser.evidence),
            "parser_release": parser_snapshot.version,
            "parser_schema_version": schema_version,
        })
    return items


def run_normalization_batch(
    parser_snapshot: RegistrySnapshot,
    normalization_snapshot: NormalizationSnapshot,
    family: str = "",
    save_draft: bool = False,
    limit: int | None = None,
) -> dict:
    from normalization.workbench import build_normalization_snapshot, normalization_work, save_work

    queue = normalization_queue(parser_snapshot, normalization_snapshot, family)
    if limit is not None:
        if limit < 1:
            raise ValueError("batch limit must be positive")
        queue = queue[:limit]
    current = copy.deepcopy(normalization_snapshot)
    results = []
    started = time.monotonic()
    for item in queue:
        parser_id = item["parser_id"]
        parser = next(parser for parser in parser_snapshot.parsers if parser.parser_id == parser_id)
        try:
            if not parser.evidence:
                raise ValueError("missing_parser_evidence")
            result = normalization_agent.suggest(
                BATCH_NORMALIZATION_TASK,
                parser.evidence[0].raw,
                parser_id,
                normalization_work(current, parser_id),
                parser_snapshot=parser_snapshot,
                normalization_snapshot=current,
            )
        except Exception as error:
            result = {"ok": False, "error": f"{type(error).__name__}: {error}"}
        metrics = result.get("model_metrics", {})
        record = {
            **item,
            "ok": result.get("ok", False),
            "error": result.get("error"),
            "validation": result.get("validation"),
            "preview_errors": result.get("preview", {}).get("errors", []),
            "normalized_fields": sorted(result.get("preview", {}).get("normalized", {})),
            "model_calls": metrics.get("model_calls", 0),
            "input_tokens": metrics.get("input_tokens", 0),
            "output_tokens": metrics.get("output_tokens", 0),
            "total_tokens": metrics.get("total_tokens", 0),
        }
        if result.get("ok") and result.get("work"):
            produced = NormalizationSnapshot.model_validate(result["work"])
            current = build_normalization_snapshot(
                current,
                normalization_fields=produced.normalization_fields,
                value_sets=produced.value_sets,
                lookups=produced.lookups,
                transforms=produced.transforms,
                normalization_components=produced.normalization_components,
                normalization_profiles=produced.normalization_profiles,
            )
        results.append(record)
        print(f"{len(results)}/{len(queue)} {parser_id}: {'ok' if record['ok'] else 'failed'}; calls={record['model_calls']}; tokens={record['total_tokens']}", flush=True)
    draft = None
    if save_draft and any(item["ok"] for item in results):
        draft = save_work(parser_snapshot, normalization_snapshot, current.model_dump(mode="json"))
        if not draft.get("ok"):
            raise RuntimeError(draft)
    return {
        "ok": all(item["ok"] for item in results),
        "family": family,
        "queued": len(queue),
        "succeeded": sum(item["ok"] for item in results),
        "failed": sum(not item["ok"] for item in results),
        "model_calls": sum(item["model_calls"] for item in results),
        "input_tokens": sum(item["input_tokens"] for item in results),
        "output_tokens": sum(item["output_tokens"] for item in results),
        "total_tokens": sum(item["total_tokens"] for item in results),
        "duration_seconds": round(time.monotonic() - started, 3),
        "draft": draft,
        "results": results,
        "work": current.model_dump(mode="json"),
    }
