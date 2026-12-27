"""Shared exact Cisco evidence for remote sidecar and agent-facing smokes."""

from pathlib import Path

from mp_siem_sdk import MpEvidenceCase

ROOT = Path(__file__).resolve().parents[1]
FORMULA_PATH = ROOT / "scripts" / "cisco_agent_formula.xp"
RAW = (
    "<132>Feb 12 2023 13:00:30 10.11.200.67 : %ASA-4-106100: access-list CSM_FW_ACL_ denied tcp "
    "Outside/182.67.171.242(14015) -> PUB_DMZ/215.75.79.189(22) hit-cnt 1 first hit "
    "[0x6921d058, 0x00000000]"
)
EXPECTED_EVENT = {
    "time": "2023-02-12T10:00:30.000Z",
    "id": "PT_Cisco_ASA_syslog_ACCESS_LIST_DENIED_FIRST_HIT",
    "msgid": "106100",
    "event_src.vendor": "cisco",
    "event_src.title": "asa",
    "event_src.category": "Firewall",
    "event_src.ip": "10.11.200.67",
    "action": "deny",
    "object": "connection",
    "status": "success",
    "importance": "medium",
    "category.generic": "Access",
    "category.high": "Authorization",
    "category.low": "Network",
    "subject": "rule",
    "subject.name": "CSM_FW_ACL_",
    "protocol": "tcp",
    "src.ip": "182.67.171.242",
    "src.port": 14015,
    "dst.ip": "215.75.79.189",
    "dst.port": 22,
    "interface": "Outside",
    "count.packets": 1,
    "datafield1": "0x6921d058",
    "datafield2": "0x00000000",
    "datafield3": "first_hit",
    "datafield4": "PUB_DMZ",
}


def evidence_cases() -> list[MpEvidenceCase]:
    """Return independent model copies for each agent invocation."""
    return [
        MpEvidenceCase(case_id="cisco_106100_first_hit", raw=RAW, expected_event=EXPECTED_EVENT),
        MpEvidenceCase(
            case_id="wrong_message_id",
            raw=RAW.replace("%ASA-4-106100:", "%ASA-4-106101:"),
            expect="rejected",
        ),
        MpEvidenceCase(case_id="truncated", raw=RAW.split(" hit-cnt", 1)[0], expect="rejected"),
    ]
