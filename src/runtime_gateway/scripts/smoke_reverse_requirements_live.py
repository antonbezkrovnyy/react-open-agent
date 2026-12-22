"""Live Taxonomy → Normalization → Parser reverse-requirement acceptance.

Run from the repository root:
    uv run --project src/coordinated_workflow python src/runtime_gateway/scripts/smoke_reverse_requirements_live.py

Uses the existing persistent runtime stack and never resets registries or volumes.
"""

import json
import os
from pathlib import Path

import httpx


ROOT = Path(__file__).resolve().parents[3]
REPORT = Path(os.getenv(
    "REVERSE_REPORT",
    str(ROOT / "src" / "runtime_gateway" / "tmp" / "reverse_requirements_live.report.json"),
))
GATEWAY = os.getenv("RUNTIME_GATEWAY_URL", "http://127.0.0.1:8880")
PARSER = os.getenv("RUNTIME_PARSER_URL", "http://127.0.0.1:8800")
NORMALIZATION = os.getenv("RUNTIME_NORMALIZATION_URL", "http://127.0.0.1:8801")
TAXONOMY = os.getenv("RUNTIME_TAXONOMY_URL", "http://127.0.0.1:8802")
PARSER_ID = os.getenv("REVERSE_PARSER_ID", "backup.job.status_kv")
RAW = os.getenv(
    "REVERSE_RAW",
    "2026-12-18T12:00:00Z backup job nightly-sql failed repository=main "
    "bytes_written=120000 error_code=53 latency_ms=120",
)
CAPABILITY = os.getenv("REVERSE_CAPABILITY", "backup.latency_ms")
VALUE = json.loads(os.getenv("REVERSE_VALUE", "120"))
EXPECTED_CONTRACT = json.loads(os.getenv("REVERSE_EXPECTED_CONTRACT", '{"type":"integer","minimum":0}'))
CAPABILITIES = json.loads(os.getenv("REVERSE_CAPABILITIES", "[]"))
REQUIREMENT_ID = os.getenv("REVERSE_REQUIREMENT_ID")


def release(client: httpx.Client, base_url: str) -> int:
    response = client.get(f"{base_url}/v1/registry/summary")
    response.raise_for_status()
    return int(response.json()["release"])


def main() -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.unlink(missing_ok=True)
    feedback_before = {}
    for agent, base_url in (("parser", PARSER), ("normalization", NORMALIZATION), ("taxonomy", TAXONOMY)):
        response = httpx.get(f"{base_url}/v1/feedback?status=open", timeout=30)
        response.raise_for_status()
        feedback_before[agent] = {item["id"] for item in response.json()["items"]}
    with httpx.Client(timeout=60) as client:
        if REQUIREMENT_ID:
            created = client.get(f"{GATEWAY}/v1/requirements/{REQUIREMENT_ID}", timeout=120)
        else:
            payload = {
                "causation_ids": [],
                "parser_id": PARSER_ID,
                "blocking": True,
                "base_parser_release": int(os.getenv("REVERSE_BASE_PARSER_RELEASE", release(client, PARSER))),
                "base_normalization_release": int(
                    os.getenv("REVERSE_BASE_NORMALIZATION_RELEASE", release(client, NORMALIZATION)),
                ),
                "base_taxonomy_release": int(os.getenv("REVERSE_BASE_TAXONOMY_RELEASE", release(client, TAXONOMY))),
            }
            if CAPABILITIES:
                payload["capabilities"] = CAPABILITIES
            else:
                payload.update({
                    "semantic_capability": CAPABILITY,
                    "expected_contract": EXPECTED_CONTRACT,
                    "evidence": [{"raw": RAW, "value": VALUE}],
                })
            created = client.post(f"{GATEWAY}/v1/requirements", json=payload, timeout=120)
    assert created.status_code == 200, created.text
    created_body = created.json()
    assert created_body.get("ok") is True, created_body
    current = created_body["requirement"]
    requirement_id = current["requirement_id"]
    runtime_run_id = current["runtime_run_id"]
    assert runtime_run_id is not None, created_body
    attempts = 0
    executed_body = None
    with httpx.Client(timeout=httpx.Timeout(7200)) as client:
        for _ in range(3):
            attempts += 1
            response = client.post(
                f"{GATEWAY}/v1/requirements/{requirement_id}/execute",
                json={"expected_revision": current["revision"]},
                headers={"X-Runtime-Run-Id": runtime_run_id},
            )
            assert response.status_code == 200, response.text
            executed_body = response.json()
            current = executed_body["requirement"]
            if executed_body.get("ok") and current["status"] == "succeeded":
                break
            if executed_body.get("error") not in {"normalization_requirement_pending", "parser_requirement_pending"}:
                break
        assert executed_body is not None and executed_body.get("ok"), executed_body
        assert current["status"] == "succeeded", executed_body
        normalization_id = current["upstream_requirement_id"]
        normalization = client.get(f"{NORMALIZATION}/v1/requirements/{normalization_id}")
        normalization.raise_for_status()
        normalization_record = normalization.json()["requirement"]
        parser_requirement_id = normalization_record["parser_requirement_id"]
        parser_record = None
        if parser_requirement_id is not None:
            parser_requirement = client.get(f"{PARSER}/v1/requirements/{parser_requirement_id}")
            parser_requirement.raise_for_status()
            parser_record = parser_requirement.json()["requirement"]
        replay = client.post(
            f"{GATEWAY}/v1/process",
            json={"raw": RAW, "target": "event", "authoring": "never"},
            timeout=120,
        )
        run = client.get(f"{GATEWAY}/v1/runs/{runtime_run_id}")
        run.raise_for_status()
        feedback = {}
        for agent, base_url in (("parser", PARSER), ("normalization", NORMALIZATION), ("taxonomy", TAXONOMY)):
            response = client.get(f"{base_url}/v1/feedback?status=open")
            response.raise_for_status()
            feedback[agent] = response.json()["items"]
    assert replay.status_code == 200, replay.text
    replay_body = replay.json()
    assert replay_body["ok"] is True, replay_body
    readback_fields = {
        case["capability"]: case["field"]
        for case in current["readback_evidence"]["cases"]
    }
    for capability in current["capabilities"]:
        field = readback_fields[capability["semantic_capability"]]
        for example in capability["evidence"]:
            assert replay_body["normalized"][field] == example["value"], (capability, replay_body)
    assert replay_body["event"], replay_body
    assert run.json()["run"]["status"] == "succeeded", run.text
    new_feedback = {
        agent: [item for item in items if item["id"] not in feedback_before[agent]]
        for agent, items in feedback.items()
    }
    assert not any(new_feedback.values()), new_feedback
    output = {
        "ok": True,
        "runtime_run_id": runtime_run_id,
        "authoring_attempts": attempts,
        "taxonomy": current,
        "normalization": normalization_record,
        "parser": parser_record,
        "replay": {
            "normalized": replay_body["normalized"],
            "event": replay_body["event"],
            "releases": replay_body["releases"],
        },
        "gateway_run_status": run.json()["run"]["status"],
        "open_feedback": feedback,
        "new_feedback": new_feedback,
    }
    REPORT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "runtime_run_id": runtime_run_id,
        "authoring_attempts": attempts,
        "taxonomy_requirement_id": requirement_id,
        "normalization_requirement_id": normalization_id,
        "parser_requirement_id": parser_requirement_id,
        "normalization_field": current["normalization_field"],
        "releases": replay_body["releases"],
        "normalized": replay_body["normalized"],
        "event": replay_body["event"],
        "open_feedback": feedback,
        "new_feedback": new_feedback,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
