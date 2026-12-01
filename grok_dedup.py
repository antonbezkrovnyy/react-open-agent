import argparse
from contextlib import contextmanager
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3

import dag_adapter
import dag_runner
import grok
import registry_quality
import storage


def load_patterns(database: Path) -> list[dict]:
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("SELECT * FROM grok_patterns ORDER BY name").fetchall()
    return [{
        "name": row["name"],
        "definition": row["definition"],
        "description": row["description"],
        "positive_examples": json.loads(row["positive_examples_json"]),
        "negative_examples": json.loads(row["negative_examples_json"]),
    } for row in rows]


def behavioral_mapping(candidates: list[dict], baseline: list[dict]) -> dict[str, str]:
    candidate_definitions = {item["name"]: item["definition"] for item in candidates}
    baseline_definitions = {item["name"]: item["definition"] for item in baseline}
    mapping = {}
    for candidate in candidates:
        examples = [*candidate["positive_examples"], *candidate["negative_examples"]]
        if not examples:
            continue
        for reference in baseline:
            if candidate["name"] == reference["name"]:
                continue
            if (
                reference["name"] in candidate_definitions
                and candidate_definitions[reference["name"]] != reference["definition"]
            ):
                continue
            if all(
                grok.run_grok(candidate["definition"], example, candidate_definitions)["ok"]
                == grok.run_grok(reference["definition"], example, baseline_definitions)["ok"]
                for example in examples
            ):
                mapping[candidate["name"]] = reference["name"]
                break
    return mapping


def remap_references(value: str, names: dict[str, str]) -> str:
    return re.sub(
        r"%\{([A-Za-z0-9_]+)",
        lambda match: "%{" + names.get(match.group(1), match.group(1)),
        value,
    )


def dedup_with_baseline(
    database: Path,
    baseline_database: Path,
    mapping: dict[str, str] | None = None,
    create_backup: bool = True,
) -> dict:
    backup = database.with_suffix(".pre-dedup.db")
    if create_backup and not backup.exists():
        shutil.copy2(database, backup)
    candidates = load_patterns(database)
    baseline = load_patterns(baseline_database)
    if mapping is None:
        mapping = behavioral_mapping(candidates, baseline)
    baseline_by_name = {item["name"]: item for item in baseline}
    current_by_name = {item["name"]: item for item in candidates}
    mapping = {
        candidate: target
        for candidate, target in mapping.items()
        if candidate in current_by_name
        and target in baseline_by_name
        and candidate != target
        and (
            target not in current_by_name
            or current_by_name[target]["definition"] == baseline_by_name[target]["definition"]
        )
    }
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        family_rows = connection.execute("SELECT * FROM parser_families").fetchall()
        for family_row in family_rows:
            patterns = json.loads(family_row["patterns_json"])
            layers = json.loads(family_row["layers_json"])
            stages = json.loads(family_row["stages_json"])
            remapped_patterns = []
            for pattern in patterns:
                reference = baseline_by_name.get(mapping[pattern["name"]]) if pattern["name"] in mapping else None
                if reference is not None:
                    pattern = dict(reference)
                pattern = {
                    **pattern,
                    "definition": remap_references(pattern["definition"], mapping),
                }
                remapped_patterns.append(pattern)
            unique_patterns = {}
            for pattern in remapped_patterns:
                unique_patterns.setdefault(pattern["name"], pattern)
            remapped_layers = [
                {**layer, "pattern": remap_references(layer["pattern"], mapping)}
                for layer in layers
            ]
            remapped_stages = []
            for stage in stages:
                params = dict(stage["params"])
                if "pattern" in params:
                    params["pattern"] = remap_references(params["pattern"], mapping)
                if "patterns" in params:
                    params["patterns"] = {
                        mapping.get(name, name): remap_references(definition, mapping)
                        for name, definition in params["patterns"].items()
                    }
                remapped_stages.append({**stage, "params": params})
            connection.execute(
                "UPDATE parser_families SET patterns_json = ?, layers_json = ?, stages_json = ? "
                "WHERE family_id = ? AND revision = ?",
                (
                    json.dumps(list(unique_patterns.values()), ensure_ascii=False),
                    json.dumps(remapped_layers, ensure_ascii=False),
                    json.dumps(remapped_stages, ensure_ascii=False),
                    family_row["family_id"],
                    family_row["revision"],
                ),
            )
        for reference in baseline:
            if reference["name"] not in mapping.values():
                continue
            connection.execute(
                "INSERT OR IGNORE INTO grok_patterns "
                "(name, definition, description, positive_examples_json, negative_examples_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (
                    reference["name"],
                    reference["definition"],
                    reference["description"],
                    json.dumps(reference["positive_examples"], ensure_ascii=False),
                    json.dumps(reference["negative_examples"], ensure_ascii=False),
                ),
            )
        for pattern in candidates:
            if pattern["name"] in mapping:
                continue
            definition = remap_references(pattern["definition"], mapping)
            if definition != pattern["definition"]:
                connection.execute(
                    "UPDATE grok_patterns SET definition = ? WHERE name = ?",
                    (definition, pattern["name"]),
                )
        for old_name in mapping:
            if old_name not in mapping.values():
                connection.execute("DELETE FROM grok_patterns WHERE name = ?", (old_name,))
        connection.execute(
            "DELETE FROM semantic_embeddings_v2 WHERE entity_type = 'grok' AND entity_id NOT IN (SELECT name FROM grok_patterns)"
        )
    return {
        "mapped": len(mapping),
        "remaining_patterns": len(load_patterns(database)),
        "mapping": mapping,
    }


