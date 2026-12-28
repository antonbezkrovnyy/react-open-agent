"""Reproduce the SDK /v1/validate request from the parser container and print the raw 422 body."""
import httpx

from mp_siem_sdk import MpEvidenceCase, config_from_env
from mp_siem_sdk.domain.remote import MpValidateRequest
from mp_siem_sdk.services.remote import require_remote_config

FORMULA = (
    "TEXT = '<{$pri=NUMBER}> {$ts=DATETIME_SYSLOG} {$host=WORDDASH} AAA: {$msg=REST}'\n"
    'msgid = "aaa_password_auth"\n'
    "time = $ts"
)
RAW = "<190> Dec 28 12:59:01 SC-4-9 AAA: Msg from Master : Did password authentication for user ro-algorius (10.10.200.2)"

import os

url = os.environ["MP_SIEM_SDK_URL"]
cfg = config_from_env()
req = MpValidateRequest(
    execution=cfg.execution(),
    formula=FORMULA,
    evidence=[
        MpEvidenceCase(
            case_id="pos-1",
            raw=RAW,
            expect="normalized",
            expected_event={"msgid": "aaa_password_auth"},
        )
    ],
)
r = httpx.post(url.rstrip("/") + "/v1/validate", json=req.model_dump(mode="json"), timeout=30)
print("URL", url)
print("STATUS", r.status_code)
print("BODY", r.text[:2000])
