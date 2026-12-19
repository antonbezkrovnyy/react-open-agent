"""Exercise all three agent-facing MP tools against the real official SDK."""

import os
from pathlib import Path
from types import SimpleNamespace
import sys

ROOT = Path(__file__).resolve().parents[1]
for package in ("parser_agent", "normalization_agent", "taxonomy_agent"):
    sys.path.insert(0, str(ROOT.parent / package / "src"))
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
})

from parser_agent.agent import tools as parser_tools
from normalization_agent.agent import tools as normalization_tools
from taxonomy_agent.agent import tools as taxonomy_tools
from taxonomy_agent.agent.session import TaxonomySession
from taxonomy_agent.domain.models.mapping import ParserMetadata, TaxonomyObservation
from taxonomy_agent.services.runtime import TaxonomyService
from normalization_agent.domain.models.registry import NormalizationContext, NormalizationSnapshot
from normalization_agent.services.runtime import NormalizationService
from parser_agent.domain.models.registry import RegistrySnapshot
from mp_siem_sdk import MpEvidenceCase

formula = (ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "formula.xp").read_text(encoding="utf-8")
evidence = [MpEvidenceCase(
    case_id="ipv4",
    raw="192.0.2.1 RuBackup: CEF:0|RuBackup|RuBackup|1.0|603|Pool group deleted|6|user=admin src=192.0.2.10/backup/pool eventTime=2026-12-18T12:34:56+03:00",
    expected_event={
        "time": "2026-12-18T12:34:56.000+03:00",
        "id": "PT_Astra_RuBackup_syslog_603_Pool_group_deleted",
        "event_src.vendor": "astra",
        "event_src.title": "rubackup",
        "event_src.category": "Backup server",
        "action": "remove",
        "object": "resource",
        "status": "success",
        "importance": "info",
        "subject": "account",
        "subject.account.name": "admin",
        "object.type": "pool group",
        "src.ip": "192.0.2.10",
        "event_src.ip": "192.0.2.1",
        "msgid": "603",
    },
)]

reports = {}
reports["parser"] = parser_tools.validate_mp_formula.func(formula, evidence)

normalization_session = SimpleNamespace(parser_id="rubackup.603.pool_group_deleted", message="", raw="raw", work={}, saved_drafts=set(), allow_save=False)
normalization_registry = {item.name: item for item in normalization_tools.build_tools(normalization_session, target_mode="mp")}
reports["normalization"] = normalization_registry["validate_mp_formula"].invoke({"formula": formula, "evidence": evidence})

observation = TaxonomyObservation(
    event_description="RuBackup 603",
    parser=ParserMetadata(parser_id="rubackup.603.pool_group_deleted", family="rubackup.603", parser_release=1, normalization_release=1),
    normalized=[],
    unused_captures=[],
    context=NormalizationContext(),
    raw_evidence=evidence[0].raw,
)
taxonomy_service = TaxonomyService(NormalizationService(RegistrySnapshot(version=1), NormalizationSnapshot(version=1)), taxonomy="mp_siem_28.0", semantic_mode="lexical")
taxonomy_session = TaxonomySession("task", observation.raw_evidence, observation, taxonomy_service.load_active(), run_id="smoke", case_id="smoke")
taxonomy_registry = {item.name: item for item in taxonomy_tools.build_tools(taxonomy_session, taxonomy_service, target_mode="mp")}
reports["taxonomy"] = taxonomy_registry["validate_mp_formula"].invoke({"formula": formula, "evidence": evidence})

for agent, report in reports.items():
    assert report["ok"] and report["graph_ok"] and report["replay_ok"], (agent, report)
    assert report["cases"][0]["ok"], (agent, report["cases"][0])
for agent in ("normalization", "taxonomy"):
    assert {"compile", "replay"} <= set(reports[agent]["cache_hits"]), (agent, reports[agent]["cache_hits"])

references = {
    "parser": parser_tools.search_mp_siem_reference.func("csv", limit=2),
    "normalization": normalization_registry["search_mp_siem_reference"].invoke({"query": "csv", "limit": 2}),
    "taxonomy": taxonomy_registry["search_mp_siem_reference"].invoke({"query": "csv", "limit": 2}),
}
for agent, found in references.items():
    assert found["ok"] and any(item["title"] == "csv" for item in found["items"]), (agent, found)

pages = {
    "parser": parser_tools.get_mp_siem_reference_page.func("347197963", limit_chars=1000),
    "normalization": normalization_registry["get_mp_siem_reference_page"].invoke({"page": "347197963", "limit_chars": 1000}),
    "taxonomy": taxonomy_registry["get_mp_siem_reference_page"].invoke({"page": "347197963", "limit_chars": 1000}),
}
for agent, found in pages.items():
    assert found["ok"] and found["title"] == "csv" and found["returned_chars"] == 1000, (agent, found)

print({agent: {"graph_ok": report["graph_ok"], "replay_ok": report["replay_ok"], "case_ok": report["cases"][0]["ok"]} for agent, report in reports.items()})
print("Reference search passed for all three agents")
