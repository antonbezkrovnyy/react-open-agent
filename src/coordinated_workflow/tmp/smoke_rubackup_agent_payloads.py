"""Live smoke for the coordinated workflow on isolated parser_test and SQLite taxonomy."""

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
for package in (
    "coordinated_workflow",
    "rule_orchestration",
    "parser_agent",
    "normalization_agent",
    "taxonomy_agent",
):
    sys.path.insert(0, str(ROOT.parent / package / "src"))

os.environ["PARSER_DATABASE_URL"] = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"
os.environ["NORMALIZATION_DATABASE_URL"] = os.environ["PARSER_DATABASE_URL"]
os.environ["TAXONOMY_DATABASE_URL"] = f"sqlite:///{(ROOT / 'tmp' / 'rubackup_agent_taxonomy.db').as_posix()}"
os.environ.pop("PARSER_SEMANTIC_MODE", None)
os.environ.pop("TAXONOMY_SEMANTIC_MODE", None)

# Explicit live-test installation; production gets these values through Settings/env.
SDK = Path(r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\ptsiemsdk_28.0\packages")
CLI = SDK / "evt-sdk" / "release-siem-28-0" / "1.1.3007" / "cli"
os.environ.update({
    "MP_SIEM_SDK_NORMALIZER_CLI": str(CLI / "normalizer-cli.exe"),
    "MP_SIEM_SDK_RCC": str(CLI / "rcc.exe"),
    "MP_SIEM_SDK_TAXONOMY": str(SDK / "taxonomy" / "release-28.0" / "28.0.904" / "taxonomy.json"),
    "MP_SIEM_SDK_KB": str(SDK / "taxonomy" / "release-28.0" / "28.0.904"),
    "MP_SIEM_SDK_SCHEMA": str(ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "schema.json"),
    "MP_SIEM_SDK_APPENDIX": str(ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "appendix.xp"),
    "MP_SIEM_SDK_DOTNET_ROOT": r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\dotnet10",
    "MP_SIEM_DOCS_DIR": str(ROOT.parent.parent / "docs" / "mp_siem_28.0"),
    "SEARXNG_BASE_URL": "http://127.0.0.1:58080",
})
for required in (CLI / "normalizer-cli.exe", CLI / "rcc.exe", Path(os.environ["MP_SIEM_DOCS_DIR"])):
    assert required.exists(), f"Live smoke prerequisite missing: {required}"

from dotenv import load_dotenv

load_dotenv(ROOT.parent / "parser_agent" / ".env")

from parser_agent.services import runtime as parser_runtime
from normalization_agent.storage.models import Base as NormalizationBase
from normalization_agent.storage.db import SCHEMA_READY

REPORT = ROOT / "tmp" / "rubackup_agent_payloads.report.json"
DATABASE = ROOT / "tmp" / "rubackup_agent_taxonomy.db"
for artifact in (REPORT, DATABASE):
    artifact.unlink(missing_ok=True)

# Destructive fixture setup belongs to this isolated smoke, never to the production runner.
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
    synthetic_rubackup_603_bundle,
    synthetic_rubackup_603_spec,
)

spec = synthetic_rubackup_603_spec()
taxonomy_reference = load_mp_siem_28_taxonomy()
candidate = NativeBackend.lower(spec, taxonomy_reference)
selected = next(case for case in spec.evidence.cases if case.case_id == "ipv4_full_aware_timestamp")

parser_saved = parser_runtime.save_draft(candidate.parser)
parser_published = parser_runtime.publish_draft(parser_saved["draft_id"])
assert parser_published["ok"], parser_published
active_parser = parser_runtime.load_active()
actual_parser = next(item for item in active_parser.parsers if item.parser_id == spec.rule_id)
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
from taxonomy_agent.services.runtime import TaxonomyService

normalization_service = NormalizationService(active_parser, active_normalization)
taxonomy_service = TaxonomyService(normalization_service, taxonomy="mp_siem_28.0")
assert taxonomy_service.load_active().version == 0

from coordinated_workflow import CoordinatedRequest, run_coordinated
from coordinated_workflow.config import Settings

request = CoordinatedRequest(
    rule_id=spec.rule_id,
    case_id=selected.case_id,
    raw=selected.raw,
    context={"reference_time": "2026-12-21T00:00:00+00:00"},
    evidence=spec.evidence.model_dump(mode="json"),
    mp_formula=render_mp_formula(synthetic_rubackup_603_bundle()),
)
result = run_coordinated(
    request,
    settings=Settings(output_dir=str(ROOT / "tmp" / "workflow")),
    parser_snapshot=active_parser,
    normalization_snapshot=active_normalization,
    taxonomy_service=taxonomy_service,
)
assert result.ok, result.report()
assert result.stages["parser"]["decision"] == "reuse"
assert parser_runtime.load_active().version == active_parser.version
assert load_active_normalization().version == active_normalization.version
assert taxonomy_service.load_active().version == 0

from normalization_agent.storage.feedback import list_feedback as list_normalization_feedback

open_feedback = {
    "parser": parser_runtime.list_feedback("open", agent="parser"),
    "normalization": list_normalization_feedback(),
    "taxonomy": taxonomy_service.feedback("open")["items"],
}
assert not any(open_feedback.values()), open_feedback

run_dir = ROOT / "tmp" / "workflow" / result.run_id
(run_dir / "bundle.json").write_text(RuleController.dumps(result.candidate.bundle) + "\n", encoding="utf-8")
(run_dir / "formula.xp").write_text(result.formula + "\n", encoding="utf-8")
report = {
    **result.report(),
    "evidence": "synthetic_non_vendor_confirmed",
    "coordinated_publication": False,
    "parser_seed_release": active_parser.version,
    "normalization_seed_release": active_normalization.version,
    "taxonomy_seed_release": taxonomy_service.load_active().version,
    "open_feedback": open_feedback,
}
REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
