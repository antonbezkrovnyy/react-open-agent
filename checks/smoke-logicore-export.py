"""Isolated MP Taxonomy -> Logicore Export HTTP smoke with synthetic artifacts.

Run from repository root:
    uv run --project src/taxonomy_agent python checks/smoke-logicore-export.py

A separate per-run Compose project is created; its volumes are preserved for
post-run diagnostics (D7). No existing registry is reset.
"""

import hashlib
import json
import os
import subprocess
from pathlib import Path
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
# D7: unique per-run project/outputs; volumes are preserved (no down -v).
RUN_ID = uuid.uuid4().hex[:8]
PROJECT = f"log-logicore-export-smoke-{RUN_ID}"
REPORT = ROOT / "tmp" / f"logicore_export_smoke-{RUN_ID}.report.json"
YAML_OUTPUT = ROOT / "tmp" / f"logicore_export_smoke-{RUN_ID}.normalization.yml"
RESULTS_OUTPUT = ROOT / "tmp" / f"logicore_export_smoke-{RUN_ID}.results.json"
VALID_FORMULA = "TEXT = '{$a=WORD}'\nmsgid = $a\n"
BROKEN_FORMULA = "msgid = 1\n"
GRAPH = b'{"formulas_graph":"synthetic-smoke"}\n'


def compose(environment: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "compose", "-p", PROJECT, *args],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )


def published_port(environment: dict[str, str], service: str, container_port: int) -> str:
    address = compose(environment, "port", service, str(container_port)).stdout.strip()
    if not address:
        raise RuntimeError(f"No published port for {service}:{container_port}")
    return address.rsplit(":", 1)[1]


def store_formula(parser_id: str, taxonomy_release: int, formula: str) -> dict:
    from taxonomy_agent.domain.models.mp_artifact import MpXpArtifact
    from taxonomy_agent.services.mp_artifacts import store_unchanged_mp_artifact

    formula_bytes = formula.encode("utf-8")
    artifact = MpXpArtifact(
        case_id=f"smoke-{parser_id}",
        research_id=1,
        runtime_run_id=None,
        parser_id=parser_id,
        parser_release=1,
        normalization_release=1,
        taxonomy_release=0,
        taxonomy="mp_siem_28.0",
        formula=formula_bytes,
        graph=GRAPH,
        validation={
            "ok": True,
            "graph_ok": True,
            "replay_ok": True,
            "formula_sha256": hashlib.sha256(formula_bytes).hexdigest(),
            "graph_sha256": hashlib.sha256(GRAPH).hexdigest(),
        },
    )
    return store_unchanged_mp_artifact(artifact, taxonomy_release=taxonomy_release)


