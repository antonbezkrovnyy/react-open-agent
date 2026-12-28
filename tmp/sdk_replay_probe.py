"""Compare SDK replay on RAW with and without trailing CRLF (submit path replays the raw as stored)."""
import json
import os

import httpx

from mp_siem_sdk import MpEvidenceCase, config_from_env
from mp_siem_sdk.domain.remote import MpCompileRequest, MpReplayRequest

FORMULA = (
    "TEXT = '<{$pri=NUMBER}> {$ts=DATETIME_SYSLOG} {$host=WORDDASH} AAA: {$msg=REST}'\n"
    'msgid = "aaa_password_auth"\n'
    "time = $ts"
)
RAW_CLEAN = "<190> Dec 28 12:59:01 SC-4-9 AAA: Msg from Master : Did password authentication for user ro-algorius (10.10.200.2)"
RAW_CRLF = RAW_CLEAN + "\r\n"

url = os.environ["MP_SIEM_SDK_URL"].rstrip("/")
cfg = config_from_env()
headers = {}
bearer = os.getenv("MP_SIEM_SDK_API_BEARER_TOKEN")
if bearer:
    headers["Authorization"] = f"Bearer {bearer}"

compiled = httpx.post(
    f"{url}/v1/compile",
    json=MpCompileRequest(execution=cfg.execution(), formula=FORMULA).model_dump(mode="json"),
    headers=headers,
    timeout=60,
)
print("compile", compiled.status_code, compiled.text[:220])
artifact = compiled.json().get("artifact")
if not artifact:
    raise SystemExit("no artifact")

for label, raw in (("clean", RAW_CLEAN), ("crlf", RAW_CRLF)):
    r = httpx.post(
        f"{url}/v1/replay",
        json=MpReplayRequest(
            execution=cfg.execution(),
            artifact=artifact,
            evidence=[MpEvidenceCase(case_id="current", raw=raw)],
        ).model_dump(mode="json"),
        headers=headers,
        timeout=60,
    )
    body = r.json()
    cases = body.get("cases") or []
    status = cases[0].get("status") if cases else None
    print(f"replay[{label}]", r.status_code, "ok=", body.get("ok"), "cases=", len(cases), "status=", status)
    if cases:
        print("   actual:", json.dumps(cases[0].get("actual_event"), ensure_ascii=False)[:220])
        print("   error:", cases[0].get("error"), "| stderr:", str(cases[0].get("stderr"))[:150])
