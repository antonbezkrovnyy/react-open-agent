"""Verify that all three live LLM agents actually invoke validate_mp_formula."""

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
for package in ("rule_orchestration", "parser_agent", "normalization_agent", "taxonomy_agent"):
    sys.path.insert(0, str(ROOT.parent / package / "src"))

SDK = Path(r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\ptsiemsdk_28.0\packages")
CLI = SDK / "evt-sdk" / "release-siem-28-0" / "1.1.3007" / "cli"
os.environ.update({
    "PARSER_DATABASE_URL": "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test",
    "NORMALIZATION_DATABASE_URL": "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test",
    "TAXONOMY_DATABASE_URL": f"sqlite:///{(ROOT.parent / 'rule_orchestration' / 'tmp' / 'rubackup_agent_taxonomy.db').as_posix()}",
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
from agent_core.trajectory import TrajectoryRecorder

load_dotenv(ROOT.parent / "parser_agent" / ".env")

from parser_agent.services.runtime import runtime as parser_runtime
from normalization_agent.storage.models import Base as NormalizationBase
from normalization_agent.storage.db import SCHEMA_READY
from normalization_agent.storage.releases import load_active as load_active_normalization
from rule_orchestration import NativeBackend, load_mp_siem_28_taxonomy, synthetic_rubackup_603_spec
from parser_agent.domain.models.contracts import parser_output_contract
from normalization_agent.services.publication import publish_draft as publish_normalization
from normalization_agent.storage.drafts import save_draft as save_normalization_draft

# Reset only the isolated test schemas. No other DB-hungry run may execute concurrently.
taxonomy_database = ROOT.parent / "rule_orchestration" / "tmp" / "rubackup_agent_taxonomy.db"
taxonomy_database.unlink(missing_ok=True)
target = parser_runtime.engine()
parser_runtime.Base.metadata.drop_all(target)
NormalizationBase.metadata.drop_all(target)
with target.begin() as connection:
    connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    connection.exec_driver_sql("DROP TABLE IF EXISTS normalization_alembic_version")
parser_runtime.Base.metadata.create_all(target)
NormalizationBase.metadata.create_all(target)
SCHEMA_READY.clear()

formula = (ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "formula.xp").read_text(encoding="utf-8")
spec = synthetic_rubackup_603_spec()
evidence_case = next(case for case in spec.evidence.cases if case.case_id == "ipv4_full_aware_timestamp")

candidate = NativeBackend.lower(spec, load_mp_siem_28_taxonomy())
saved = parser_runtime.save_draft(candidate.parser)
assert parser_runtime.publish_draft(saved["draft_id"])["ok"]
active_parser = parser_runtime.load_active()
profile = candidate.normalization.normalization_profiles[0].model_copy(update={
    "parser_release": active_parser.version,
    "parser_schema_version": parser_output_contract(active_parser.parsers[0], active_parser.version).schema_version,
})
normalization_candidate = candidate.normalization.model_copy(update={
    "version": 0,
    "normalization_profiles": [profile],
}).identified()
normalization_saved = save_normalization_draft(normalization_candidate, parser_release=active_parser.version)
assert publish_normalization(normalization_saved["draft_id"], parser_snapshot=active_parser)["ok"]
parser_definition = active_parser.parsers[0]
active_normalization = load_active_normalization()

PARSER_TRACE = ROOT / "tmp" / "live_parser_sdk.trace.jsonl"
NORMALIZATION_TRACE = ROOT / "tmp" / "live_normalization_sdk.trace.jsonl"
TAXONOMY_TRACE = ROOT / "tmp" / "live_taxonomy_sdk.trace.jsonl"
for path in (PARSER_TRACE, NORMALIZATION_TRACE, TAXONOMY_TRACE):
    path.unlink(missing_ok=True)

from parser_agent.agent.cli import make_agent
from parser_agent.agent.observation import run_observation

response, research_id = run_observation(
    make_agent("coordinated"),
    evidence_case.raw,
    show_response=True,
    show_tools=False,
    compact_tools=True,
    trace_path=PARSER_TRACE,
    trace_context={"kind": "mp-sdk-validate-live"},
    coordinated=True,
    target_mode="coordinated",
    mp_formula=formula,
)
parser_trace = [json.loads(line) for line in PARSER_TRACE.read_text(encoding="utf-8").splitlines()]
parser_case_id = next(row["case_id"] for row in parser_trace if row.get("event") == "trace_start")
parser_case = parser_runtime.get_case(parser_case_id)
assert response.decision == "reuse", response
assert parser_case["status"] == "submitted", parser_case
assert (parser_case["form"].get("mp_formula") or "").strip() == formula.strip()
parser_validation_calls = [row for row in parser_trace if row.get("event") == "tool_call" and row.get("name") == "validate_mp_formula"]
assert parser_validation_calls, "Parser did not invoke validate_mp_formula"

from normalization_agent import agent as normalization_agent
from normalization_agent.services.runtime import NormalizationService
from normalization_agent.services.workbench import normalization_work
from taxonomy_agent.services.runtime import TaxonomyService

normalization_service = NormalizationService(parser_runtime.load_active(), active_normalization)
normalization_case = normalization_service.start_case(parser_definition.parser_id, evidence_case.raw, evidence_case.context.model_dump(mode="json"))
normalization_result = normalization_agent.suggest(
    "The complete formula.xp is supplied below. Validate it with validate_mp_formula on this RAW, "
    "then submit the same formula in mp_formula and the coordinated operations in coordinated_payload. "
    "Do not publish or change the active profile.\n\n" + formula,
    evidence_case.raw,
    parser_definition.parser_id,
    normalization_work(active_normalization, parser_definition.parser_id),
    parser_snapshot=parser_runtime.load_active(),
    normalization_snapshot=active_normalization,
    allow_save=False,
    allow_publish=False,
    target_mode="coordinated",
    case_id=normalization_case["case_id"],
    trajectory_path=NORMALIZATION_TRACE,
    checkpoint_interval=2,
)
assert normalization_result.get("ok"), normalization_result
normalization_trace = [json.loads(line) for line in NORMALIZATION_TRACE.read_text(encoding="utf-8").splitlines()]
normalization_case = normalization_service.get_case(normalization_case["case_id"])
assert normalization_case["status"] == "submitted", normalization_case
assert (normalization_case["form"].get("mp_formula") or "").strip() == formula.strip()
normalization_validation_calls = [row for row in normalization_trace if row.get("event") == "tool_call" and row.get("name") == "validate_mp_formula"]
assert normalization_validation_calls, "Normalization did not invoke validate_mp_formula"

from taxonomy_agent import agent as taxonomy_agent

taxonomy_service = TaxonomyService(normalization_service, taxonomy="mp_siem_28.0")
with TrajectoryRecorder(TAXONOMY_TRACE, {"kind": "mp-sdk-validate-live"}) as trajectory:
    taxonomy_result = taxonomy_agent.suggest(
        taxonomy_service,
        parser_definition.parser_id,
        evidence_case.raw,
        task=(
            "The complete formula.xp is supplied below. Validate it with validate_mp_formula on this RAW, "
            "then submit the same formula in mp_formula and the neutral coordinated_event. Do not publish.\n\n"
            + formula
        ),
        create_case=True,
        target_mode="coordinated",
        allow_save=False,
        allow_publish=False,
        trajectory=trajectory,
        recursion_limit=140,
    )
    trace_summary = trajectory.summary()
assert taxonomy_result.get("ok"), taxonomy_result
taxonomy_case_data = taxonomy_result.get("case") or {}
taxonomy_case = taxonomy_service.get_case(taxonomy_case_data["case_id"])
assert taxonomy_case["status"] == "submitted", taxonomy_case
assert (taxonomy_case["form"].get("mp_formula") or "").strip() == formula.strip()
taxonomy_trace = [json.loads(line) for line in TAXONOMY_TRACE.read_text(encoding="utf-8").splitlines()]
taxonomy_validation_calls = [row for row in taxonomy_trace if row.get("event") == "tool_call" and row.get("name") == "validate_mp_formula"]
assert taxonomy_validation_calls, "Taxonomy did not invoke validate_mp_formula"

from normalization_agent.storage.feedback import list_feedback as list_normalization_feedback

open_feedback = {
    "parser": parser_runtime.list_feedback("open", agent="parser"),
    "normalization": list_normalization_feedback(),
    "taxonomy": taxonomy_service.feedback("open")["items"],
}
assert not any(open_feedback.values()), open_feedback
report = {
    "ok": True,
    "parser": {"case_id": parser_case_id, "decision": response.decision, "validate_calls": len(parser_validation_calls)},
    "normalization": {"case_id": normalization_case["case_id"], "validate_calls": len(normalization_validation_calls)},
    "taxonomy": {"case_id": taxonomy_case["case_id"], "validate_calls": len(taxonomy_validation_calls), "trace": trace_summary},
    "open_feedback": open_feedback,
}
Path("tmp/live_agent_sdk.report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
