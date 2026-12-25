"""Empty-DB normalization batch acceptance and disjoint fresh-process replay.

The parser fixture is published with only the first Evidence row per parser. All remaining
corpus rows are replay-only and are never exposed to normalization research. The generic
BATCH_NORMALIZATION_TASK is unchanged; only the outer batch controller saves and publishes.
Replay uses no LLM and compares exact JSON values, lineage and errors across processes.
This is deterministic replay acceptance, not unknown-generalization proof.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

from normalization_agent.domain.models.registry import NormalizationContext

HERE = Path(__file__).resolve().parents[1]
PARSER_ROOT = HERE.parent / "parser_agent"
sys.path.insert(0, str(HERE / "src"))
sys.path.insert(0, str(PARSER_ROOT / "src"))

RUN_ID = uuid4().hex
DEFAULT_RUN_NAME = f"normalization-empty-db-cisco-{RUN_ID}"
TEST_URL = f"postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/normalization_acceptance_{RUN_ID}"
os.environ["PARSER_DATABASE_URL"] = TEST_URL
os.environ["NORMALIZATION_DATABASE_URL"] = TEST_URL
os.environ.pop("PARSER_SEMANTIC_MODE", None)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(PARSER_ROOT / ".env")

from normalization_agent.agent.batch import run_normalization_batch  # noqa: E402
from normalization_agent.engine.normalize import normalize  # noqa: E402
from normalization_agent.services.batch import normalization_queue  # noqa: E402
from normalization_agent.services.workbench import inspect_parser, publish_work  # noqa: E402
from normalization_agent.storage import db as norm_db  # noqa: E402
from normalization_agent.storage.feedback import list_feedback  # noqa: E402
from normalization_agent.storage.models import Base as NormBase  # noqa: E402
from normalization_agent.storage.releases import load_active  # noqa: E402
from parser_agent.engine import execute_observation  # noqa: E402
from parser_agent.services.runtime import runtime as parser_runtime  # noqa: E402


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def _lines_sha256(lines: list[str]) -> str:
    return hashlib.sha256("".join(f"{line}\n" for line in lines).encode("utf-8")).hexdigest()


def _append_jsonl(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), **value}, ensure_ascii=False) + "\n")


def _load_cisco_fixture():
    path = PARSER_ROOT / "tests" / "examples" / "cisco_registry.py"
    spec = importlib.util.spec_from_file_location("normalization_acceptance_cisco_registry", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load deterministic parser fixture: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _assert_migration_heads(target) -> None:
    migrations = (
        (PARSER_ROOT / "src" / "parser_agent" / "migrations", "alembic_version"),
        (HERE / "src" / "normalization_agent" / "migrations", "normalization_alembic_version"),
    )
    with target.connect() as connection:
        for location, table in migrations:
            config = Config()
            config.set_main_option("script_location", str(location))
            expected = ScriptDirectory.from_config(config).get_current_head()
            actual = connection.exec_driver_sql(f"SELECT version_num FROM {table}").scalar_one()
            assert actual == expected, (table, actual, expected)


def _reset_empty_database() -> None:
    for variable in ("PARSER_DATABASE_URL", "NORMALIZATION_DATABASE_URL"):
        if os.environ.get(variable) != TEST_URL:
            raise RuntimeError("acceptance refuses to reset a non-test database")
    database_name = TEST_URL.rsplit("/", 1)[-1]
    admin_url = TEST_URL.rsplit("/", 1)[0] + "/postgres"
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{database_name}"')
    finally:
        admin.dispose()
    target = parser_runtime.engine()
    assert target.url.render_as_string(hide_password=False) == TEST_URL
    parser_runtime.Base.metadata.drop_all(target)
    NormBase.metadata.drop_all(target)
    with target.begin() as connection:
        connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
        connection.exec_driver_sql("DROP TABLE IF EXISTS normalization_alembic_version")
    norm_db.SCHEMA_READY.clear()
    # Exercise the real empty-DB Alembic chain rather than masking it with create_all.
    parser_runtime.ensure_schema()
    norm_db.ensure_schema()
    _assert_migration_heads(target)
    assert parser_runtime.load_active().version == 0
    assert load_active().version == 0


def _research_and_replay_partition(snapshot, source_lines: list[str]):
    research_set = set()
    for parser in snapshot.parsers:
        assert len(parser.evidence) >= 2, f"disjoint replay requires two Evidence rows: {parser.parser_id}"
        research_set.add(parser.evidence[0].raw)
    # Components also expose positive/negative examples. Long examples can be a
    # complete RAW or its body without the syslog envelope: keep all such rows on
    # the research side, rather than leaking them through inspect_parser components.
    examples = []
    for collection in (snapshot.literals, snapshot.atoms, snapshot.composites):
        for component in collection:
            positive = getattr(component, "positive_examples", getattr(component, "values", []))
            examples.extend([*positive, *component.negative_examples])
    for parser in snapshot.parsers:
        examples.extend(parser.negative_evidence)
    for example in examples:
        if len(example) < 20:
            continue
        research_set.update(raw for raw in source_lines if raw == example or raw.endswith(example))
    research_lines = [raw for raw in source_lines if raw in research_set]
    replay_lines = [raw for raw in source_lines if raw not in research_set]
    assert replay_lines, "replay corpus must not be empty"
    parsers = []
    for parser in snapshot.parsers:
        evidence = [case for case in parser.evidence if case.raw in research_set]
        assert evidence, parser.parser_id
        assert any(case.raw in replay_lines for case in parser.evidence), parser.parser_id
        parsers.append(parser.model_copy(update={"evidence": evidence}))
    filtered = snapshot.model_copy(update={"parsers": parsers, "version": 0})
    exposed = {case.raw for parser in filtered.parsers for case in parser.evidence}
    assert not (set(replay_lines) & exposed), "replay RAW leaked into parser evidence"
    return filtered, research_lines, replay_lines


def _nested_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _nested_strings(key)
            yield from _nested_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _nested_strings(item)


def _assert_replay_not_exposed(parser_snapshot, normalization_snapshot, replay_lines: list[str]) -> None:
    replay = set(replay_lines)
    for parser_id in sorted(parser.parser_id for parser in parser_snapshot.parsers):
        payload = inspect_parser(parser_snapshot, normalization_snapshot, parser_id)
        leaked = replay & set(_nested_strings(payload))
        assert not leaked, f"replay RAW exposed through inspect_parser:{parser_id}: {sorted(leaked)[:1]}"


def _assert_batch_trace(path: Path, research_id: int) -> dict:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["event"] == "trace_start", path
    assert rows[0].get("research_id") == research_id, path
    assert rows[0].get("system_prompt_hash"), path
    assert {row["trace_id"] for row in rows} == {rows[0]["trace_id"]}, path
    assert any(row["event"] == "trace_end" and row.get("ok") for row in rows), path
    assert rows[-1]["event"] == "trace_summary", path
    ai_tool_calls = sum(
        len(row.get("tool_calls") or [])
        for row in rows
        if row["event"] == "message" and row.get("message_type") == "ai"
    )
    assert sum(row["event"] == "tool_call" for row in rows) == ai_tool_calls, path
    return {"events": len(rows), "compaction_folds": sum(
        row.get("folded", 0) for row in rows if row["event"] == "compaction"
    )}


def _initial(source_corpus: Path, run_name: str) -> dict:
    _reset_empty_database()
    fixture = _load_cisco_fixture()
    source_lines = [line for line in source_corpus.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert source_lines, "source corpus must not be empty"
    filtered, research_lines, replay_lines = _research_and_replay_partition(
        fixture.build_cisco_snapshot(), source_lines,
    )
    saved_parser = parser_runtime.save_draft(filtered)
    parser_publication = parser_runtime.publish_draft(saved_parser["draft_id"])
    assert parser_publication["ok"], parser_publication
    parser_snapshot = parser_runtime.load_active()
    assert parser_snapshot.version == 1
    assert len(parser_snapshot.parsers) == 11
    assert all(len(parser.evidence) == 1 for parser in parser_snapshot.parsers)
    active = load_active()
    assert active.version == 0
    queue = normalization_queue(parser_snapshot, active)
    assert len(queue) == len(parser_snapshot.parsers)
    _assert_replay_not_exposed(parser_snapshot, active, replay_lines)

    replay_corpus = HERE / "tmp" / f"{run_name}.replay-corpus.log"
    research_corpus = HERE / "tmp" / f"{run_name}.research-corpus.log"
    _write_lines(replay_corpus, replay_lines)
    _write_lines(research_corpus, research_lines)
    trace_dir = HERE / "tmp" / f"{run_name}.traces"
    started = time.monotonic()
    batch = run_normalization_batch(
        parser_snapshot,
        active,
        save_draft=True,
        trajectory_dir=trace_dir,
        checkpoint_interval=5,
    )
    assert batch["queued"] == len(parser_snapshot.parsers)
    assert batch["succeeded"] == len(parser_snapshot.parsers), json.dumps(batch, ensure_ascii=False)
    assert batch["failed"] == 0 and batch["ok"], json.dumps(batch, ensure_ascii=False)
    assert batch["draft"] and batch["draft"].get("ok"), batch["draft"]
    for record in batch["results"]:
        assert record["trace"], record
        record["trace_summary"] = _assert_batch_trace(Path(record["trace"]), record["research_id"])

    # The model never receives save/publish tools. The batch controller saved the
    # aggregate candidate; this external controller performs the publication gate.
    published = publish_work(parser_snapshot, batch["draft"]["draft_id"])
    assert published.get("ok"), json.dumps(published, ensure_ascii=False)
    normalization_snapshot = load_active()
    assert normalization_snapshot.version == 1
    assert len(normalization_snapshot.normalization_profiles) == len(parser_snapshot.parsers)
    assert not normalization_queue(parser_snapshot, normalization_snapshot)
    open_feedback = {
        "normalization": list_feedback(),
        "parser": parser_runtime.list_feedback(),
    }
    assert not open_feedback["normalization"], open_feedback
    assert not open_feedback["parser"], open_feedback
    expected_parser_ids = sorted(parser.parser_id for parser in parser_snapshot.parsers)
    unused_reasons = {
        record["parser_id"]: record["unused_capture_reasons"]
        for record in batch["results"]
    }
    _write_json(HERE / "tmp" / f"{run_name}.unused-reasons.json", unused_reasons)
    manifest = {
        "acceptance_level": "empty-DB batch and disjoint deterministic replay; not unknown_generalization",
        "source_corpus": str(source_corpus),
        "source_sha256": _lines_sha256(source_lines),
        "research_corpus": str(research_corpus),
        "research_sha256": _lines_sha256(research_lines),
        "research_lines": len(research_lines),
        "replay_corpus": str(replay_corpus),
        "replay_sha256": _lines_sha256(replay_lines),
        "replay_lines": len(replay_lines),
        "replay_not_in_parser_evidence": True,
        "replay_not_in_inspect_parser_payload": True,
        "expected_parser_ids": expected_parser_ids,
        "parser_release": parser_snapshot.version,
        "parser_content_hash": parser_snapshot.content_hash(),
        "normalization_release": normalization_snapshot.version,
        "normalization_content_hash": normalization_snapshot.content_hash(),
    }
    _write_json(HERE / "tmp" / f"{run_name}.manifest.json", manifest)
    baseline_path = HERE / "tmp" / f"{run_name}.initial.replay.jsonl"
    baseline = _replay(replay_corpus, baseline_path, unused_reasons, manifest)
    summary = {
        "ok": baseline["ok"],
        "acceptance_level": manifest["acceptance_level"],
        "queued": batch["queued"],
        "succeeded": batch["succeeded"],
        "failed": batch["failed"],
        "model_calls": batch["model_calls"],
        "total_tokens": batch["total_tokens"],
        "duration_seconds": round(time.monotonic() - started, 3),
        "draft": batch["draft"],
        "publication": published,
        "open_feedback": open_feedback,
        "results": batch["results"],
        "initial_replay": baseline,
        "manifest": str(HERE / "tmp" / f"{run_name}.manifest.json"),
    }
    _write_json(HERE / "tmp" / f"{run_name}.initial.summary.json", summary)
    assert summary["ok"], json.dumps(summary, ensure_ascii=False)
    return summary


def _strict_value_equal(left: object, right: object) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        if not isinstance(right, dict):
            return False
        return left.keys() == right.keys() and all(_strict_value_equal(left[key], right[key]) for key in left)
    if isinstance(left, (list, tuple)):
        if not isinstance(right, (list, tuple)):
            return False
        return len(left) == len(right) and all(_strict_value_equal(a, b) for a, b in zip(left, right))
    return left == right


def _replay(corpus: Path, output_path: Path, unused_reasons: dict[str, dict[str, str]], manifest: dict) -> dict:
    parser_snapshot = parser_runtime.load_active()
    normalization_snapshot = load_active()
    queue = normalization_queue(parser_snapshot, normalization_snapshot)
    lines = [line for line in corpus.read_text(encoding="utf-8").splitlines() if line.strip()]
    output_path.unlink(missing_ok=True)
    failures = []
    covered_parser_ids = set()
    started = time.monotonic()
    for index, raw in enumerate(lines, 1):
        selected = execute_observation(parser_snapshot, raw)
        if selected["dispatch_status"] != "covered":
            failure = {"line": index, "raw": raw, "error": selected["dispatch_status"], "problems": ["dispatch"]}
            failures.append(failure)
            _append_jsonl(output_path, failure)
            continue
        parser_id = selected["parser_id"]
        parsed = selected["result"]
        result = normalize(
            parser_snapshot,
            normalization_snapshot,
            parser_id,
            raw,
            context=NormalizationContext(
                reference_time=manifest.get("reference_time", "2023-02-23T12:47:35+03:00"),
                timezone="Europe/Moscow",
            ).model_dump(mode="json"),
            captures=parsed["captures"],
            trace=parsed.get("trace", []),
        )
        payload = result.model_dump(mode="json")
        lineage = payload["lineage"]
        lineage_fields = [item["field"] for item in lineage]
        reasons = unused_reasons.get(parser_id, {})
        problems = []
        if not payload["ok"] or payload["errors"]:
            problems.append(payload["errors"])
        if not payload["normalized"]:
            problems.append("empty_normalized")
        if len(lineage) != len(payload["normalized"]) or set(lineage_fields) != set(payload["normalized"]):
            problems.append("lineage_cardinality_mismatch")
        for entry in lineage:
            field = entry["field"]
            if field not in payload["normalized"]:
                problems.append({"lineage_orphan": field})
                continue
            if not _strict_value_equal(entry["value"], payload["normalized"][field]):
                problems.append({"lineage_value_mismatch": field})
            if entry["parser_id"] != parser_id:
                problems.append({"lineage_parser_mismatch": field})
            if entry["evidence"] != [raw]:
                problems.append({"lineage_evidence_mismatch": field})
        unexplained = sorted(set(payload["unused_captures"]) - {key for key, value in reasons.items() if value.strip()})
        if unexplained:
            problems.append({"unexplained_unused": unexplained})
        event = {
            "line": index,
            "status": "covered" if not problems else "failed",
            "raw": raw,
            "parser_id": parser_id,
            "normalized": payload["normalized"],
            "lineage": lineage,
            "unused_captures": payload["unused_captures"],
            "errors": payload["errors"],
            "problems": problems,
        }
        if problems:
            failures.append(event)
        else:
            covered_parser_ids.add(parser_id)
        _append_jsonl(output_path, event)
        if index % 100 == 0 or index == len(lines):
            print(f"replay {index}/{len(lines)}; failures={len(failures)}", flush=True)
    expected_parser_ids = set(manifest["expected_parser_ids"])
    missing_parsers = sorted(expected_parser_ids - covered_parser_ids)
    line_count_match = len(lines) == manifest["replay_lines"]
    return {
        "ok": bool(lines) and not failures and not queue and not missing_parsers and line_count_match,
        "parser_release": parser_snapshot.version,
        "parser_content_hash": parser_snapshot.content_hash(),
        "normalization_release": normalization_snapshot.version,
        "normalization_content_hash": normalization_snapshot.content_hash(),
        "coverage_queue": queue,
        "lines": len(lines),
        "line_count_match": line_count_match,
        "covered": len(lines) - len(failures),
        "covered_parser_ids": sorted(covered_parser_ids),
        "missing_parsers": missing_parsers,
        "failed": failures,
        "uncovered_lines": [item["line"] for item in failures if item.get("error") == "unknown"],
        "ambiguous_lines": [item["line"] for item in failures if item.get("error") == "ambiguous"],
        "model_calls": 0,
        "total_tokens": 0,
        "artifact": str(output_path),
        "seconds": round(time.monotonic() - started, 3),
    }


def _fresh_replay(corpus: Path, run_name: str, compare: Path) -> dict:
    manifest = json.loads((HERE / "tmp" / f"{run_name}.manifest.json").read_text(encoding="utf-8"))
    lines = [line for line in corpus.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert _lines_sha256(lines) == manifest["replay_sha256"], "replay corpus changed between processes"
    output_path = HERE / "tmp" / f"{run_name}.replay.jsonl"
    unused_reasons = json.loads((HERE / "tmp" / f"{run_name}.unused-reasons.json").read_text(encoding="utf-8"))
    summary = _replay(corpus, output_path, unused_reasons, manifest)
    for key in ("parser_release", "parser_content_hash", "normalization_release", "normalization_content_hash"):
        assert summary[key] == manifest[key], (key, summary[key], manifest[key])
    baseline_rows = [json.loads(line) for line in compare.read_text(encoding="utf-8").splitlines()]
    replay_rows = [json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines()]
    keys = ("line", "status", "raw", "parser_id", "normalized", "lineage", "unused_captures", "errors", "problems")
    baseline = [{key: row.get(key) for key in keys} for row in baseline_rows]
    replay = [{key: row.get(key) for key in keys} for row in replay_rows]
    summary["deterministic_equal"] = _strict_value_equal(baseline, replay)
    summary["comparison"] = "exact JSON-value equality including raw and full lineage"
    summary["ok"] = summary["ok"] and summary["deterministic_equal"]
    summary["acceptance_level"] = "fresh-process offline disjoint replay; not unknown_generalization"
    _write_json(HERE / "tmp" / f"{run_name}.replay.summary.json", summary)
    assert summary["ok"], json.dumps(summary, ensure_ascii=False)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=PARSER_ROOT / "tests" / "data" / "artifact_cisco_firewall.log")
    parser.add_argument("--run-name", default=DEFAULT_RUN_NAME)
    parser.add_argument("--reset", action="store_true", help="Reset parser_test and run live initial normalization")
    parser.add_argument("--replay-only", action="store_true", help="Replay the active release in this fresh process")
    parser.add_argument("--compare", type=Path, help="Initial replay JSONL for deterministic comparison")
    args = parser.parse_args()
    if args.reset == args.replay_only:
        parser.error("choose exactly one of --reset and --replay-only")
    corpus = args.corpus.resolve()
    assert corpus.is_file(), corpus
    if args.reset:
        summary = _initial(corpus, args.run_name)
        replay_corpus = HERE / "tmp" / f"{args.run_name}.replay-corpus.log"
        environment = dict(os.environ)
        environment["PARSER_AI_API_KEY"] = "offline-test"
        completed = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--corpus",
                str(replay_corpus),
                "--run-name",
                args.run_name,
                "--replay-only",
                "--compare",
                str(HERE / "tmp" / f"{args.run_name}.initial.replay.jsonl"),
            ],
            cwd=HERE,
            env=environment,
            check=False,
        )
        assert completed.returncode == 0, "fresh-process replay failed"
        print("ACCEPTANCE OK", json.dumps({"initial": summary["ok"], "replay": True}), flush=True)
    else:
        if args.compare is None:
            parser.error("--replay-only requires --compare")
        summary = _fresh_replay(corpus, args.run_name, args.compare)
        print("REPLAY OK", json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
