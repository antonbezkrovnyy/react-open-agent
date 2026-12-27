"""Сбор evidence: прогон парсера над raw и каноническая фиксация контекста захвата.

Evidence — это «парсер точно так разобрал этот raw»: без успешного execute_parser
доказательства нет, research не запускается.
"""
from normalization_agent.domain.models.registry import NormalizationContext
from normalization_agent.engine.parser_contract import execute_parser_contract, schema_version
from normalization_agent.storage import research as research_storage
from parser_agent.domain import RegistrySnapshot
from parser_agent.domain.models.primitives import canonical_hash


def capture_evidence(
    parser_snapshot: RegistrySnapshot,
    parser_id: str,
    raw: str,
    context: NormalizationContext | dict | None = None,
    expected: dict | None = None,
    source: str = "parser",
) -> dict:
    context = NormalizationContext.model_validate(context or {})
    parser = next((item for item in parser_snapshot.parsers if item.parser_id == parser_id), None)
    if parser is None:
        return {"ok": False, "error": "parser_not_found", "parser_id": parser_id}
    parsed = execute_parser_contract(parser_snapshot, parser, raw)
    if not parsed["ok"]:
        return {"ok": False, "error": "parser_context_not_proven", "detail": parsed["error"], "captures": parsed["captures"]}
    parser_schema_version = schema_version(parser_snapshot, parser)
    identity = {
        "parser_id": parser_id,
        "parser_release": parser_snapshot.version,
        "parser_schema_version": parser_schema_version,
        "raw": raw,
        "captures": parsed["captures"],
        "context": context.model_dump(mode="json"),
        "expected": expected or {},
    }
    return research_storage.insert_evidence(
        evidence_id=canonical_hash(identity),
        parser_id=parser_id,
        parser_release=parser_snapshot.version,
        parser_schema_version=parser_schema_version,
        raw=raw,
        captures=parsed["captures"],
        parser_trace=parsed["trace"],
        context=context.model_dump(mode="json"),
        expected=expected or {},
        source=source,
    )
