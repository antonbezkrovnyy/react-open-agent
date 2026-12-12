"""Сбор evidence: прогон парсера над raw и каноническая фиксация контекста захвата.

Evidence — это «парсер точно так разобрал этот raw»: без успешного execute_parser
доказательства нет, research не запускается.
"""
from normalization_agent.domain.models.registry import NormalizationContext
from normalization_agent.storage import research as research_storage
from parser_agent.domain import RegistrySnapshot
from parser_agent.domain.models.contracts import parser_output_contract
from parser_agent.domain.models.primitives import canonical_hash
from parser_agent.engine import execute_parser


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
    parsed = execute_parser(parser_snapshot, parser, raw)
    if not parsed["ok"]:
        return {"ok": False, "error": "parser_context_not_proven", "detail": parsed["error"], "captures": parsed["captures"]}
    schema_version = parser_output_contract(parser, parser_snapshot.version).schema_version
    identity = {
        "parser_id": parser_id,
        "parser_release": parser_snapshot.version,
        "parser_schema_version": schema_version,
        "raw": raw,
        "captures": parsed["captures"],
        "context": context.model_dump(mode="json"),
        "expected": expected or {},
    }
    return research_storage.insert_evidence(
        evidence_id=canonical_hash(identity),
        parser_id=parser_id,
        parser_release=parser_snapshot.version,
        parser_schema_version=schema_version,
        raw=raw,
        captures=parsed["captures"],
        parser_trace=parsed["trace"],
        context=context.model_dump(mode="json"),
        expected=expected or {},
        source=source,
    )
