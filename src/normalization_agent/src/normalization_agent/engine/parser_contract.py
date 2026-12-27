"""Execution and schema identity for either Native ParserDefinition or an MP observation contract."""

import copy

from normalization_agent.domain.models.mp_parser import MpParserDefinition, MpParserSnapshot
from parser_agent.domain.models.contracts import parser_output_contract
from parser_agent.engine import execute_parser, validate_snapshot


def snapshot_kwargs(parser_snapshot) -> dict:
    return {"parser_snapshot": parser_snapshot} if isinstance(parser_snapshot, MpParserSnapshot) else {}


def schema_version(parser_snapshot, parser) -> str:
    if isinstance(parser, MpParserDefinition):
        return parser.formula_sha256
    return parser_output_contract(parser, parser_snapshot.version).schema_version


def execute_parser_contract(parser_snapshot, parser, raw: str, *, native_executor=None) -> dict:
    if isinstance(parser, MpParserDefinition):
        observation = parser.observations.get(raw)
        if observation is None:
            return {
                "ok": False,
                "error": "mp_observation_raw_mismatch",
                "captures": {},
                "trace": [],
            }
        return {
            "ok": True,
            "captures": copy.deepcopy(observation),
            "trace": [],
        }
    executor = native_executor or execute_parser
    return dict(executor(parser_snapshot, parser, raw))


def parser_validation_report(parser_snapshot) -> dict:
    if isinstance(parser_snapshot, MpParserSnapshot):
        return {"ok": True, "issues": [], "evidence": [], "scopes": {}}
    return validate_snapshot(parser_snapshot)
