"""Replicate the API research finalization: publish the MP draft with the parser snapshot attached."""
from normalization_agent.domain.mp.parser import MpParserSnapshot
from normalization_agent.services.runtime import runtime_class_for_mode

PARSER_ID = "vendor.aaa.msg_from_master"
FAMILY = "vendor.aaa"
SHA = "1df30a0b1e84c4e9edb3b4a42e75ffcdd9a169cbc2ee1bbad58153ecc5b685cb"
RAW = "<190> Dec 28 12:59:01 SC-4-9 AAA: Msg from Master : Did password authentication for user ro-algorius (10.10.200.2)"
OBSERVATION = {"time": "1970-12-28T12:59:01.000Z", "msgid": "vendor.aaa.msg_from_master"}
DRAFT_ID = "7cec291fc2273b8076dcd9ff73bb692164559a44088ce66b367d5999c13ac5da"

snapshot = MpParserSnapshot.from_observation(
    parser_id=PARSER_ID,
    family=FAMILY,
    formula_sha256=SHA,
    raw=RAW,
    observation=OBSERVATION,
)
svc = runtime_class_for_mode("mp")(snapshot)
result = svc.publish_draft(DRAFT_ID)
import json

print(json.dumps(result, ensure_ascii=False)[:2000])
