"""Очередь покрытия: какие парсеры ещё (или снова) нуждаются в нормализации.

Детерминированный диспетч без LLM: профиль отсутствует или устарел (release/schema)
— парсер в очереди. Прогон очереди агентом — agent.batch.
"""
from normalization_agent.domain.models.registry import NormalizationSnapshot
from parser_agent.domain import RegistrySnapshot
from parser_agent.domain.models.contracts import parser_output_contract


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
