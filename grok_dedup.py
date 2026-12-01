import json
import re
import shutil
import sqlite3
from pathlib import Path

import grok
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
        for reference in baseline:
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


def dedup_with_baseline(database: Path, baseline_database: Path, mapping: dict[str, str] | None = None) -> dict:
    shutil.copy2(database, database.with_suffix(".pre-dedup.db"))
    candidates = load_patterns(database)
    baseline = load_patterns(baseline_database)
    if mapping is None:
        mapping = behavioral_mapping(candidates, baseline)
    baseline_by_name = {item["name"]: item for item in baseline}
    current_by_name = {item["name"]: item for item in candidates}
    mapping = {
        candidate: target
        for candidate, target in mapping.items()
        if target not in current_by_name
        or current_by_name[target]["definition"] == baseline_by_name[target]["definition"]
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
                    pattern = reference
                else:
                    pattern = {
                        **pattern,
                        "definition": remap_references(pattern["definition"], mapping),
                    }
                remapped_patterns.append(pattern)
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
                    json.dumps(remapped_patterns, ensure_ascii=False),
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


def safe_dedup_with_baseline(database: Path, baseline_database: Path) -> dict:
    import coordinated_corpus

    candidates = load_patterns(database)
    baseline = load_patterns(baseline_database)
    mapping = behavioral_mapping(candidates, baseline)
    accepted = {}
    rejected = {}
    for candidate, target in mapping.items():
        shutil.copy2(database, database.with_suffix(".dedup-step.db"))
        dedup_with_baseline(database, baseline_database, {candidate: target})
        issues = coordinated_corpus.global_dispatch_issues(
            Path('data/artifact_cisco_firewall.log').read_text(encoding='utf-8').splitlines()
        )
        if issues["uncovered"] or issues["ambiguous"]:
            shutil.copy2(database.with_suffix(".dedup-step.db"), database)
            rejected[candidate] = target
        else:
            accepted[candidate] = target
    return {"accepted": accepted, "rejected": rejected, "remaining_patterns": len(load_patterns(database))}