def seed_and_verify(environment: dict[str, str]) -> dict:
    postgres_port = published_port(environment, "postgres", 5432)
    taxonomy_port = published_port(environment, "taxonomy", 8802)
    export_port = published_port(environment, "logicore-export", 8803)
    database_url = (
        "postgresql+psycopg://log_runtime:log-runtime-local-only@"
        f"127.0.0.1:{postgres_port}/log_runtime_mp"
    )
    os.environ.update({
        "PARSER_DATABASE_URL": database_url,
        "NORMALIZATION_DATABASE_URL": database_url,
        "TAXONOMY_DATABASE_URL": database_url,
        "PARSER_TARGET_MODE": "native",
        "PARSER_SEMANTIC_MODE": "lexical",
        "TAXONOMY_SEMANTIC_MODE": "lexical",
        "PARSER_ENV_FILE": str(ROOT / "tmp" / "missing-logicore-smoke.env"),
    })

    store_formula("smoke.good", 1, BROKEN_FORMULA)
    latest_good = store_formula("smoke.good", 3, VALID_FORMULA)
    broken = store_formula("smoke.broken", 2, BROKEN_FORMULA)

    with httpx.Client(timeout=30) as client:
        ready_response = client.get(f"http://127.0.0.1:{export_port}/health/ready")
        assert ready_response.status_code == 200 and ready_response.json() == {"ok": True, "status": "ready"}
        source_response = client.get(f"http://127.0.0.1:{taxonomy_port}/v1/mp-artifacts/latest-formulas")
        source_response.raise_for_status()
        source = source_response.json()
        yaml_response = client.get(f"http://127.0.0.1:{export_port}/v1/normalization.yml")
        yaml_response.raise_for_status()
        results_response = client.get(f"http://127.0.0.1:{export_port}/v1/results.json")
        results_response.raise_for_status()

    assert source["total"] == 2, source
    assert {item["taxonomy"] for item in source["items"]} == {"mp_siem_28.0"}
    assert {item["artifact_id"] for item in source["items"]} == {
        latest_good["artifact_id"],
        broken["artifact_id"],
    }, source
    yaml_text = yaml_response.text
    results = results_response.json()
    assert {item["taxonomy"] for item in results["items"]} == {"mp_siem_28.0"}
    assert 'name: "smoke.good"' in yaml_text, yaml_text
    assert 'name: "smoke.broken"' not in yaml_text, yaml_text
    assert f"uuid: {latest_good['artifact_id']}" in yaml_text, yaml_text
    assert results["total"] == 2 and results["succeeded"] == 1 and results["failed"] == 1, results
    assert [item["parser_id"] for item in results["items"]] == ["smoke.broken", "smoke.good"], results
    assert results["items"][0]["status"] == "failure", results
    assert results["items"][1]["status"] == "success", results
    assert yaml_response.headers["x-source-set-sha256"] == results["source_set_sha256"]
    assert results_response.headers["x-source-set-sha256"] == results["source_set_sha256"]

    YAML_OUTPUT.write_text(yaml_text, encoding="utf-8")
    RESULTS_OUTPUT.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "ok": True,
        "evidence": "synthetic_non_vendor_confirmed",
        "source_total": source["total"],
        "yaml_rules": ["smoke.good"],
        "report": {
            "total": results["total"],
            "succeeded": results["succeeded"],
            "failed": results["failed"],
        },
        "source_set_sha256": results["source_set_sha256"],
        "yaml_output": str(YAML_OUTPUT.relative_to(ROOT)),
        "results_output": str(RESULTS_OUTPUT.relative_to(ROOT)),
    }


def main() -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ)
    environment.update({
        "PARSER_TARGET_MODE": "mp",
        "NORMALIZATION_MODE": "mp",
        "TAXONOMY_MODE": "mp",
        "RUNTIME_TAXONOMY_MODE": "mp",
        "TAXONOMY_REFERENCE": "mp_siem_28.0",
        "TAXONOMY_TARGET_MODE": "mp",
        "PARSER_API_PUBLISH_PORT": "0",
        "NORMALIZATION_API_PUBLISH_PORT": "0",
        "TAXONOMY_API_PUBLISH_PORT": "0",
        "LOGICORE_EXPORT_API_PUBLISH_PORT": "0",
        "RUNTIME_API_PUBLISH_PORT": "0",
        "RUNTIME_POSTGRES_PUBLISH_PORT": "0",
        "RUNTIME_SEARXNG_PUBLISH_PORT": "0",
        "CLICKHOUSE_HTTP_PUBLISH_PORT": "0",
        "SEAWEEDFS_S3_PUBLISH_PORT": "0",
        "POLARIS_API_PUBLISH_PORT": "0",
        "POLARIS_MANAGEMENT_PUBLISH_PORT": "0",
        "RUNTIME_DATABASE_URL": "",
        "RUNTIME_API_BEARER_TOKEN": "",
        "RUNTIME_UPSTREAM_BEARER_TOKEN": "",
    })
    try:
        compose(environment, "up", "-d", "--build", "--wait", "logicore-export")
        report = seed_and_verify(environment)
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except subprocess.CalledProcessError as error:
        print(error.stdout)
        print(error.stderr)
        raise
    finally:
        compose(environment, "down", "--remove-orphans")


if __name__ == "__main__":
    main()
