"""Replay the preserved live Cisco case into a durable downloadable XP artifact."""

# ruff: noqa: E402 - official SDK environment precedes package imports.

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
for package in ("parser_agent", "normalization_agent", "taxonomy_agent"):
    sys.path.insert(0, str(ROOT.parent / package / "src"))
sys.path.insert(0, str(ROOT.parent / "parser_agent"))

SDK = Path(r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\ptsiemsdk_28.0\packages")
CLI = SDK / "evt-sdk" / "release-siem-28-0" / "1.1.3007" / "cli"
DATABASE = ROOT / "tmp" / "cisco_agent_taxonomy.db"
FORMULA = ROOT / "tmp" / "cisco_agent_formula.xp"
REPORT = ROOT / "tmp" / "cisco_agent_xp_recovery.report.json"
os.environ.update({
    "PARSER_DATABASE_URL": "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test",
    "NORMALIZATION_DATABASE_URL": "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test",
    "TAXONOMY_DATABASE_URL": f"sqlite:///{DATABASE.as_posix()}",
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

from fastapi.testclient import TestClient
from normalization_agent.domain.models.registry import FieldDefinition, NormalizationSnapshot
from normalization_agent.services.runtime import NormalizationService
from parser_agent.services.runtime import runtime as parser_runtime
from taxonomy_agent.config import ApiSettings
from taxonomy_agent.domain.models.mapping import TaxonomyObservation
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.entrypoints.api import create_app
from taxonomy_agent.services.mp_artifacts import (
    artifact_package,
    get_mp_artifact,
    list_mp_artifacts,
    prepare_mp_artifact,
)
from taxonomy_agent.services.runtime import TaxonomyService

connection = sqlite3.connect(DATABASE)
result = json.loads(connection.execute("select response from taxonomy_research where id = 1").fetchone()[0])
observation_payload = json.loads(connection.execute("select observation from taxonomy_research where id = 1").fetchone()[0])
candidate = TaxonomySnapshot.model_validate(result["work"])
observation = TaxonomyObservation.model_validate(observation_payload["observation"])
case = json.loads(connection.execute(
    "select payload from taxonomy_cases where case_id = ?",
    (result["case"]["case_id"],),
).fetchone()[0])
formula = case["form"]["mp_formula"]
preview = result["preview"]
assert preview["ok"] is True

active_parser = parser_runtime.load_active()
parser_definition = next(item for item in active_parser.parsers if item.parser_id == observation.parser.parser_id)
fields = [FieldDefinition.model_validate(item) for item in observation_payload["field_metadata"]]
normalization_service = NormalizationService(
    active_parser,
    NormalizationSnapshot(version=observation.parser.normalization_release, normalization_fields=fields),
)
service = TaxonomyService(normalization_service, taxonomy="mp_siem_28.0")
prepared = prepare_mp_artifact(
    observation,
    negative_evidence=list(parser_definition.negative_evidence),
    case_id=result["case"]["case_id"],
    research_id=1,
    runtime_run_id=None,
    taxonomy="mp_siem_28.0",
    formula=formula,
    expected_event=preview["event"],
)
assert prepared.get("ok"), prepared
existing = next(
    (
        item
        for item in list_mp_artifacts(parser_id=observation.parser.parser_id, limit=100)
        if item["case_id"] == result["case"]["case_id"]
    ),
    None,
)
if existing is None:
    saved = service.save_draft(
        candidate,
        normalization_release=observation.parser.normalization_release,
        base_release=service.load_active().version,
    )
    assert saved.get("ok"), saved
    published = service.publish_draft(saved["draft_id"], mp_artifact=prepared["artifact"])
    assert published.get("ok"), published
    metadata = published["mp_artifact"]
else:
    metadata = existing
stored = get_mp_artifact(metadata["artifact_id"])
assert stored is not None
assert stored.formula == formula.encode("utf-8")
assert stored.graph
package = artifact_package(stored)

with TestClient(create_app(
    ApiSettings(target_mode="mp", taxonomy="mp_siem_28.0"),
    taxonomy_service=service,
)) as client:
    formula_response = client.get(f"/v1/mp-artifacts/{metadata['artifact_id']}/formula.xp")
    package_response = client.get(f"/v1/mp-artifacts/{metadata['artifact_id']}/package.zip")
    listed = client.get("/v1/mp-artifacts")
assert formula_response.status_code == 200, formula_response.text
assert formula_response.content == stored.formula
assert package_response.status_code == 200, package_response.text
assert package_response.content == package
assert listed.json()["total"] == 1
assert service.feedback("open")["items"] == []
FORMULA.write_text(formula.rstrip() + "\n", encoding="utf-8")
output = {
    "ok": True,
    "case_id": result["case"]["case_id"],
    "research_id": 1,
    "taxonomy_release": metadata["taxonomy_release"],
    "artifact": metadata,
    "package_sha256": hashlib.sha256(package).hexdigest(),
    "download_verified": True,
    "external_acceptance": "not_run",
    "open_feedback": [],
}
REPORT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(output, ensure_ascii=False, indent=2))
