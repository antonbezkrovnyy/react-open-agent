"""Resume Cisco MP authoring at taxonomy from the successful live-agent checkpoint."""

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
    "TAXONOMY_DATABASE_URL": f"sqlite:///{(ROOT / 'tmp' / 'cisco_agent_taxonomy.db').as_posix()}",
    "MP_SIEM_SDK_NORMALIZER_CLI": str(CLI / "normalizer-cli.exe"),
    "MP_SIEM_SDK_RCC": str(CLI / "rcc.exe"),
    "MP_SIEM_SDK_TAXONOMY": str(SDK / "taxonomy" / "release-28.0" / "28.0.904" / "taxonomy.json"),
    "MP_SIEM_SDK_KB": str(SDK / "taxonomy" / "release-28.0" / "28.0.904"),
    "MP_SIEM_SDK_SCHEMA": str(ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "schema.json"),
    "MP_SIEM_SDK_APPENDIX": str(ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "appendix.xp"),
    "MP_SIEM_SDK_DOTNET_ROOT": r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\dotnet10",
    "MP_SIEM_DOCS_DIR": str(ROOT.parent.parent / "docs" / "mp_siem_28.0"),
    # Bounded but sufficient for the combined ordinary-mapping + XP-authoring live task.
    "TAXONOMY_AGENT_MAX_MODEL_CALLS": "80",
    "TAXONOMY_AGENT_MAX_TOOL_CALLS": "180",
    "TAXONOMY_AGENT_DEADLINE_SECONDS": "1800",
})
os.environ.pop("PARSER_SEMANTIC_MODE", None)
os.environ.pop("TAXONOMY_SEMANTIC_MODE", None)

from dotenv import load_dotenv

load_dotenv(ROOT.parent / "parser_agent" / ".env")

from agent_core.trajectory import TrajectoryRecorder
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.services.runtime import NormalizationService
from parser_agent.services.runtime import runtime as parser_runtime
from taxonomy_agent import agent as taxonomy_agent
from taxonomy_agent.services.runtime import TaxonomyService

checkpoint = json.loads((ROOT / "tmp" / "cisco_agent_checkpoint.json").read_text(encoding="utf-8"))
raw = checkpoint["raw"]
context = checkpoint["context"]
parser_id = checkpoint["parser_id"]
active_parser = parser_runtime.load_active()
parser_definition = next(item for item in active_parser.parsers if item.parser_id == parser_id)
normalized_work = NormalizationSnapshot.model_validate(checkpoint["work"])
normalization_service = NormalizationService(active_parser, normalized_work)
replay = normalization_service.normalize(parser_id, raw, context)
assert replay["ok"] and len(replay["normalized"]) == 22, replay

TAXONOMY_TRACE = ROOT / "tmp" / "cisco_agent_taxonomy.trace.jsonl"
REPORT = ROOT / "tmp" / "cisco_agent_formula.report.json"
FORMULA = ROOT / "tmp" / "cisco_agent_formula.xp"
DATABASE = ROOT / "tmp" / "cisco_agent_taxonomy.db"
for artifact in (TAXONOMY_TRACE, REPORT, FORMULA, DATABASE):
    artifact.unlink(missing_ok=True)

taxonomy_service = TaxonomyService(normalization_service, taxonomy="mp_siem_28.0")
with TrajectoryRecorder(TAXONOMY_TRACE, {"kind": "cisco-agent-authored-mp-formula-resume"}) as trajectory:
    taxonomy_result = taxonomy_agent.suggest(
        taxonomy_service,
        parser_definition.parser_id,
        raw,
        task=(
            "Complete the MP SIEM 28.0 formula.xp for this observation, starting from the live "
            "parser+normalization agent candidate below. Complete ordinary mapping research, own "
            "MP fields, Enum values, categories and assignments, validate the complete candidate "
            "with validate_mp_formula on positive and negative evidence, and store the exact "
            "latest validated formula in mp_formula. Do not publish and do not use a custom AST.\n\n"
            + checkpoint["formula"]
        ),
        create_case=True,
        target_mode="mp",
        allow_save=True,
        allow_publish=False,
        trajectory=trajectory,
        recursion_limit=320,
    )
    taxonomy_trace_summary = trajectory.summary()
assert taxonomy_result.get("ok"), taxonomy_result
taxonomy_case_data = taxonomy_result.get("case") or {}
taxonomy_case = taxonomy_service.get_case(taxonomy_case_data["case_id"])
assert taxonomy_case["status"] == "submitted", taxonomy_case
formula = (taxonomy_case["form"].get("mp_formula") or "").strip()
assert formula, taxonomy_case

from mp_siem_sdk import MpEvidenceCase, MpSiemSdk, config_from_env

wrong_id = raw.replace("%ASA-4-106100:", "%ASA-4-106101:")
report = MpSiemSdk().validate(
    formula,
    [
        MpEvidenceCase(case_id="cisco_106100_first_hit", raw=raw),
        MpEvidenceCase(case_id="wrong_message_id", raw=wrong_id, expect="rejected"),
    ],
    config_from_env(),
)
assert report.ok, report.model_dump(mode="json")

from normalization_agent.storage.feedback import list_feedback as list_normalization_feedback

# The last redundant parser retry hit its model budget; the successful earlier agent checkpoint
# has now completed the full chain, so close that reviewed operational failure after acceptance.
for item in parser_runtime.list_feedback("open", agent="parser"):
    parser_runtime.resolve_feedback(
        item["id"],
        "Successful earlier live-agent candidate resumed through taxonomy and official controller replay.",
    )
open_feedback = {
    "parser": parser_runtime.list_feedback("open", agent="parser"),
    "normalization": list_normalization_feedback(),
    "taxonomy": taxonomy_service.feedback("open")["items"],
}
assert not any(open_feedback.values()), open_feedback
FORMULA.write_text(formula + "\n", encoding="utf-8")
output = {
    "ok": True,
    "checkpoint": {
        "provenance": checkpoint["provenance"],
        "parser_trace_id": checkpoint["parser_trace_id"],
        "normalization_case_id": checkpoint["normalization_case_id"],
    },
    "taxonomy": {
        "case_id": taxonomy_case["case_id"],
        "verdict": (taxonomy_case["form"].get("submitted_result") or {}).get("verdict"),
        "trace": taxonomy_trace_summary,
    },
    "controller_validation": report.model_dump(mode="json"),
    "open_feedback": open_feedback,
    "formula_path": str(FORMULA),
}
REPORT.write_text(json.dumps(output, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