@contextmanager
def active_database(database: Path):
    previous = os.environ.get("RESEARCH_DB")
    os.environ["RESEARCH_DB"] = str(database)
    dag_adapter._CACHE_KEY = None
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("RESEARCH_DB", None)
        else:
            os.environ["RESEARCH_DB"] = previous
        dag_adapter._CACHE_KEY = None


def execution_snapshot(lines: list[str]) -> dict:
    registry, adapter_issues = dag_adapter.build_dag_registry()
    registry_issues = registry_quality.grok_registry_issues()
    uncovered = []
    ambiguous = []
    executions = []
    for index, raw in enumerate(lines, 1):
        matches = dag_runner.matching_bundles(registry, raw)
        if len({match["family_id"] for match in matches}) > 1:
            ambiguous.append(index)
        elif not matches:
            uncovered.append(index)
        executions.append([
            {
                "family_id": match["family_id"],
                "revision": match["revision"],
                "bundle_id": match["bundle_id"],
                "captures": match["result"]["captures"],
                "residual": match["result"]["residual"],
                "failed_layer": match["result"].get("failed_layer"),
            }
            for match in sorted(matches, key=lambda item: item["bundle_id"])
        ])
    return {
        "ok": not (uncovered or ambiguous or registry_issues or adapter_issues),
        "uncovered": uncovered,
        "ambiguous": ambiguous,
        "grok_registry_issues": registry_issues,
        "dag_adapter_issues": adapter_issues,
        "executions": executions,
    }


def execution_differences(expected: dict, actual: dict) -> list[dict]:
    differences = []
    for index, (before, after) in enumerate(zip(expected["executions"], actual["executions"], strict=True), 1):
        if before != after:
            differences.append({"line": index, "before": before, "after": after})
    return differences[:20]


