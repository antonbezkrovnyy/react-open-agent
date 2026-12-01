import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time

from dotenv import load_dotenv

import corpus
import dag_adapter
import feedback
import pipeline
import registry_quality
import runtime
import semantic
import storage
import tools
from schemas import Observation


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    for attempt in range(50):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(0.05)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def canonical_hash(payload: object) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def registry_fingerprint() -> str:
    return canonical_hash({
        "grok": storage.list_grok(),
        "families": storage.list_parser_revisions(),
    })


def structural_fingerprint(raw: str) -> str:
    protected = []

    def protect(pattern: str, value: object) -> None:
        nonlocal raw
        def replacement(match: re.Match) -> str:
            protected.append(value(match) if callable(value) else value)
            return chr(0xE000 + len(protected) - 1)
        raw = re.sub(pattern, replacement, raw)

    protect(r"%[A-Za-z]+-\d+-\d+", lambda match: match.group(0))
    protect(
        r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}(?:\s+\d{4})?\s+\d{2}:\d{2}:\d{2}",
        "TS",
    )
    protect(r"\b\d{2}:\d{2}:\d{2}\.\d{1,3}\b", "TIME")
    protect(r"(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}", "IPV4")
    protect(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", "EMAIL")
    protect(r"0x[0-9A-Fa-f]+", "HEX")
    protect(r'"(?:[^"\\]|\\.)*"', "Q")
    raw = re.sub(r"[A-Za-z]+(?:[-_][A-Za-z]+)*", "W", raw)
    raw = re.sub(r"\d+", "N", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    for index, value in enumerate(protected):
        raw = raw.replace(chr(0xE000 + index), str(value))
    return raw


def representative_indices(size: int, limit: int) -> list[int]:
    if size <= limit:
        return list(range(size))
    return sorted({
        round(index * (size - 1) / (limit - 1))
        for index in range(limit)
    })


def diagnostic_key(raw: str) -> tuple[dict, dict]:
    diagnosis = dag_adapter.diagnose(raw)
    attempts = diagnosis.get("attempts", [])
    informative = diagnosis.get("depth", 0) > 0 or any(
        attempt.get("captures") or attempt.get("matched")
        for attempt in attempts
    )
    failed_node = diagnosis.get("failed_node") or {}
    input_value = diagnosis.get("input_value") or raw
    codecs = [
        candidate["format"]
        for candidate in pipeline.probe_format(input_value)["candidates"]
    ]
    key = {
        "family": diagnosis.get("bundle_id", "").split("@")[0] if informative else "unmatched",
        "failed_node": failed_node.get("node_id", diagnosis.get("status", "unknown")),
        "input_path": diagnosis.get("input_path", "$raw"),
        "codecs": codecs,
        "signature": structural_fingerprint(input_value),
    }
    return key, diagnosis


def plan_groups(lines: list[dict], samples_per_group: int = 5) -> list[dict]:
    grouped = {}
    for source in lines:
        matches = corpus.matching_parsers(source["raw"], dispatch="dag")
        if matches and not corpus.ambiguous_family_matches(matches):
            continue
        key, diagnosis = diagnostic_key(source["raw"])
        group_id = canonical_hash(key)[:16]
        group = grouped.setdefault(group_id, {
            "group_id": group_id,
            "key": key,
            "lines": [],
            "diagnosis": diagnosis,
        })
        group["lines"].append(source)
    groups = list(grouped.values())
    for group in groups:
        selected = representative_indices(len(group["lines"]), min(samples_per_group, len(group["lines"])))
        group["representative_lines"] = [group["lines"][index]["line"] for index in selected]
    groups.sort(key=lambda group: (-len(group["lines"]), group["group_id"]))
    return groups


def regroup_pending(groups: list[dict], lines: list[dict], samples_per_group: int) -> list[dict]:
    stable = [
        group for group in groups
        if not (group["status"] == "pending" and group.get("attempt", 0) == 0)
    ]
    pending_lines = [
        source for group in groups
        if group["status"] == "pending" and group.get("attempt", 0) == 0
        for source in group["lines"]
    ]
    if not pending_lines:
        return stable
    return [*stable, *plan_groups(pending_lines, samples_per_group)]


def remap_references(value: str, names: dict[str, str]) -> str:
    return re.sub(
        r"%\{([A-Za-z0-9_]+)",
        lambda match: "%{" + names.get(match.group(1), match.group(1)),
        value,
    )


def merge_grok_patterns(worker_patterns: list[dict]) -> tuple[dict[str, str], dict]:
    by_name = {pattern["name"]: pattern for pattern in worker_patterns}
    names = {}
    report = {"saved": [], "reused": [], "renamed": {}}

    def visit(name: str) -> str:
        if name in names:
            return names[name]
        pattern = by_name.get(name)
        if pattern is None:
            existing = storage.get_grok(name)
            if existing["ok"]:
                names[name] = name
                return name
            raise ValueError(f"unknown_worker_grok_dependency:{name}")
        definition = pattern["definition"]
        for dependency in storage.grok_dependencies(definition):
            visit(dependency)
        definition = remap_references(definition, names)
        existing = storage.get_grok(name)
        target_name = name
        if existing["ok"] and existing["pattern"]["definition"] != definition:
            target_name = f"{name}__{canonical_hash(definition)[:8]}"
            report["renamed"][name] = target_name
            existing = storage.get_grok(target_name)
        if existing["ok"]:
            if existing["pattern"]["definition"] != definition:
                raise ValueError(f"grok_merge_conflict:{target_name}")
            names[name] = target_name
            report["reused"].append(target_name)
            return target_name
        for candidate in storage.list_grok():
            if candidate["definition"] == definition and candidate["dependencies"] == storage.grok_dependencies(definition):
                names[name] = candidate["name"]
                report["reused"].append(candidate["name"])
                return candidate["name"]
        saved = tools.save_grok_pattern.invoke({
            "name": target_name,
            "definition": definition,
            "description": pattern["description"],
            "positive_examples": pattern["positive_examples"],
            "negative_examples": pattern["negative_examples"],
        })
        if not saved["ok"]:
            raise ValueError(f"grok_merge_failed:{target_name}:{saved}")
        names[name] = target_name
        report["saved"].append(target_name)
        return target_name

    for name in by_name:
        visit(name)
    return names, report


def merged_family(family: dict, names: dict[str, str]) -> dict:
    patterns = []
    for pattern in family["patterns"]:
        name = names.get(pattern["name"], pattern["name"])
        stored = storage.get_grok(name)["pattern"]
        patterns.append({
            "name": stored["name"],
            "definition": stored["definition"],
            "description": stored["description"],
            "positive_examples": stored["positive_examples"],
            "negative_examples": stored["negative_examples"],
        })
    layers = [
        {**layer, "pattern": remap_references(layer["pattern"], names)}
        for layer in family["layers"]
    ]
    stages = []
    for stage in family["stages"]:
        params = dict(stage["params"])
        if "pattern" in params:
            params["pattern"] = remap_references(params["pattern"], names)
        if "patterns" in params:
            params["patterns"] = {
                names.get(name, name): remap_references(definition, names)
                for name, definition in params["patterns"].items()
            }
        stages.append({**stage, "params": params})
    return {**family, "patterns": patterns, "layers": layers, "stages": stages}


def same_parser(left: dict, right: dict) -> bool:
    keys = ("patterns", "layers", "stages", "record_schema", "constraints")
    return all(left[key] == right[key] for key in keys)


def equivalent_saved_execution(candidate: dict, existing: dict) -> bool:
    if (
        candidate["record_schema"] != existing["record_schema"]
        or candidate["constraints"] != existing["constraints"]
    ):
        return False
    observations = [Observation(raw=raw) for raw in candidate["evidence"]]
    candidate_result = registry_quality.evaluate_family(candidate, observations)
    existing_result = registry_quality.evaluate_family(existing, observations)
    if not candidate_result["ok"] or not existing_result["ok"]:
        return False
    return all(
        (left["captures"], left["residual"]) == (right["captures"], right["residual"])
        for left, right in zip(candidate_result["results"], existing_result["results"], strict=True)
    )


def dispatch_identity(family: dict) -> str | None:
    for rule in family["constraints"]:
        field = rule.get("field")
        value = rule.get("equals")
        if field not in {"msg_id", "program"} or value is None:
            continue
        if field == "msg_id":
            matches = re.findall(r"\d+", str(value))
            if matches:
                return f"msg_id:{matches[-1]}"
        else:
            return f"program:{value}"
    dispatch = family["family_description"].get("dispatch", "")
    msg_id = re.search(r"\b(\d{6})\b", dispatch)
    if msg_id:
        return f"msg_id:{msg_id.group(1)}"
    if "IPSSI" in dispatch:
        return "program:IPSSI"
    return None


def canonical_family_id(family: dict) -> str:
    identity = dispatch_identity(family)
    if identity is None:
        return family["family_id"]
    for item in storage.list_parser_revisions():
        existing = storage.get_family(item["family_id"], item["revision"])["family"]
        if dispatch_identity(existing) == identity:
            return existing["family_id"]
    return family["family_id"]


def import_worker_feedback(worker_database: Path, group_id: str, after_id: int = 0) -> int:
    with sqlite3.connect(worker_database) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("SELECT * FROM feedback WHERE id > ? ORDER BY id", (after_id,)).fetchall()
    imported = 0
    for row in rows:
        details = json.loads(row["details_json"])
        scope = {
            "group_id": group_id,
            "worker_database": str(worker_database),
            "worker_feedback_id": row["id"],
            "worker_details": details,
        }
        saved = storage.report_feedback(
            source=row["source"],
            agent=row["agent"],
            category=row["category"],
            summary=row["summary"],
            family_id=row["family_id"],
            parser_revision=row["parser_revision"],
            normalization_revision=row["normalization_revision"],
            mapping_revision=row["mapping_revision"],
            field=row["field"],
            evidence=json.loads(row["evidence_json"]),
            details=scope,
            blocking=bool(row["blocking"]),
            needed=row["needed"],
        )
        if row["status"] in {"resolved", "accepted_uncertainty"}:
            storage.resolve_feedback(saved["id"], row["resolution"] or "Resolved in worker", status=row["status"])
        imported += 1
    return imported


def disjoint_cover(candidates: list[tuple[dict, set]]) -> list[tuple[dict, set]]:
    target = set().union(*(covered for _, covered in candidates))
    best = None
    for mask in range(1, 1 << len(candidates)):
        covered = set()
        selected = []
        for index, candidate in enumerate(candidates):
            if not (mask >> index) & 1:
                continue
            if covered & candidate[1]:
                break
            covered |= candidate[1]
            selected.append(candidate)
        else:
            if covered != target:
                continue
            grok_definitions = {
                pattern["definition"]
                for family, _ in selected
                for pattern in family["patterns"]
            }
            score = (
                len(grok_definitions),
                len(selected),
                -sum(len(family["constraints"]) for family, _ in selected),
                [family["family_id"] for family, _ in selected],
            )
            if best is None or score < best[0]:
                best = (score, selected)
    return best[1] if best else []


def preferred_revisions(families: list[dict], lines: list[str]) -> set[tuple[str, int]]:
    candidates = []
    for family in families:
        covered = set()
        for index, raw in enumerate(lines, 1):
            evaluation = registry_quality.evaluate_family(family, [Observation(raw=raw)])
            if evaluation["ok"]:
                covered.add(index)
        candidates.append((family, covered))
    groups = {}
    for family, covered in candidates:
        groups.setdefault(dispatch_identity(family), []).append((family, covered))
    preferred = set()
    for group in groups.values():
        for family, _ in disjoint_cover(group):
            preferred.add((family["family_id"], family["revision"]))
    return preferred


def merge_candidate(worker_database: Path, group_id: str, feedback_after_id: int = 0) -> dict:
    with sqlite3.connect(worker_database) as connection:
        connection.row_factory = sqlite3.Row
        pattern_rows = connection.execute("SELECT * FROM grok_patterns ORDER BY name").fetchall()
        family_rows = connection.execute(
            "SELECT * FROM parser_families ORDER BY family_id, revision"
        ).fetchall()
    patterns = [{
        "name": row["name"],
        "definition": row["definition"],
        "description": row["description"],
        "positive_examples": json.loads(row["positive_examples_json"]),
        "negative_examples": json.loads(row["negative_examples_json"]),
    } for row in pattern_rows]
    patterns_by_name = {pattern["name"]: pattern for pattern in patterns}
    families = [{
        "family_id": row["family_id"],
        "revision": row["revision"],
        "patterns": json.loads(row["patterns_json"]),
        "layers": json.loads(row["layers_json"]),
        "stages": json.loads(row["stages_json"]),
        "record_schema": json.loads(row["record_schema_json"]),
        "evidence": json.loads(row["evidence_json"]),
        "family_description": json.loads(row["family_description_json"]),
        "parser_description": json.loads(row["parser_description_json"]),
        "constraints": json.loads(row["constraints_json"]),
    } for row in family_rows]
    evidence = sorted({raw for family in families for raw in family["evidence"]})
    preferred = preferred_revisions(families, evidence)
    selected_families = [
        family for family in families
        if (family["family_id"], family["revision"]) in preferred
    ]
    grok_report = {"saved": [], "reused": [], "renamed": {}}
    revisions = []
    for family in selected_families:
        family["family_id"] = canonical_family_id(family)
        existing_revisions = [
            item for item in storage.list_parser_revisions()
            if item["family_id"] == family["family_id"]
        ]
        reused = None
        for item in existing_revisions:
            existing = storage.get_family(family["family_id"], item["revision"])["family"]
            if same_parser(family, existing) or equivalent_saved_execution(family, existing):
                reused = existing
                break
        if reused is not None:
            revisions.append({
                "family_id": family["family_id"],
                "worker_revision": family["revision"],
                "revision": reused["revision"],
                "status": "reused",
            })
            continue
        merge_patterns = [
            patterns_by_name.get(pattern["name"], pattern)
            for pattern in family["patterns"]
        ]
        names, report = merge_grok_patterns(merge_patterns)
        grok_report["saved"].extend(report["saved"])
        grok_report["reused"].extend(report["reused"])
        grok_report["renamed"].update(report["renamed"])
        family = merged_family(family, names)
        revision = max((item["revision"] for item in existing_revisions), default=0) + 1
        arguments = {
            "family_id": family["family_id"],
            "revision": revision,
            "record_schema": family["record_schema"],
            "evidence": family["evidence"],
            "family_description": family["family_description"],
            "parser_description": family["parser_description"],
            "constraints": family["constraints"],
        }
        if family["stages"]:
            saved = tools.save_pipeline_family.invoke({**arguments, "stages": family["stages"]})
        else:
            saved = tools.save_parser_family.invoke({
                **arguments,
                "patterns": family["patterns"],
                "layers": family["layers"],
            })
        if not saved["ok"]:
            raise ValueError(f"family_merge_failed:{family['family_id']}:{saved}")
        revisions.append({
            "family_id": family["family_id"],
            "worker_revision": family["revision"],
            "revision": revision,
            "status": "saved",
        })
    feedback = import_worker_feedback(worker_database, group_id, feedback_after_id)
    return {"grok": grok_report, "revisions": revisions, "feedback": feedback}


def transient_error(error: object) -> bool:
    text = str(error).lower()
    return any(marker in text for marker in (
        "internalservererror",
        "error code: 429",
        "error code: 500",
        "error code: 502",
        "error code: 503",
        "error code: 504",
        "error_05003",
        "connection error",
        "connectionerror",
        "timeout",
        "rate limit",
    ))


def merge_with_retries(worker_database: Path, group: dict) -> dict:
    for attempt in range(3):
        try:
            return merge_candidate(
                worker_database,
                group["group_id"],
                group.get("feedback_after_id", 0),
            )
        except Exception as error:
            if not transient_error(error) or attempt == 2:
                raise
            group["merge_retry"] = attempt + 1
            time.sleep(2 ** attempt)


def covered_raw(raw: str) -> bool:
    matches = corpus.matching_parsers(raw, dispatch="dag")
    return bool(matches) and not corpus.ambiguous_family_matches(matches)


def global_dispatch_issues(lines: list[str]) -> dict:
    uncovered = []
    ambiguous = []
    for index, raw in enumerate(lines, 1):
        matches = corpus.matching_parsers(raw, dispatch="dag")
        if corpus.ambiguous_family_matches(matches):
            ambiguous.append(index)
        elif not matches:
            uncovered.append(index)
    return {"uncovered": uncovered, "ambiguous": ambiguous}


def merge_verified_candidate(database: Path, worker_database: Path, group: dict, lines: list[str]) -> dict:
    backup = database.with_suffix(".merge-backup.db")
    shutil.copy2(database, backup)
    try:
        result = merge_with_retries(worker_database, group)
        issues = global_dispatch_issues(lines)
        if issues["ambiguous"]:
            raise ValueError(f"ambiguous_global_dispatch:{issues['ambiguous']}")
        backup.unlink(missing_ok=True)
        return result
    except Exception:
        shutil.copy2(backup, database)
        dag_adapter._CACHE_KEY = None
        backup.unlink(missing_ok=True)
        raise


def empty_metrics() -> dict:
    return {"model_calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


def add_metrics(left: dict, right: dict) -> dict:
    return {key: left.get(key, 0) + right.get(key, 0) for key in empty_metrics()}


def add_candidate_metrics(group: dict, candidate: dict) -> None:
    attempts = group.setdefault("_metrics_attempts", [])
    attempt = candidate.get("attempt", group.get("attempt"))
    if attempt not in attempts:
        group["metrics"] = add_metrics(group.get("metrics", {}), candidate.get("metrics", {}))
        attempts.append(attempt)


def resolve_recovered_groups(groups: list[dict]) -> None:
    for group in groups:
        if group["status"] not in {"merged", "skipped"}:
            continue
        raws = [source["raw"] for source in group["lines"]]
        if not all(covered_raw(raw) for raw in raws):
            continue
        with storage.db_connect() as connection:
            rows = connection.execute(
                "SELECT id FROM feedback WHERE status = 'open' AND source = 'runner' "
                "AND category = 'research_failed' AND details_json LIKE ?",
                (f'%"group_id": "{group["group_id"]}"%',),
            ).fetchall()
        feedback.resolve_recovered(
            [row[0] for row in rows],
            f"Group {group['group_id']} recovered and passed global parser dispatch.",
        )


def final_summary(database: Path, source: Path, groups: list[dict], started: float) -> dict:
    lines = [line for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]
    uncovered = []
    ambiguous = []
    for index, raw in enumerate(lines, 1):
        matches = corpus.matching_parsers(raw, dispatch="dag")
        if corpus.ambiguous_family_matches(matches):
            ambiguous.append(index)
        elif not matches:
            uncovered.append(index)
    if not uncovered and not ambiguous:
        resolve_recovered_groups(groups)
    registry_issues = registry_quality.grok_registry_issues()
    _, adapter_issues = dag_adapter.cached_dag_registry()
    revisions = storage.list_parser_revisions()
    metrics = empty_metrics()
    for group in groups:
        metrics = add_metrics(metrics, group.get("metrics", {}))
    with storage.db_connect() as connection:
        grok_count = connection.execute("SELECT COUNT(*) FROM grok_patterns").fetchone()[0]
        open_feedback = connection.execute("SELECT COUNT(*) FROM feedback WHERE status = 'open'").fetchone()[0]
        blocking = connection.execute(
            "SELECT COUNT(*) FROM feedback WHERE status = 'open' AND blocking = 1"
        ).fetchone()[0]
    failed_groups = [group["group_id"] for group in groups if group["status"] not in {"merged", "skipped"}]
    ok = not (
        uncovered or ambiguous or registry_issues or adapter_issues or blocking or failed_groups
    )
    summary = {
        "ok": ok,
        "file": str(source),
        "database": str(database),
        "total_lines": len(lines),
        "uncovered_lines": uncovered,
        "ambiguous_lines": ambiguous,
        "failed_groups": failed_groups,
        "families": len({item["family_id"] for item in revisions}),
        "parser_revisions": len(revisions),
        "grok_patterns": grok_count,
        "grok_registry_issues": registry_issues,
        "dag_adapter_issues": adapter_issues,
        "open_feedback": open_feedback,
        "blocking_feedback": blocking,
        **metrics,
        "duration_seconds": round(time.monotonic() - started, 3),
        "groups": groups,
        "completed_at": utcnow(),
    }
    return summary


def prepare_group(run_dir: Path, group: dict, base_hash: str, feedback_after_id: int) -> None:
    group.setdefault("attempt", 0)
    group.setdefault("status", "pending")
    group.setdefault("metrics", empty_metrics())
    group["base_registry_hash"] = base_hash
    group["feedback_after_id"] = feedback_after_id
    worker_database = run_dir / f"{group['group_id']}.db"
    group["database"] = str(worker_database)
    group["progress"] = str(run_dir / f"{group['group_id']}.progress.jsonl")
    group["job_path"] = str(run_dir / f"{group['group_id']}.job.json")
    group["status_path"] = str(run_dir / f"{group['group_id']}.status.json")
    group["candidate_path"] = str(run_dir / f"{group['group_id']}.candidate.json")
    group["log_path"] = str(run_dir / f"{group['group_id']}.log")
    if not worker_database.exists():
        shutil.copy2(run_dir / "base.db", worker_database)
    write_json(Path(group["job_path"]), group)


def refresh_worker_database(database: Path, group: dict) -> None:
    shutil.copy2(database, group["database"])
    with sqlite3.connect(group["database"]) as connection:
        group["feedback_after_id"] = connection.execute(
            "SELECT COALESCE(MAX(id), 0) FROM feedback"
        ).fetchone()[0]
    group["base_registry_hash"] = registry_fingerprint()
    group.pop("merge_error", None)
    group.pop("error", None)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Diagnosis groups, isolated workers and deterministic parser merge.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--workers", type=int, choices=[1, 2], default=1)
    parser.add_argument("--samples-per-group", type=int, default=5)
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    database = Path(os.getenv("RESEARCH_DB", "research/coordinated.db"))
    run_dir = database.with_suffix(".jobs")
    manifest_path = run_dir / "manifest.json"
    if args.reset:
        if run_dir.exists():
            shutil.rmtree(run_dir)
        if database.exists():
            database.unlink()
    if args.resume and not manifest_path.exists():
        parser.error(f"manifest not found: {manifest_path}")
    if not args.resume and manifest_path.exists():
        parser.error(f"manifest already exists: {manifest_path}; use --resume or --reset")
    run_dir.mkdir(parents=True, exist_ok=True)
    source_lines = [line for line in args.file.read_text(encoding="utf-8").splitlines() if line.strip()]
    lines = [{"line": index, "raw": raw} for index, raw in enumerate(source_lines, 1)]
    started = time.monotonic()

    if args.resume:
        manifest = read_json(manifest_path)
        groups = manifest["groups"]
        for group in groups:
            if group["status"] in {"pending", "researching", "failed"}:
                candidate_path = run_dir / f"{group['group_id']}.candidate.json"
                if group.get("merge_error") and not transient_error(group["merge_error"]):
                    group["status"] = "pending"
                    group["refresh_registry"] = True
                elif str(group.get("error", "")).startswith("ValueError: family_merge_failed"):
                    group["status"] = "pending"
                    group["refresh_registry"] = True
                elif candidate_path.exists() and read_json(candidate_path).get("status") == "candidate":
                    group["status"] = "candidate_ready"
                else:
                    group["status"] = "pending"
    else:
        groups = plan_groups(lines, args.samples_per_group)
        base_snapshot = run_dir / "base.db"
        if database.exists():
            shutil.copy2(database, base_snapshot)
        else:
            storage.list_grok()
            shutil.copy2(database, base_snapshot)
        manifest = {
            "file": str(args.file),
            "database": str(database),
            "base_registry_hash": registry_fingerprint(),
            "workers": args.workers,
            "status": "running",
            "created_at": utcnow(),
            "groups": groups,
        }
    with sqlite3.connect(run_dir / "base.db") as connection:
        base_feedback_max = connection.execute("SELECT COALESCE(MAX(id), 0) FROM feedback").fetchone()[0]
    for group in groups:
        prepare_group(run_dir, group, manifest["base_registry_hash"], base_feedback_max)
    manifest["groups"] = groups
    manifest["workers"] = args.workers
    write_json(manifest_path, manifest)

    processes = {}
    needs_replan = False
    while True:
        if needs_replan:
            groups = regroup_pending(groups, lines, args.samples_per_group)
            for group in groups:
                if "database" not in group:
                    prepare_group(run_dir, group, manifest["base_registry_hash"], base_feedback_max)
            needs_replan = False
            manifest["groups"] = groups
            write_json(manifest_path, manifest)
        for group in groups:
            if group["status"] != "candidate_ready":
                continue
            candidate = read_json(Path(group["candidate_path"]))
            add_candidate_metrics(group, candidate)
            try:
                group["merge"] = merge_verified_candidate(
                    database,
                    Path(group["database"]),
                    group,
                    source_lines,
                )
                group["status"] = "merged"
                needs_replan = True
                group.pop("merge_error", None)
                group.pop("error", None)
            except Exception as error:
                group["status"] = "failed"
                group["merge_error"] = f"{type(error).__name__}: {error}"
                group["error"] = f"{type(error).__name__}: {error}"
            if group["status"] == "failed" and group["attempt"] < args.max_attempts:
                group["status"] = "pending"
            manifest["groups"] = groups
            write_json(manifest_path, manifest)
        for group in groups:
            if len(processes) >= args.workers:
                break
            if group["status"] != "pending":
                continue
            group_lines = [source["raw"] for source in lines if source["line"] in {item["line"] for item in group["lines"]}]
            if all(covered_raw(raw) for raw in group_lines):
                group["status"] = "skipped"
                group.pop("merge_error", None)
                group.pop("error", None)
                continue
            if group.pop("refresh_registry", False) or group.get("merge_error"):
                refresh_worker_database(database, group)
            group["attempt"] += 1
            group["status"] = "researching"
            group["pid"] = None
            group["heartbeat_at"] = utcnow()
            write_json(Path(group["job_path"]), group)
            environment = dict(os.environ)
            environment["RESEARCH_DB"] = group["database"]
            stream = open(group["log_path"], "a", encoding="utf-8")
            process = subprocess.Popen(
                [sys.executable, "group_worker.py", "--job", group["job_path"]],
                env=environment,
                stdout=stream,
                stderr=subprocess.STDOUT,
            )
            group["pid"] = process.pid
            processes[group["group_id"]] = (process, stream)
            manifest["groups"] = groups
            write_json(manifest_path, manifest)
        finished = []
        for group_id, (process, stream) in processes.items():
            code = process.poll()
            if code is None:
                continue
            stream.close()
            group = next(item for item in groups if item["group_id"] == group_id)
            candidate_path = Path(group["candidate_path"])
            if candidate_path.exists():
                candidate = read_json(candidate_path)
                add_candidate_metrics(group, candidate)
            if code == 0:
                try:
                    group["merge"] = merge_verified_candidate(
                    database,
                    Path(group["database"]),
                    group,
                    source_lines,
                )
                    group["status"] = "merged"
                    needs_replan = True
                    group.pop("merge_error", None)
                    group.pop("error", None)
                except Exception as error:
                    group["status"] = "failed"
                    group["merge_error"] = f"{type(error).__name__}: {error}"
                    group["error"] = f"{type(error).__name__}: {error}"
            else:
                group["status"] = "failed"
                group["error"] = f"worker_exit:{code}"
            if group["status"] == "failed" and group["attempt"] < args.max_attempts:
                group["status"] = "pending"
            finished.append(group_id)
        for group_id in finished:
            processes.pop(group_id)
        manifest["groups"] = groups
        manifest["heartbeat_at"] = utcnow()
        write_json(manifest_path, manifest)
        if not processes and all(group["status"] != "pending" for group in groups):
            break
        time.sleep(0.2)

    summary = final_summary(database, args.file, groups, started)
    summary_path = database.with_suffix(".coordinator-summary.json")
    write_json(summary_path, summary)
    manifest["status"] = "completed" if summary["ok"] else "failed"
    manifest["summary"] = str(summary_path)
    write_json(manifest_path, manifest)
    print(f"COMPLETE {json.dumps(summary, ensure_ascii=False, default=str)}", flush=True)
    if not summary["ok"]:
        raise RuntimeError(f"Coordinated corpus failed: {summary_path}")


if __name__ == "__main__":
    main()
