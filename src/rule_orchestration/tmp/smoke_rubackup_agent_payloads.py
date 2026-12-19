"""Sequential live WP5a onboarding/reuse smoke for the three existing agents."""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for package in ("rule_orchestration", "parser_agent", "normalization_agent", "taxonomy_agent"):
    sys.path.insert(0, str(ROOT.parent / package / "src"))

os.environ["PARSER_DATABASE_URL"] = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
os.environ["NORMALIZATION_DATABASE_URL"] = os.environ["PARSER_DATABASE_URL"]
os.environ["TAXONOMY_DATABASE_URL"] = f"sqlite:///{(ROOT / 'tmp' / 'rubackup_agent_taxonomy.db').as_posix()}"
os.environ.pop("PARSER_SEMANTIC_MODE", None)
os.environ.pop("TAXONOMY_SEMANTIC_MODE", None)

from dotenv import load_dotenv
from agent_core.trajectory import TrajectoryRecorder

load_dotenv(ROOT.parent / "parser_agent" / ".env")

from parser_agent.services import runtime as parser_runtime
from normalization_agent.storage.models import Base as NormalizationBase
from normalization_agent.storage.db import SCHEMA_READY

PARSER_TRACE = ROOT / "tmp" / "rubackup_agent_parser.trace.jsonl"
NORMALIZATION_TRACE = ROOT / "tmp" / "rubackup_agent_normalization.trace.jsonl"
TAXONOMY_TRACE = ROOT / "tmp" / "rubackup_agent_taxonomy.trace.jsonl"
REPORT = ROOT / "tmp" / "rubackup_agent_payloads.report.json"
DATABASE = ROOT / "tmp" / "rubackup_agent_taxonomy.db"
for artifact in (PARSER_TRACE, NORMALIZATION_TRACE, TAXONOMY_TRACE, REPORT, DATABASE):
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

from parser_agent.domain.models.contracts import parser_output_contract
from normalization_agent.services.publication import publish_draft as publish_normalization
from normalization_agent.storage.drafts import save_draft as save_normalization_draft
from normalization_agent.storage.releases import load_active as load_active_normalization
from rule_orchestration import (
    NativeBackend,
    RuleController,
    load_mp_siem_28_taxonomy,
    render_mp_formula,
    run_agent_candidate,
    synthetic_rubackup_603_spec,
)

spec = synthetic_rubackup_603_spec()
taxonomy_reference = load_mp_siem_28_taxonomy()
candidate = NativeBackend.lower(spec, taxonomy_reference)
raw = next(case.raw for case in spec.evidence.cases if case.case_id == "ipv4_full_aware_timestamp")
context = next(case.context for case in spec.evidence.cases if case.case_id == "ipv4_full_aware_timestamp")

# Fixture setup: real existing publication gates, not agent-created coordinated releases.
parser_saved = parser_runtime.save_draft(candidate.parser)
parser_published = parser_runtime.publish_draft(parser_saved["draft_id"])
assert parser_published["ok"], parser_published
active_parser = parser_runtime.load_active()
actual_parser = active_parser.parsers[0]
profile = candidate.normalization.normalization_profiles[0].model_copy(update={
    "parser_release": active_parser.version,
    "parser_schema_version": parser_output_contract(actual_parser, active_parser.version).schema_version,
})
normalization_candidate = candidate.normalization.model_copy(
    update={"version": 0, "normalization_profiles": [profile]},
).identified()
normalization_saved = save_normalization_draft(normalization_candidate, parser_release=active_parser.version)
normalization_published = publish_normalization(normalization_saved["draft_id"], parser_snapshot=active_parser)
assert normalization_published["ok"], normalization_published
active_normalization = load_active_normalization()

from normalization_agent.services.runtime import NormalizationService

normalization_service = NormalizationService(active_parser, active_normalization)

from taxonomy_agent.services.runtime import TaxonomyService

taxonomy_service = TaxonomyService(normalization_service, taxonomy="mp_siem_28.0")
assert taxonomy_service.load_active().version == 0

report = {
    "mode": "onboarding_reuse_not_clean_slate",
    "evidence": "synthetic_non_vendor_confirmed",
    "coordinated_publication": False,
    "parser_seed_release": active_parser.version,
    "normalization_seed_release": active_normalization.version,
    "taxonomy_seed_release": taxonomy_service.load_active().version,
    "stages": {},
}

# Stage 1: existing parser loop on the already active parser.
from parser_agent.agent.cli import make_agent
from parser_agent.agent.observation import run_observation

response, parser_research_id = run_observation(
    make_agent("coordinated"),
    raw,
    show_response=True,
    show_tools=False,
    compact_tools=True,
    trace_path=PARSER_TRACE,
    trace_context={"kind": "rubackup-coordinated-wp5a"},
    target_mode="coordinated",
)
parser_trace_rows = [json.loads(line) for line in PARSER_TRACE.read_text(encoding="utf-8").splitlines()]
parser_case_id = next(row["case_id"] for row in parser_trace_rows if row.get("event") == "trace_start")
parser_case = parser_runtime.get_case(parser_case_id)
assert parser_case and parser_case["status"] == "submitted", parser_case
assert response.decision == "reuse", response
assert parser_case["form"]["coordinated"] is True
assert parser_case["form"].get("coordinated_extraction"), parser_case["form"]
report["stages"]["parser"] = {
    "case_id": parser_case_id,
    "research_id": parser_research_id,
    "decision": response.decision,
    "status": parser_case["status"],
    "payload_present": True,
    "active_release_after": parser_runtime.load_active().version,
}
assert parser_runtime.load_active().version == active_parser.version