def write_progress(path: Path, state: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def corpus_hash(lines: list[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def prune_unused_patterns(database: Path) -> dict:
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        family_rows = connection.execute("SELECT * FROM parser_families").fetchall()
        used = set()
        removed_embedded = 0
        for row in family_rows:
            patterns = json.loads(row["patterns_json"])
            definitions = {item["name"]: item["definition"] for item in patterns}
            roots = set()
            for layer in json.loads(row["layers_json"]):
                roots.update(storage.grok_dependencies(layer["pattern"]))
            for stage in json.loads(row["stages_json"]):
                params = stage["params"]
                if "pattern" in params:
                    roots.update(storage.grok_dependencies(params["pattern"]))
                roots.update(params.get("patterns", {}))
            needed = set()
            pending = list(roots)
            while pending:
                name = pending.pop()
                if name in needed or name not in definitions:
                    continue
                needed.add(name)
                pending.extend(storage.grok_dependencies(definitions[name]))
            retained = [item for item in patterns if item["name"] in needed]
            removed_embedded += len(patterns) - len(retained)
            if len(retained) != len(patterns):
                connection.execute(
                    "UPDATE parser_families SET patterns_json = ? WHERE family_id = ? AND revision = ?",
                    (json.dumps(retained, ensure_ascii=False), row["family_id"], row["revision"]),
                )
            used.update(needed)
        global_patterns = load_patterns(database)
        global_definitions = {item["name"]: item["definition"] for item in global_patterns}
        pending = list(used)
        while pending:
            name = pending.pop()
            if name not in global_definitions:
                continue
            for dependency in storage.grok_dependencies(global_definitions[name]):
                if dependency not in used:
                    used.add(dependency)
                    pending.append(dependency)
        retained_names = [item["name"] for item in global_patterns if item["name"] in used]
        removed = len(global_patterns) - len(retained_names)
        if removed:
            if retained_names:
                connection.execute(
                    f"DELETE FROM grok_patterns WHERE name NOT IN ({','.join('?' for _ in retained_names)})",
                    retained_names,
                )
            else:
                connection.execute("DELETE FROM grok_patterns")
        connection.execute(
            "DELETE FROM semantic_embeddings_v2 WHERE entity_type = 'grok' AND entity_id NOT IN (SELECT name FROM grok_patterns)"
        )
    return {
        "removed": removed,
        "removed_embedded": removed_embedded,
        "remaining_patterns": len(load_patterns(database)),
    }


def safe_prune_unused(database: Path, lines: list[str]) -> dict:
    backup = database.with_suffix(".prune-step.db")
    shutil.copy2(database, backup)
    with active_database(database):
        expected = execution_snapshot(lines)
        if not expected["ok"]:
            raise ValueError("invalid_initial_registry")
        try:
            result = prune_unused_patterns(database)
            actual = execution_snapshot(lines)
            differences = execution_differences(expected, actual)
            if not actual["ok"] or differences:
                raise ValueError(f"prune_execution_regression:{differences}")
        except Exception:
            shutil.copy2(backup, database)
            dag_adapter._CACHE_KEY = None
            raise
    backup.unlink(missing_ok=True)
    return result


def safe_dedup_exact_duplicates(database: Path, lines: list[str]) -> dict:
    shutil.copy2(database, database.with_suffix(".pre-exact-dedup.db"))
    accepted = {}
    rejected = {}
    attempted = set()
    with active_database(database):
        expected = execution_snapshot(lines)
        if not expected["ok"]:
            raise ValueError("invalid_initial_registry")
        while True:
            patterns = load_patterns(database)
            by_definition = {}
            duplicate = None
            for pattern in patterns:
                target = by_definition.setdefault(pattern["definition"], pattern["name"])
                pair = (pattern["name"], target)
                if pattern["name"] != target and pair not in attempted:
                    duplicate = pair
                    break
            if duplicate is None:
                break
            candidate, target = duplicate
            attempted.add(duplicate)
            backup = database.with_suffix(".exact-dedup-step.db")
            shutil.copy2(database, backup)
            try:
                dedup_with_baseline(database, database, {candidate: target}, create_backup=False)
                actual = execution_snapshot(lines)
                differences = execution_differences(expected, actual)
                if not actual["ok"] or differences:
                    raise ValueError(f"exact_dedup_execution_regression:{differences}")
                accepted[candidate] = target
            except Exception:
                shutil.copy2(backup, database)
                dag_adapter._CACHE_KEY = None
                rejected[candidate] = target
        final = execution_snapshot(lines)
        ok = final["ok"] and not execution_differences(expected, final)
    database.with_suffix(".exact-dedup-step.db").unlink(missing_ok=True)
    return {
        "ok": ok,
        "accepted": accepted,
        "rejected": rejected,
        "remaining_patterns": len(load_patterns(database)),
    }


def ranked_behavioral_targets(
    candidates: list[dict],
    baseline: list[dict],
    composite_only: bool = False,
) -> dict[str, list[str]]:
    candidate_definitions = {item["name"]: item["definition"] for item in candidates}
    baseline_definitions = {item["name"]: item["definition"] for item in baseline}
    options = {}
    for candidate in candidates:
        candidate_composite = bool(storage.grok_dependencies(candidate["definition"]))
        if candidate_composite != composite_only:
            continue
        examples = [*candidate["positive_examples"], *candidate["negative_examples"]]
        if not examples:
            continue
        scored = []
        for reference in baseline:
            if bool(storage.grok_dependencies(reference["definition"])) != composite_only:
                continue
            if candidate["name"] == reference["name"]:
                continue
            if (
                reference["name"] in candidate_definitions
                and candidate_definitions[reference["name"]] != reference["definition"]
            ):
                continue
            mismatches = sum(
                grok.run_grok(candidate["definition"], example, candidate_definitions)["ok"]
                != grok.run_grok(reference["definition"], example, baseline_definitions)["ok"]
                for example in examples
            )
            similarity = difflib.SequenceMatcher(
                None,
                candidate["definition"],
                reference["definition"],
            ).ratio()
            scored.append((
                mismatches,
                reference["name"] not in candidate_definitions,
                -similarity,
                reference["name"],
            ))
        if scored:
            options[candidate["name"]] = [item[-1] for item in sorted(scored)]
    return options


def safe_dedup_with_baseline(
    database: Path,
    baseline_database: Path,
    lines: list[str] | None = None,
    resume: bool = False,
    relaxed: bool = False,
    composite_only: bool = False,
) -> dict:
    if lines is None:
        lines = Path("data/artifact_cisco_firewall.log").read_text(encoding="utf-8").splitlines()
    progress_path = database.with_suffix(".dedup-progress.json")
    state = {
        "version": 1,
        "status": "running",
        "database": str(database),
        "baseline_database": str(baseline_database),
        "corpus_hash": corpus_hash(lines),
        "relaxed": relaxed,
        "composite_only": composite_only,
        "accepted": {},
        "rejected": {},
        "rejections": {},
        "attempts": {},
    }
    if resume and progress_path.exists():
        saved = json.loads(progress_path.read_text(encoding="utf-8"))
        if (
            saved["baseline_database"] != str(baseline_database)
            or saved["corpus_hash"] != corpus_hash(lines)
            or saved.get("relaxed", False) != relaxed
            or saved.get("composite_only", False) != composite_only
        ):
            raise ValueError("dedup_progress_mismatch")
        state = saved
        state["status"] = "running"
        state.setdefault("attempts", {})
    else:
        shutil.copy2(database, database.with_suffix(".pre-dedup.db"))
    write_progress(progress_path, state)

    with active_database(database):
        if state.get("in_progress"):
            step_backup = database.with_suffix(".dedup-step.db")
            if step_backup.exists():
                shutil.copy2(step_backup, database)
            state.pop("in_progress", None)
            write_progress(progress_path, state)
        expected = execution_snapshot(lines)
        if not expected["ok"]:
            state["status"] = "invalid_initial_registry"
            state["initial_issues"] = {key: value for key, value in expected.items() if key not in {"ok", "executions"}}
            write_progress(progress_path, state)
            raise ValueError(f"invalid_initial_registry:{state['initial_issues']}")
        candidates = load_patterns(database)
        baseline = load_patterns(baseline_database)
        options = ranked_behavioral_targets(candidates, baseline, composite_only=composite_only)
        if not relaxed:
            options = {candidate: targets[:1] for candidate, targets in options.items()}
        state.setdefault("candidates", len(options))
        for candidate, targets in options.items():
            if candidate in state["accepted"] or candidate in state["rejected"]:
                continue
            attempted = state["attempts"].setdefault(candidate, [])
            for target in targets:
                if target in attempted:
                    continue
                step_backup = database.with_suffix(".dedup-step.db")
                shutil.copy2(database, step_backup)
                state["in_progress"] = {"candidate": candidate, "target": target}
                write_progress(progress_path, state)
                rejection = None
                try:
                    before_count = len(load_patterns(database))
                    applied = dedup_with_baseline(database, baseline_database, {candidate: target}, create_backup=False)
                    if applied["mapped"] != 1 or applied["remaining_patterns"] not in {before_count, before_count - 1}:
                        raise ValueError(
                            f"dedup_mapping_not_applied:mapped={applied['mapped']}:"
                            f"before={before_count}:after={applied['remaining_patterns']}"
                        )
                    actual = execution_snapshot(lines)
                    differences = execution_differences(expected, actual)
                    if not actual["ok"] or differences:
                        rejection = {
                            "uncovered": actual["uncovered"][:20],
                            "ambiguous": actual["ambiguous"][:20],
                            "grok_registry_issues": actual["grok_registry_issues"][:20],
                            "dag_adapter_issues": actual["dag_adapter_issues"][:20],
                            "execution_differences": differences,
                        }
                        shutil.copy2(step_backup, database)
                        dag_adapter._CACHE_KEY = None
                    else:
                        state["accepted"][candidate] = target
                except Exception as error:
                    shutil.copy2(step_backup, database)
                    dag_adapter._CACHE_KEY = None
                    rejection = {"error": f"{type(error).__name__}: {error}"}
                attempted.append(target)
                if rejection is not None:
                    if relaxed:
                        state["rejections"][f"{candidate}->{target}"] = rejection
                    else:
                        state["rejected"][candidate] = target
                        state["rejections"][candidate] = rejection
                state.pop("in_progress", None)
                state["remaining_patterns"] = len(load_patterns(database))
                write_progress(progress_path, state)
                if candidate in state["accepted"] or not relaxed:
                    break
            if relaxed and candidate not in state["accepted"] and len(attempted) == len(targets):
                state["rejected"][candidate] = attempted[-1]
                write_progress(progress_path, state)
        final = execution_snapshot(lines)
        state["status"] = "completed" if final["ok"] and not execution_differences(expected, final) else "failed"
        state["remaining_patterns"] = len(load_patterns(database))
        state["final_issues"] = {
            "uncovered": final["uncovered"],
            "ambiguous": final["ambiguous"],
            "grok_registry_issues": final["grok_registry_issues"],
            "dag_adapter_issues": final["dag_adapter_issues"],
            "execution_differences": execution_differences(expected, final),
        }
        write_progress(progress_path, state)
    return {
        "ok": state["status"] == "completed",
        "accepted": state["accepted"],
        "rejected": state["rejected"],
        "rejections": state["rejections"],
        "remaining_patterns": state["remaining_patterns"],
        "progress": str(progress_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Acceptance-driven dedup of atomic Grok patterns.")
    parser.add_argument("database", type=Path)
    parser.add_argument("baseline_database", type=Path)
    parser.add_argument("file", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--relaxed", action="store_true")
    parser.add_argument("--composite-only", action="store_true")
    args = parser.parse_args()
    lines = args.file.read_text(encoding="utf-8").splitlines()
    result = safe_dedup_with_baseline(
        args.database,
        args.baseline_database,
        lines,
        resume=args.resume,
        relaxed=args.relaxed,
        composite_only=args.composite_only,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
