from parser_registry.domain.issues import DispatchResult, ParserMatch
from parser_registry.domain.models import RegistrySnapshot

from .execute import execute_parser


def dispatch(snapshot: RegistrySnapshot, raw: str) -> DispatchResult:
    matches: list[ParserMatch] = []
    attempts = []
    for parser in snapshot.parsers:
        result = execute_parser(snapshot, parser, raw)
        if result["ok"]:
            matches.append({"parser_id": parser.parser_id, "result": result})
        else:
            attempts.append(result)
    if len(matches) == 1:
        return {
            "status": "covered",
            "ok": True,
            "parser_id": matches[0]["parser_id"],
            "result": matches[0]["result"],
        }
    if matches:
        return {
            "status": "ambiguous",
            "ok": False,
            "matches": matches,
            "error": "multiple_parsers_matched",
        }
    attempts.sort(key=lambda item: item["failed_stage"] if item["failed_stage"] is not None else -1, reverse=True)
    return {
        "status": "unknown",
        "ok": False,
        "matches": [],
        "error": "no_parser_matched",
        "diagnosis": attempts[0] if attempts else None,
    }

def execute_observation(snapshot: RegistrySnapshot, raw: str) -> dict:
    selected = dispatch(snapshot, raw)
    if selected["status"] == "covered":
        return {
            "status": "parsed",
            "dispatch_status": "covered",
            "ok": True,
            "raw": raw,
            "parser_id": selected["parser_id"],
            "result": selected["result"],
            "captures": selected["result"]["captures"],
            "residual": selected["result"]["residual"],
            "trace": selected["result"].get("trace", []),
            "error": None,
        }
    return {
        "status": "rejected",
        "dispatch_status": selected["status"],
        "ok": False,
        "raw": raw,
        "parser_id": selected.get("parser_id"),
        "captures": {},
        "residual": raw,
        "trace": [],
        "error": selected.get("error", "no_parser_matched"),
        "diagnosis": selected.get("diagnosis"),
        "matches": selected.get("matches", []),
    }
