"""Live read-only semantic discovery followed by durable reverse-requirement closing.

The missing field is removed only from the discovery input. The persistent runtime registry is
not weakened or edited. The final process replay always uses the original RAW with authoring=never.
"""

from copy import deepcopy
import json
import os
from pathlib import Path

import httpx


ROOT = Path(__file__).resolve().parents[3]
REPORT = Path(os.getenv(
    "DISCOVERY_REPORT",
    str(ROOT / "src" / "runtime_gateway" / "tmp" / "semantic_discovery_live.report.json"),
))
GATEWAY = os.getenv("RUNTIME_GATEWAY_URL", "http://127.0.0.1:8880")
PARSER = os.getenv("RUNTIME_PARSER_URL", "http://127.0.0.1:8800")
NORMALIZATION = os.getenv("RUNTIME_NORMALIZATION_URL", "http://127.0.0.1:8801")
TAXONOMY = os.getenv("RUNTIME_TAXONOMY_URL", "http://127.0.0.1:8802")
PARSER_ID = os.getenv("DISCOVERY_PARSER_ID", "rubackup.cef.event")
MISSING_FIELD = os.getenv("DISCOVERY_MISSING_FIELD", "timestamp")
RAW = os.getenv(
    "DISCOVERY_RAW",
    "192.0.2.1 RuBackup: CEF:0|RuBackup|RuBackup|1.0|603|Pool group deleted|6|"
    "user=admin src=192.0.2.10/backup/pool eventTime=2026-12-18T12:34:56+03:00",
)


def main() -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.unlink(missing_ok=True)
    feedback_before = {}
    for agent, base_url in (("parser", PARSER), ("normalization", NORMALIZATION), ("taxonomy", TAXONOMY)):
        response = httpx.get(f"{base_url}/v1/feedback?status=open", timeout=30)
        response.raise_for_status()
        feedback_before[agent] = {item["id"] for item in response.json()["items"]}

    with httpx.Client(timeout=httpx.Timeout(7200)) as client:
        parsed = client.post(f"{PARSER}/v1/parse", json={"raw": RAW, "parser_id": PARSER_ID}, timeout=120)
        parsed_body = parsed.json()
        assert parsed.status_code == 200 and parsed_body.get("ok") is True, parsed.text
        normalized = client.post(
            f"{NORMALIZATION}/v1/normalize",
            json={
                "raw": RAW,
                "parser_id": PARSER_ID,
                "context": {},
                "parser_release": parsed_body["parser_release"],
                "captures": parsed_body.get("captures", {}),
                "trace": parsed_body.get("trace", []),
            },
            timeout=120,
        )
        normalized_body = normalized.json()
        assert normalized.status_code == 200 and normalized_body.get("ok") is True, normalized.text
        expected_value = normalized_body["normalized"][MISSING_FIELD]
        discovery_input = deepcopy(normalized_body)
        discovery_input["normalized"].pop(MISSING_FIELD)
        discovery_input = {
            key: value
            for key, value in discovery_input.items()
            if key not in {"parser_release", "normalization_release", "runtime_run_id"}
        }
        discovered = client.post(
            f"{TAXONOMY}/v1/requirements/discover",
            json={
                "normalization": discovery_input,
                "parser_release": parsed_body["parser_release"],
                "normalization_release": normalized_body["normalization_release"],
            },
            timeout=120,
        )
        discovery_body = discovered.json()
        assert discovered.status_code == 200 and discovery_body.get("ok") is True, discovered.text
        capabilities = discovery_body["capabilities"]
        selected = next(
            item for item in capabilities
            if item["semantic_capability"] == MISSING_FIELD
        )
        assert selected["evidence"] == [{"raw": RAW, "value": expected_value}], selected

        created = client.post(
            f"{GATEWAY}/v1/requirements",
            json={
                "causation_ids": [],
                "parser_id": PARSER_ID,
                "capabilities": capabilities,
                "blocking": True,
                "base_parser_release": parsed_body["parser_release"],
                "base_normalization_release": normalized_body["normalization_release"],
                "base_taxonomy_release": discovery_body["taxonomy_release"],
            },
            timeout=120,
        )
        created_body = created.json()
        assert created.status_code == 200 and created_body.get("ok") is True, created.text
        current = created_body["requirement"]
        runtime_run_id = created_body["runtime_run_id"]
        requirement_id = current["requirement_id"]
        for _ in range(3):
            executed = client.post(
                f"{GATEWAY}/v1/requirements/{requirement_id}/execute",
                json={"expected_revision": current["revision"]},
                headers={"X-Runtime-Run-Id": runtime_run_id},
            )
            executed_body = executed.json()
            current = executed_body["requirement"]
            if executed_body.get("ok") and current["status"] == "succeeded":
                break
            assert executed_body.get("error") in {
                "normalization_requirement_pending",
                "parser_requirement_pending",
            }, executed_body
        assert current["status"] == "succeeded", executed_body
        replay = client.post(
            f"{GATEWAY}/v1/process",
            json={"raw": RAW, "target": "event", "authoring": "never"},
            timeout=120,
        )
        replay_body = replay.json()
        assert replay.status_code == 200 and replay_body.get("ok") is True, replay.text
        assert replay_body["normalized"][MISSING_FIELD] == expected_value, replay_body
        assert replay_body["event"], replay_body

        feedback = {}
        for agent, base_url in (("parser", PARSER), ("normalization", NORMALIZATION), ("taxonomy", TAXONOMY)):
            response = client.get(f"{base_url}/v1/feedback?status=open")
            response.raise_for_status()
            feedback[agent] = response.json()["items"]
    new_feedback = {
        agent: [item for item in items if item["id"] not in feedback_before[agent]]
        for agent, items in feedback.items()
    }
    assert not any(new_feedback.values()), new_feedback
    output = {
        "ok": True,
        "runtime_run_id": runtime_run_id,
        "missing_field_simulated_only_in_discovery_input": MISSING_FIELD,
        "discovered_capabilities": capabilities,
        "requirement": current,
        "replay": {
            "normalized": replay_body["normalized"],
            "event": replay_body["event"],
            "releases": replay_body["releases"],
            "authoring": replay_body["authoring"],
        },
        "new_feedback": new_feedback,
    }
    REPORT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "runtime_run_id": runtime_run_id,
        "requirement_id": requirement_id,
        "discovered_capabilities": capabilities,
        "releases": replay_body["releases"],
        "new_feedback": new_feedback,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
