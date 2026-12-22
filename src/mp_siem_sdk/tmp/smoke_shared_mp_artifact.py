"""Author and download one MP XP artifact in the persistent shared runtime database."""

# ruff: noqa: E402 - package paths and official SDK environment precede staged imports.

import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
for package in ("parser_agent", "normalization_agent", "taxonomy_agent"):
    sys.path.insert(0, str(ROOT.parent / package / "src"))

SDK = Path(r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\ptsiemsdk_28.0\packages")
CLI = SDK / "evt-sdk" / "release-siem-28-0" / "1.1.3007" / "cli"
DATABASE_URL = "postgresql+psycopg://log_runtime:log-runtime-local-only@127.0.0.1:55434/log_runtime"
TRACE = ROOT / "tmp" / "shared_mp_artifact.trace.jsonl"
REPAIR_TRACE = ROOT / "tmp" / "shared_mp_artifact_repair.trace.jsonl"
REPORT = ROOT / "tmp" / "shared_mp_artifact.report.json"
FORMULA = ROOT / "tmp" / "shared_formula.xp"
PACKAGE = ROOT / "tmp" / "shared_xp.zip"
os.environ.update({
    "PARSER_DATABASE_URL": DATABASE_URL,
    "NORMALIZATION_DATABASE_URL": DATABASE_URL,
    "TAXONOMY_DATABASE_URL": DATABASE_URL,
    "MP_SIEM_SDK_NORMALIZER_CLI": str(CLI / "normalizer-cli.exe"),
    "MP_SIEM_SDK_RCC": str(CLI / "rcc.exe"),
    "MP_SIEM_SDK_TAXONOMY": str(SDK / "taxonomy" / "release-28.0" / "28.0.904" / "taxonomy.json"),
    "MP_SIEM_SDK_KB": str(SDK / "taxonomy" / "release-28.0" / "28.0.904"),
    "MP_SIEM_SDK_SCHEMA": str(ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "schema.json"),
    "MP_SIEM_SDK_APPENDIX": str(ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "appendix.xp"),
    "MP_SIEM_SDK_DOTNET_ROOT": r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\dotnet10",
    "MP_SIEM_DOCS_DIR": str(ROOT.parent.parent / "docs" / "mp_siem_28.0"),
})

from dotenv import load_dotenv

load_dotenv(ROOT.parent / "parser_agent" / ".env")

from agent_core.trajectory import TrajectoryRecorder
import httpx
from normalization_agent.domain.models.registry import NormalizationResult
from taxonomy_agent import agent as taxonomy_agent
from taxonomy_agent.services.mp_artifacts import get_mp_artifact, list_mp_artifacts
from taxonomy_agent.services.runtime import TaxonomyService

for artifact in (TRACE, REPAIR_TRACE, REPORT, FORMULA, PACKAGE):
    artifact.unlink(missing_ok=True)
fixture = json.loads(
    (ROOT.parent / "taxonomy_agent" / "tests" / "fixtures" / "cisco_first_hit.json").read_text(encoding="utf-8"),
)
context = {"timezone": "Europe/Moscow", "reference_time": "2023-02-12T13:00:30+03:00"}
service = TaxonomyService(taxonomy="mp_siem_28.0")
parser_id = "cisco.asa.106100.acl_hit"
normalized = NormalizationResult.model_validate(service.normalization_service.normalize(parser_id, fixture["raw"], context))
assert normalized.ok and not normalized.errors, normalized.errors
existing = next(
    (
        item
        for item in list_mp_artifacts(parser_id=parser_id, limit=100)
        if item["taxonomy_release"] == service.load_active().version
    ),
    None,
)
result = None
attempts = 0
if existing is not None:
    result = {
        "ok": True,
        "mp_artifact": existing,
        "case": {"case_id": existing["case_id"]},
        "research_id": existing["research_id"],
    }


def author(*, formula: str | None = None, repair: bool = False) -> dict:
    task = (
        "Reuse or minimally extend the active mapping for this normalized observation, preserve every "
        "validated semantic assignment, complete formula.xp through official validation, and let the "
        "controller publish only after independent official replay and durable XP persistence."
    )
    if repair:
        task = (
            "The previous independent official replay normalized parser-owned negative cases. Use the complete "
            "inspection.negative_evidence and exact validation diffs, repair applicability/domain guards with "
            "official XP while preserving the positive event and valid assignments, then replay every positive "
            "and negative case. Publish only through the controller after durable XP persistence."
        )
    trace_path = REPAIR_TRACE if repair else TRACE
    with TrajectoryRecorder(trace_path, {"kind": "shared-runtime-mp-xp-repair" if repair else "shared-runtime-mp-xp"}) as trajectory:
        return taxonomy_agent.suggest(
            service,
            parser_id,
            fixture["raw"],
            task=task,
            context=context,
            create_case=True,
            target_mode="mp",
            allow_save=True,
            allow_publish=True,
            trajectory=trajectory,
            recursion_limit=400,
            mp_formula=formula,
        )


resume_research_id = os.getenv("SHARED_MP_REPAIR_FROM_CASE") if result is None else None
if resume_research_id is not None:
    previous = service.research(int(resume_research_id))
    assert previous is not None
    previous_case = service.get_case(previous["case_id"])
    result = author(formula=previous_case["form"]["mp_formula"], repair=True)
    attempts = 2
elif result is None:
    result = author()
    attempts = 1
if resume_research_id is None and result is not None and result.get("error") == "taxonomy_mp_validation_failed":
    previous_formula = result["case"]["form"]["mp_formula"]
    result = author(formula=previous_formula, repair=True)
    attempts += 1
assert result.get("ok"), {"error": result.get("error"), "mp_validation": result.get("mp_validation")}
metadata = result["mp_artifact"]
stored = get_mp_artifact(metadata["artifact_id"])
assert stored is not None
assert stored.formula
assert stored.graph
mapped = service.map_normalized(
    normalized,
    parser_release=service.normalization_service.parser_snapshot.version,
    normalization_release=service.normalization_service.snapshot.version,
)
assert mapped.ok, mapped.errors
assert service.feedback("open")["items"] == []

with httpx.Client(timeout=120) as client:
    detail = client.get(f"http://127.0.0.1:8880/v1/mp-artifacts/{metadata['artifact_id']}")
    formula_response = client.get(f"http://127.0.0.1:8880/v1/mp-artifacts/{metadata['artifact_id']}/formula.xp")
    package_response = client.get(f"http://127.0.0.1:8880/v1/mp-artifacts/{metadata['artifact_id']}/package.zip")
assert detail.status_code == 200, detail.text
assert detail.json()["artifact"] == metadata
assert formula_response.status_code == 200, formula_response.text
assert formula_response.content == stored.formula
assert package_response.status_code == 200, package_response.text
FORMULA.write_bytes(stored.formula)
PACKAGE.write_bytes(package_response.content)
output = {
    "ok": True,
    "case_id": result["case"]["case_id"],
    "research_id": result["research_id"],
    "authoring_attempts": attempts,
    "parser_id": parser_id,
    "parser_release": service.normalization_service.parser_snapshot.version,
    "normalization_release": service.normalization_service.snapshot.version,
    "taxonomy_release": service.load_active().version,
    "artifact": metadata,
    "package_sha256": hashlib.sha256(PACKAGE.read_bytes()).hexdigest(),
    "download_url": f"http://127.0.0.1:8880/v1/mp-artifacts/{metadata['artifact_id']}/package.zip",
    "external_acceptance": "not_run",
    "open_feedback": [],
}
REPORT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(output, ensure_ascii=False, indent=2))
