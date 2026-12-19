"""Run the generic SDK adapter against the real official MP SIEM SDK."""

import json
from pathlib import Path

from mp_siem_sdk import MpEvidenceCase, MpSiemSdk, MpSiemSdkConfig

ROOT = Path(__file__).resolve().parents[1]
SDK = Path(r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\ptsiemsdk_28.0\packages")
CLI = SDK / "evt-sdk" / "release-siem-28-0" / "1.1.3007" / "cli"
FORMULA = ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "formula.xp"
SCHEMA = ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "schema.json"
APPENDIX = ROOT.parent / "rule_orchestration" / "tmp" / "mp_sdk_acceptance" / "appendix.xp"
DOTNET = Path(r"C:\Users\aa.bezkrovnyy\AppData\Local\Temp\opencode\dotnet10")

config = MpSiemSdkConfig(
    normalizer_cli=CLI / "normalizer-cli.exe",
    rcc=CLI / "rcc.exe",
    taxonomy=SDK / "taxonomy" / "release-28.0" / "28.0.904" / "taxonomy.json",
    knowledge_base=SDK / "taxonomy" / "release-28.0" / "28.0.904",
    schema_file=SCHEMA,
    appendix=APPENDIX,
    dotnet_root=DOTNET,
    timeout_seconds=60,
)
formula = FORMULA.read_text(encoding="utf-8")
expected = {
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
}
cases = [
    MpEvidenceCase(
        case_id="ipv4",
        raw="192.0.2.1 RuBackup: CEF:0|RuBackup|RuBackup|1.0|603|Pool group deleted|6|user=admin src=192.0.2.10/backup/pool eventTime=2026-12-18T12:34:56+03:00",
        expected_event=expected,
    ),
    MpEvidenceCase(
        case_id="ipv6",
        raw="2001:db8::1 RuBackup: CEF:0|RuBackup|RuBackup|1.0|603|Pool group deleted|6|user=backup-operator src=2001:db8::20/pool eventTime=2026-12-18 12:34:56",
    ),
    MpEvidenceCase(
        case_id="hostname",
        raw="backup01.example.com RuBackup: CEF:0|RuBackup|RuBackup|1.0|603|Pool group deleted|6|eventTime=2026-12-18T12:00:00Z",
    ),
    MpEvidenceCase(
        case_id="invalid_ip_is_omitted",
        raw="192.0.2.1 RuBackup: CEF:0|RuBackup|RuBackup|1.0|603|Pool group deleted|6|src=not-an-ip/pool eventTime=2026-12-18T12:00:00Z",
    ),
    MpEvidenceCase(
        case_id="missing_time",
        raw="192.0.2.1 RuBackup: CEF:0|RuBackup|RuBackup|1.0|603|Pool group deleted|6|user=admin",
        expect="rejected",
    ),
    MpEvidenceCase(
        case_id="wrong_id",
        raw="192.0.2.1 RuBackup: CEF:0|RuBackup|RuBackup|1.0|604|Pool group deleted|6|eventTime=2026-12-18T12:00:00Z",
        expect="rejected",
    ),
]
report = MpSiemSdk().validate(formula, cases, config)
output = ROOT / "tmp" / "official_sdk_report.json"
output.write_text(report.model_dump_json(indent=2), encoding="utf-8")
print(json.dumps({
    "ok": report.ok,
    "graph_ok": report.graph_ok,
    "replay_ok": report.replay_ok,
    "errors": report.errors,
    "cases": [{"case_id": case.case_id, "ok": case.ok, "status": case.status, "error": case.error} for case in report.cases],
}, ensure_ascii=False, indent=2))
assert report.ok, report.errors
