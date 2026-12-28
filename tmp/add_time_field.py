"""Deterministic controller action: normalization owns canonical time.

Adds the canonical `time` normalized field (type=timestamp) mapped from the
Parser-owned `time` capture, extends evidence expected, saves a draft and
publishes it through the same controller path the API research would use.
"""
import json

from normalization_agent.domain.models.registry import FieldDefinition, Rule
from normalization_agent.domain.mp.parser import MpParserSnapshot
from normalization_agent.services.runtime import runtime_class_for_mode

PARSER_ID = "vendor.aaa.msg_from_master"
FAMILY = "vendor.aaa"
SHA = "1df30a0b1e84c4e9edb3b4a42e75ffcdd9a169cbc2ee1bbad58153ecc5b685cb"
RAW = "<190> Dec 28 12:59:01 SC-4-9 AAA: Msg from Master : Did password authentication for user ro-algorius (10.10.200.2)"
OBS = {"time": "1970-12-28T12:59:01.000Z", "msgid": "vendor.aaa.msg_from_master"}
TIME_VALUE = "1970-12-28T12:59:01.000Z"

parser_snap = MpParserSnapshot.from_observation(
    parser_id=PARSER_ID, family=FAMILY, formula_sha256=SHA, raw=RAW, observation=OBS,
)
svc = runtime_class_for_mode("mp")(parser_snap)
snap = svc.snapshot
profile = snap.normalization_profiles[0]

time_field = FieldDefinition(
    name="time",
    description="Каноническое время события, спроецированное парсером из BSD syslog timestamp (без конверсии TZ, год по rollover-контексту)",
    description_en="Canonical event time projected by the parser from the BSD syslog timestamp (no timezone conversion, year per rollover context)",
    type="timestamp",
    aliases=[],
    examples=[TIME_VALUE],
    allowed_values=None,
    id="",
)
time_rule = Rule(
    name="time_from_time",
    field="time",
    source="capture:$.time",
    required=True,
    conditions=[],
    priority=0,
)
ev = profile.evidence[0]
new_ev = ev.model_copy(update={"expected": {**ev.expected, "time": TIME_VALUE}})
new_profile = profile.model_copy(update={
    "rules": [*profile.rules, time_rule],
    "evidence": [new_ev],
    "allowed_fields": [*profile.allowed_fields, "time"],
})
new_snap = snap.model_copy(update={
    "normalization_fields": [*snap.normalization_fields, time_field],
    "normalization_profiles": [new_profile],
})

saved = svc.save_draft(new_snap.model_dump(mode="json"))
print("save:", json.dumps(saved, ensure_ascii=False)[:500])
if saved.get("ok"):
    pub = svc.publish_draft(saved["draft_id"])
    print("publish:", json.dumps(pub, ensure_ascii=False)[:700])