# Stage 2: existing normalization loop on the active profile, without save/publish.
from normalization_agent import agent as normalization_agent
from normalization_agent.services.workbench import normalization_work

normalization_case = normalization_service.start_case(actual_parser.parser_id, raw, context.model_dump(mode="json"))
normalization_result = normalization_agent.suggest(
    "For coordinated onboarding/reuse, inspect the active profile and provide the closed "
    "coordinated transformation operations for this parser. Set coordinated=true and the "
    "coordinated_payload, preserve the existing profile, and do not save or publish.",
    raw,
    actual_parser.parser_id,
    normalization_work(active_normalization, actual_parser.parser_id),
    parser_snapshot=active_parser,
    normalization_snapshot=active_normalization,
    allow_save=False,
    allow_publish=False,
    case_id=normalization_case["case_id"],
    trajectory_path=NORMALIZATION_TRACE,
    checkpoint_interval=2,
    target_mode="coordinated",
)
assert normalization_result.get("ok"), normalization_result
normalization_case = normalization_service.get_case(normalization_case["case_id"])
assert normalization_case and normalization_case["status"] == "submitted", normalization_case
assert normalization_case["form"]["coordinated"] is True
assert normalization_case["form"].get("coordinated_payload"), normalization_case["form"]
normalization_verdict = (normalization_case["form"].get("submitted_result") or {}).get("verdict")
assert normalization_verdict == "reuse", normalization_verdict
report["stages"]["normalization"] = {
    "case_id": normalization_case["case_id"],
    "status": normalization_case["status"],
    "verdict": normalization_verdict,
    "payload_count": len(normalization_case["form"]["coordinated_payload"]),
    "result_ok": normalization_result.get("ok"),
}

# Stage 3: existing taxonomy loop on the selected 28.0 seed, without save/publish.
from taxonomy_agent import agent as taxonomy_agent

with TrajectoryRecorder(TAXONOMY_TRACE, {"smoke": "rubackup-coordinated-wp5a"}) as taxonomy_trajectory:
    taxonomy_result = taxonomy_agent.suggest(
        taxonomy_service,
        actual_parser.parser_id,
        raw,
        task=(
            "For coordinated onboarding/reuse, inspect the normalized observation, complete the "
            "ordinary mapping research, and provide the closed neutral coordinated_event with "
            "logical value references. Do not save or publish."
        ),
        create_case=True,
        allow_save=False,
        allow_publish=False,
        trajectory=taxonomy_trajectory,
        recursion_limit=140,
        target_mode="coordinated",
    )
    taxonomy_trace_summary = taxonomy_trajectory.summary()
assert taxonomy_result.get("ok"), taxonomy_result
taxonomy_case_data = taxonomy_result.get("case") or {}
taxonomy_case_id = taxonomy_case_data.get("case_id")
taxonomy_case = taxonomy_service.get_case(taxonomy_case_id)
assert taxonomy_case and taxonomy_case["status"] == "submitted", taxonomy_case
assert taxonomy_case["form"].get("coordinated_event"), taxonomy_case["form"]
taxonomy_verdict = (taxonomy_case["form"].get("submitted_result") or {}).get("verdict")
assert taxonomy_verdict == "new_mapping", taxonomy_verdict
assert taxonomy_service.load_active().version == 0
report["stages"]["taxonomy"] = {
    "case_id": taxonomy_case_id,
    "status": taxonomy_case["status"],
    "verdict": taxonomy_verdict,
    "payload_present": True,
    "active_release_after": taxonomy_service.load_active().version,
    "trace": taxonomy_trace_summary,
}

# Deterministic acceptance: local case payloads -> one canonical RuleSpec -> both backends.
run = run_agent_candidate(
    {
        "rule_id": actual_parser.parser_id,
        "description": actual_parser.description,
        "extraction": parser_case["form"]["coordinated_extraction"],
    },
    {
        "rule_id": actual_parser.parser_id,
        "transformations": normalization_case["form"]["coordinated_payload"],
    },
    {
        "rule_id": actual_parser.parser_id,
        "event": taxonomy_case["form"]["coordinated_event"],
    },
    evidence=spec.evidence,
)
bundle = run.bundle
native = bundle.target("native")
mp = bundle.target("mp_siem_28.0")
assert run.native.replay is not None and run.native.replay.ok
assert len(run.native.replay.cases) == 6
assert native.states.validation.state == "passed"
assert native.states.replay.state == "passed"
assert mp.states.validation.state == "passed"
assert mp.states.replay.state == "pending"
assert mp.states.external.state == "unavailable"
assert native.release is None
formula = render_mp_formula(bundle)
round_tripped = RuleController.loads(RuleController.dumps(bundle))
assert render_mp_formula(round_tripped) == formula

from normalization_agent.storage.feedback import list_feedback as list_normalization_feedback

open_feedback = {
    "parser": parser_runtime.list_feedback("open", agent="parser"),
    "normalization": list_normalization_feedback(),
    "taxonomy": taxonomy_service.feedback("open")["items"],
}
assert not any(open_feedback.values()), open_feedback
report["acceptance"] = {
    "spec_hash": bundle.spec.content_hash,
    "evidence_hash": bundle.spec.evidence_hash,
    "native_replay_cases": len(run.native.replay.cases),
    "native_validation": native.states.validation.state,
    "native_replay": native.states.replay.state,
    "mp_validation": mp.states.validation.state,
    "mp_replay": mp.states.replay.state,
    "mp_external": mp.states.external.state,
    "formula_matches_round_trip": True,
    "open_feedback": open_feedback,
}
report["ok"] = True
REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
