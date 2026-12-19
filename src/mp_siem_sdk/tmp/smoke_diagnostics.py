"""Verify actionable rcc diagnostics and reference fallback through agent-facing tools."""

import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "parser_agent" / "src"))
SDK = Path(r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\ptsiemsdk_28.0\packages")
CLI = SDK / "evt-sdk" / "release-siem-28-0" / "1.1.3007" / "cli"
os.environ.update({
    "MP_SIEM_SDK_NORMALIZER_CLI": str(CLI / "normalizer-cli.exe"),
    "MP_SIEM_SDK_RCC": str(CLI / "rcc.exe"),
    "MP_SIEM_SDK_TAXONOMY": str(SDK / "taxonomy" / "release-28.0" / "28.0.904" / "taxonomy.json"),
    "MP_SIEM_SDK_KB": str(SDK / "taxonomy" / "release-28.0" / "28.0.904"),
    "MP_SIEM_SDK_DOTNET_ROOT": r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\dotnet10",
    "MP_SIEM_DOCS_DIR": str(ROOT.parent.parent / "docs" / "mp_siem_28.0"),
})

from parser_agent.agent import tools
from mp_siem_sdk import MpEvidenceCase

formula = "TEXT = 'Example: {WORD}'\n\nsubject = \"network\"\ntime = \"2017-10-18T12:00:00Z\"\n"
report = tools.validate_mp_formula.func(
    formula,
    [MpEvidenceCase(case_id="positive", raw="Example: hello")],
)
assert not report["ok"]
assert report["errors"] == ["mp_sdk_rcc_failed:1"], report["errors"]
assert any("subject" in line and "network" in line and "not allowed" in line for line in report["diagnostics"]), report

found = tools.search_mp_siem_reference.func("DATETIME timestamp naive timezone", limit=5)
assert found["ok"] and found["items"], found
assert found["match_mode"] in {"and", "or_fallback"}, found
print({
    "errors": report["errors"],
    "diagnostics": report["diagnostics"],
    "reference_match_mode": found["match_mode"],
    "reference_titles": [item["title"] for item in found["items"]],
})
