"""Let the three live agents author a Cisco formula.xp without a supplied formula."""

# ruff: noqa: E402 - package paths and official SDK environment precede staged imports.

import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
for package in ("rule_orchestration", "parser_agent", "normalization_agent", "taxonomy_agent"):
    sys.path.insert(0, str(ROOT.parent / package / "src"))
sys.path.insert(0, str(ROOT.parent / "parser_agent"))

SDK = Path(r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\ptsiemsdk_28.0\packages")
CLI = SDK / "evt-sdk" / "release-siem-28-0" / "1.1.3007" / "cli"
os.environ.update({
    "PARSER_DATABASE_URL": "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test",
    "NORMALIZATION_DATABASE_URL": "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test",
    "TAXONOMY_DATABASE_URL": f"sqlite:///{(ROOT / 'tmp' / 'cisco_agent_taxonomy.db').as_posix()}",
    "MP_SIEM_SDK_NORMALIZER_CLI": str(CLI / "normalizer-cli.exe"),
    "MP_SIEM_SDK_RCC": str(CLI / "rcc.exe"),
    "MP_SIEM_SDK_TAXONOMY": str(SDK / "taxonomy" / "release-28.0" / "28.0.904" / "taxonomy.json"),
    "MP_SIEM_SDK_KB": str(SDK / "taxonomy" / "release-28.0" / "28.0.904"),
    "MP_SIEM_SDK_SCHEMA": str(ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "schema.json"),
    "MP_SIEM_SDK_APPENDIX": str(ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "appendix.xp"),
    "MP_SIEM_SDK_DOTNET_ROOT": r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\dotnet10",
    "MP_SIEM_DOCS_DIR": str(ROOT.parent.parent / "docs" / "mp_siem_28.0"),
})
os.environ.pop("PARSER_SEMANTIC_MODE", None)
os.environ.pop("TAXONOMY_SEMANTIC_MODE", None)

from dotenv import load_dotenv

load_dotenv(ROOT.parent / "parser_agent" / ".env")

from agent_core.trajectory import TrajectoryRecorder
from parser_agent.services.runtime import runtime as parser_runtime
from normalization_agent.storage.models import Base as NormalizationBase
from normalization_agent.storage.db import SCHEMA_READY

PARSER_TRACE = ROOT / "tmp" / "cisco_agent_parser.trace.jsonl"
NORMALIZATION_TRACE = ROOT / "tmp" / "cisco_agent_normalization.trace.jsonl"
TAXONOMY_TRACE = ROOT / "tmp" / "cisco_agent_taxonomy.trace.jsonl"
REPORT = ROOT / "tmp" / "cisco_agent_formula.report.json"
FORMULA = ROOT / "tmp" / "cisco_agent_formula.xp"
DATABASE = ROOT / "tmp" / "cisco_agent_taxonomy.db"
for artifact in (PARSER_TRACE, NORMALIZATION_TRACE, TAXONOMY_TRACE, REPORT, FORMULA, DATABASE):
    artifact.unlink(missing_ok=True)

# Reset only the isolated test schemas. No other DB-hungry run may execute concurrently.
target = parser_runtime.engine()
parser_runtime.Base.metadata.drop_all(target)
NormalizationBase.metadata.drop_all(target)
with target.begin() as connection:
    connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    connection.exec_driver_sql("DROP TABLE IF EXISTS normalization_alembic_version")
parser_runtime.Base.metadata.create_all(target)
NormalizationBase.metadata.create_all(target)
SCHEMA_READY.clear()

from tests.examples.cisco_registry import publish_cisco

published = publish_cisco()
assert published["ok"], published
active_parser = parser_runtime.load_active()
parser_definition = next(
    item for item in active_parser.parsers if item.parser_id == "cisco.106100.first_hit.asa_host"
)
fixture = json.loads(
    (ROOT.parent / "taxonomy_agent" / "tests" / "fixtures" / "cisco_first_hit.json").read_text(encoding="utf-8")
)
raw = fixture["raw"]
context = {"timezone": "Europe/Moscow"}
wrong_id = raw.replace("%ASA-4-106100:", "%ASA-4-106101:")
assert wrong_id != raw

# Stage 1: no formula is supplied. The parser must author and validate its candidate.
from parser_agent.agent.cli import make_agent
from parser_agent.agent.observation import run_observation

response, parser_research_id = run_observation(
    make_agent("mp"),
    raw,
    show_response=True,
    show_tools=False,
    compact_tools=True,
    trace_path=PARSER_TRACE,
    trace_context={"kind": "cisco-agent-authored-mp-formula"},
    target_mode="mp",
    mp_task=(
        "Build a complete MP SIEM 28.0 formula.xp for the observed event using the official MP "
        "reference, validate it with validate_mp_formula on positive and negative evidence, store "
        "the exact latest validated formula in mp_formula, and then submit. Reuse the active Cisco "
        "grammar unchanged and do not use a custom AST."
    ),
)
parser_trace = [json.loads(line) for line in PARSER_TRACE.read_text(encoding="utf-8").splitlines()]
parser_case_id = next(row["case_id"] for row in parser_trace if row.get("event") == "trace_start")
parser_case = parser_runtime.get_case(parser_case_id)
assert response.decision == "reuse", response
assert parser_case["status"] == "submitted", parser_case
parser_formula = (parser_case["form"].get("mp_formula") or "").strip()
assert parser_formula, parser_case

# Stage 2: reuse the existing normalized fixture; the agent owns only XP expressions/types.
from normalization_agent import agent as normalization_agent
from normalization_agent.domain.models.registry import (
    EvidenceCase,
    FieldDefinition,
    LookupDefinition,
    NormalizationContext,
    NormalizationDefinition,
    NormalizationSnapshot,
    Rule,
    TransformDefinition,
    TransformExample,
    TransformNegativeExample,
)
from normalization_agent.services.runtime import NormalizationService
from normalization_agent.services.workbench import normalization_work
from parser_agent.domain.models.contracts import parser_output_contract


def cisco_seed_normalization() -> NormalizationSnapshot:
    """Rehydrate the existing normalized fixture; no XP content is supplied here."""
    rules = []
    for item in fixture["lineage"]:
        source_values = item["source_values"]
        if item["source_kind"] == "capture":
            source = "capture:" + next(iter(source_values))
        elif item["source_kind"] == "constant":
            source = "const:" + str(source_values["constant"])
        elif item["source_kind"] == "lookup":
            source = f"lookup:{item['lookup']}:{next(iter(source_values))}"
        elif item["transform"] == "syslog_timestamp_parts":
            source = "transform:syslog_timestamp_parts:$.ts_month"
        else:
            source = f"transform:{item['transform']}:{next(iter(source_values))}"
        sources = None
        if item["transform"] == "syslog_timestamp_parts":
            sources = {"month": "$.ts_month", "day": "$.ts_day", "year": "$.ts_year", "time": "$.ts_time"}
        rules.append(Rule(name=item["rule"], field=item["field"], source=source, sources=sources))
    fields = [FieldDefinition.model_validate(item) for item in fixture["field_metadata"]]
    transforms = [
        TransformDefinition(
            name="decimal_token_to_integer",
            description="Convert a decimal capture to an integer",
            input_type="string",
            output_type="integer",
            implementation="to_integer_v1",
            positive_examples=[TransformExample(input="1", expected=1)],
            negative_examples=[TransformNegativeExample(input="bad", error="invalid_integer")],
        ),
        TransformDefinition(
            name="lowercase_token",
            description="Lowercase a string capture",
            input_type="string",
            output_type="string",
            implementation="lowercase_v1",
            positive_examples=[TransformExample(input="TCP", expected="tcp")],
            negative_examples=[TransformNegativeExample(input=1, error="invalid_field_type:expected=string")],
        ),
        TransformDefinition(
            name="syslog_timestamp_parts",
            description="Build a timestamp from syslog month, day, year and time captures",
            input_type="json",
            output_type="timestamp",
            implementation="timestamp_parts_v1",
            positive_examples=[TransformExample(
                input={"month": "Feb", "day": "12", "year": "2023", "time": "13:00:30"},
                expected="2023-02-12T13:00:30+03:00",
                context=NormalizationContext(timezone="Europe/Moscow"),
            )],
            negative_examples=[TransformNegativeExample(input={}, error="invalid_timestamp_parts")],
        ),
    ]
    lookups = [
        LookupDefinition(
            name="acl_hit_kind_labels",
            description="ASA hit-counter tail labels",
            entries={"first hit": "first_hit"},
        ),
        LookupDefinition(
            name="syslog_severity_labels",
            description="Syslog severity digits to canonical names",
            entries={
                "0": "emergency", "1": "alert", "2": "critical", "3": "error",
                "4": "warning", "5": "notice", "6": "informational", "7": "debug",
            },
        ),
    ]
    profile = NormalizationDefinition(
        parser_id=parser_definition.parser_id,
        parser_release=active_parser.version,
        parser_schema_version=parser_output_contract(parser_definition, active_parser.version).schema_version,
        rules=rules,
        required_fields=list(fixture["normalized"]),
        allowed_fields=list(fixture["normalized"]),
        evidence=[EvidenceCase(raw=raw, context=context, expected=fixture["normalized"])],
        negative_evidence=["unrelated log line"],
    )
    return NormalizationSnapshot(
        normalization_fields=fields,
        lookups=lookups,
        transforms=transforms,
        normalization_profiles=[profile],
    ).identified()


seed_normalization = cisco_seed_normalization()
normalization_service = NormalizationService(active_parser, seed_normalization)
seed_replay = normalization_service.normalize(parser_definition.parser_id, raw, context)
assert seed_replay["ok"] and seed_replay["normalized"] == fixture["normalized"], seed_replay
normalization_case = normalization_service.start_case(parser_definition.parser_id, raw, context)
normalization_result = normalization_agent.suggest(
    "Complete the MP SIEM 28.0 formula.xp for this observation while preserving the active Native profile.",
    raw,
    parser_definition.parser_id,
    normalization_work(seed_normalization, parser_definition.parser_id),
    parser_snapshot=active_parser,
    normalization_snapshot=seed_normalization,
    allow_save=False,
    allow_publish=False,
    target_mode="mp",
    mp_formula=parser_formula,
    mp_task=(
        "Start from the supplied candidate. Own XP value expressions and types, validate the complete "
        "candidate with official positive and near-miss negative evidence including exact context time, "
        "and store the latest validated formula in mp_formula. Do not publish or use a custom AST."
    ),
    case_id=normalization_case["case_id"],
    trajectory_path=NORMALIZATION_TRACE,
    checkpoint_interval=2,
)
assert normalization_result.get("ok"), normalization_result
normalization_trace = [
    json.loads(line) for line in NORMALIZATION_TRACE.read_text(encoding="utf-8").splitlines()
]
normalization_case = normalization_service.get_case(normalization_case["case_id"])
assert normalization_case["status"] == "submitted", normalization_case
normalization_formula = (normalization_case["form"].get("mp_formula") or "").strip()
assert normalization_formula, normalization_case
normalized_work = NormalizationSnapshot.model_validate(
    normalization_result.get("work") or seed_normalization.model_dump(mode="json")
)

# Stage 3: taxonomy owns final MP fields, Enum values, categories and assignments.
from taxonomy_agent import agent as taxonomy_agent
from taxonomy_agent.services.runtime import TaxonomyService

normalization_service = NormalizationService(active_parser, normalized_work)
taxonomy_service = TaxonomyService(normalization_service, taxonomy="mp_siem_28.0")
with TrajectoryRecorder(TAXONOMY_TRACE, {"kind": "cisco-agent-authored-mp-formula"}) as trajectory:
    taxonomy_result = taxonomy_agent.suggest(
        taxonomy_service,
        parser_definition.parser_id,
        raw,
        task=(
            "Complete the MP SIEM 28.0 formula.xp for this observation, starting from the "
            "normalization candidate below. Complete ordinary mapping research, own MP fields, "
            "Enum values, categories and assignments, validate the complete candidate with "
            "validate_mp_formula on positive and negative evidence, and store the exact latest "
            "validated formula in mp_formula. Let the controller publish only after independent official "
            "validation and durable XP artifact persistence. Do not use a custom AST.\n\n"
            + normalization_formula
        ),
        create_case=True,
        target_mode="mp",
        allow_save=True,
        allow_publish=True,
        trajectory=trajectory,
        recursion_limit=400,
    )
    taxonomy_trace_summary = trajectory.summary()
assert taxonomy_result.get("ok"), taxonomy_result
taxonomy_case_data = taxonomy_result.get("case") or {}
taxonomy_case = taxonomy_service.get_case(taxonomy_case_data["case_id"])
assert taxonomy_case["status"] == "submitted", taxonomy_case
formula = taxonomy_case["form"].get("mp_formula") or ""
assert formula.strip(), taxonomy_case

from taxonomy_agent.services.mp_artifacts import artifact_package, get_mp_artifact

artifact_metadata = taxonomy_result.get("mp_artifact")
assert artifact_metadata, taxonomy_result
stored_artifact = get_mp_artifact(artifact_metadata["artifact_id"])
assert stored_artifact is not None
assert stored_artifact.formula == formula.encode("utf-8")
assert stored_artifact.graph
assert stored_artifact.public_dict() == artifact_metadata
package_bytes = artifact_package(stored_artifact)

# Independent controller replay: the agents authored the formula; the controller only verifies it.
from mp_siem_sdk import MpEvidenceCase, MpSiemSdk, config_from_env

report = MpSiemSdk().validate(
    formula,
    [
        MpEvidenceCase(case_id="cisco_106100_first_hit", raw=raw),
        MpEvidenceCase(case_id="wrong_message_id", raw=wrong_id, expect="rejected"),
        MpEvidenceCase(case_id="truncated", raw=raw.split(" hit-cnt", 1)[0], expect="rejected"),
    ],
    config_from_env(),
)
assert report.ok, report.model_dump(mode="json")
assert report.formula_sha256 == artifact_metadata["formula_sha256"]
assert report.graph_sha256 == artifact_metadata["graph_sha256"]
actual = report.cases[0].actual_event or {}
expected_subset = {
    "time": "2023-02-12T10:00:30.000Z",
    "event_src.vendor": "cisco",
    "event_src.title": "asa",
    "event_src.category": "Firewall",
    "event_src.ip": "10.11.200.67",
    "action": "deny",
    "object": "connection",
    "status": "success",
    "protocol": "tcp",
    "src.ip": "182.67.171.242",
    "src.port": 14015,
    "dst.ip": "215.75.79.189",
    "dst.port": 22,
}
assert {key: actual.get(key) for key in expected_subset} == expected_subset, actual
assert actual.get("id"), actual
assert {
    "category.generic": "Access",
    "category.high": "Authorization",
    "category.low": "Network",
}.items() <= actual.items(), actual
assert {"PUB_DMZ", "first_hit", "0x6921d058", "0x00000000"} <= set(actual.values()), actual

from fastapi.testclient import TestClient
from taxonomy_agent.config import ApiSettings
from taxonomy_agent.entrypoints.api import create_app

with TestClient(create_app(
    ApiSettings(target_mode="mp", taxonomy="mp_siem_28.0"),
    taxonomy_service=taxonomy_service,
)) as client:
    downloaded_formula = client.get(f"/v1/mp-artifacts/{artifact_metadata['artifact_id']}/formula.xp")
    downloaded_package = client.get(f"/v1/mp-artifacts/{artifact_metadata['artifact_id']}/package.zip")
assert downloaded_formula.status_code == 200, downloaded_formula.text
assert downloaded_formula.content == formula.encode("utf-8")
assert downloaded_package.status_code == 200, downloaded_package.text
assert downloaded_package.content == package_bytes

from normalization_agent.storage.feedback import list_feedback as list_normalization_feedback

open_feedback = {
    "parser": parser_runtime.list_feedback("open", agent="parser"),
    "normalization": list_normalization_feedback(),
    "taxonomy": taxonomy_service.feedback("open")["items"],
}
assert not any(open_feedback.values()), open_feedback
FORMULA.write_text(formula.rstrip() + "\n", encoding="utf-8")
output = {
    "ok": True,
    "parser": {
        "case_id": parser_case_id,
        "research_id": parser_research_id,
        "decision": response.decision,
        "validate_calls": sum(
            row.get("event") == "tool_call" and row.get("name") == "validate_mp_formula"
            for row in parser_trace
        ),
    },
    "normalization": {
        "case_id": normalization_case["case_id"],
        "verdict": (normalization_case["form"].get("submitted_result") or {}).get("verdict"),
        "validate_calls": sum(
            row.get("event") == "tool_call" and row.get("name") == "validate_mp_formula"
            for row in normalization_trace
        ),
    },
    "taxonomy": {
        "case_id": taxonomy_case["case_id"],
        "verdict": (taxonomy_case["form"].get("submitted_result") or {}).get("verdict"),
        "trace": taxonomy_trace_summary,
        "mp_artifact": artifact_metadata,
        "package_sha256": hashlib.sha256(package_bytes).hexdigest(),
        "artifact_database": str(DATABASE),
    },
    "controller_validation": report.model_dump(mode="json"),
    "open_feedback": open_feedback,
    "formula_path": str(FORMULA),
}
REPORT.write_text(json.dumps(output, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
