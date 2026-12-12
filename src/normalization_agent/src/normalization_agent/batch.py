import copy
import time

from normalization_agent import agent as normalization_agent
from normalization_agent.domain.models.registry import NormalizationSnapshot
from parser_agent.domain.models.contracts import parser_output_contract
from parser_agent.domain import RegistrySnapshot


BATCH_NORMALIZATION_TASK = """Построй или обнови полный семантический NormalizationProfile для parser из входа. Сначала inspect_parser и прочитай описание события, описания captures и все Evidence, не только supplied RAW. Перед новыми полями и группами rules используй search_fields и search_components для reuse.

Покрой все captures с документированным эксплуатационным смыслом: идентификаторы и время события, severity/priority, сетевые endpoints и interfaces, protocol, action и нормализованный outcome, counters, message/rule metadata и другие значимые поля, если они присутствуют в output contract. Приводи значения к подходящим типам и используй ValueSet, lookup и registered transforms там, где это нужно для смысла. Константы допустимы только при доказанном parser context. Не останавливайся на минимальном smoke-profile и не делай простой rename captures.

Не маппь только ради количества: opaque hashes, служебные или полностью избыточные синтаксические фрагменты можно оставить unused, но для каждой такой группы укажи причину. Используй один атомарный upsert_definitions для всех новых определений и profile с полными positive/negative Evidence, затем preview_normalization и validate_draft; не создавай десятки полей серией одиночных tools. Не сохраняй и не публикуй из agent session: это делает batch controller после общей проверки. Не используй специальные знания или инструкции для конкретного vendor: работай только с входными артефактами."""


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
    from normalization_agent.services.workbench import build_normalization_snapshot, normalization_work, save_work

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
        research_id = None
        evidence_id = None
        try:
            if not parser.evidence:
                raise ValueError("missing_parser_evidence")
            from normalization_agent.storage.research import finish_research, start_research
            from normalization_agent.services.research import capture_evidence
            captured = capture_evidence(parser_snapshot, parser_id, parser.evidence[0].raw)
            if not captured["ok"]:
                raise ValueError(captured["error"])
            evidence_id = captured["evidence"]["evidence_id"]
            research_id = start_research(captured["evidence"], BATCH_NORMALIZATION_TASK, current.version)["research_id"]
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
        if research_id is not None:
            finish_research(research_id, result)
        metrics = result.get("model_metrics", {})
        record = {
            **item,
            "research_id": research_id,
            "evidence_id": evidence_id,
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
