"""Taxonomy AST emitter coverage with explicit non-public exception triage."""

import json
from pathlib import Path

from agent_core.error_coverage import Emission, duplicate_catalog_codes, scan_source, write_coverage
from taxonomy_agent.domain import ERROR_CATALOG


EmitterKey = tuple[str, str, str]

# Pydantic and argparse render these messages as validation diagnostics, not as
# machine-readable taxonomy errors. A corrupted bundled reference is likewise an
# internal package-integrity failure. Keep entries exact: changing or adding an
# emitter requires a new conscious triage instead of a directory-wide exemption.
NON_PUBLIC_EMITTERS: dict[EmitterKey, str] = {
    ("domain/models/case.py", "raise", "submitted case requires result"): "pydantic-validation",
    ("domain/models/case.py", "raise", "result requires submitted status"): "pydantic-validation",
    ("domain/models/mapping.py", "raise", "observed normalized field names must be unique"): "pydantic-validation",
    ("domain/models/mapping.py", "raise", "unused capture names must be unique"): "pydantic-validation",
    ("domain/models/mapping.py", "raise", "mapping targets must be unique"): "pydantic-validation",
    ("domain/models/mapping.py", "raise", "normalized source must be a field name"): "pydantic-validation",
    ("domain/models/mapping.py", "raise", "normalized field rule cannot have a constant"): "pydantic-validation",
    ("domain/models/mapping.py", "raise", "constant rule source must be null"): "pydantic-validation",
    ("domain/models/mapping.py", "raise", "constant rule cannot have a source condition"): "pydantic-validation",
    ("domain/models/mapping.py", "raise", "unused normalized reason key must be a field name"): "pydantic-validation",
    ("domain/models/mapping.py", "raise", "unused normalized reason must not be blank"): "pydantic-validation",
    ("domain/models/response.py", "raise", "blocked response requires limitations"): "pydantic-validation",
    ("domain/models/response.py", "raise", "accepted response requires validate_draft state_hash"): "pydantic-validation",
    ("domain/models/taxonomy.py", "raise", "taxonomy field names must be unique"): "pydantic-validation",
    ("domain/models/taxonomy.py", "raise", "taxonomy enum values must be unique per field"): "pydantic-validation",
    ("domain/models/taxonomy.py", "raise", "taxonomy category rows must be unique"): "pydantic-validation",
    (
        "domain/models/taxonomy.py",
        "raise",
        "taxonomy mappings must be unique per parser and normalization release",
    ): "pydantic-validation",
    ("entrypoints/cli.py", "raise", "expected a JSON object"): "argparse-validation",
    ("services/reference.py", "raise", "Bundled taxonomy identifier mismatch: "): "bundled-reference-integrity",
}


def _key(emission: Emission) -> EmitterKey:
    return emission.path, emission.kind, emission.literal


def triage_emissions(emissions: list[Emission]) -> tuple[list[Emission], list[Emission], list[Emission]]:
    """Split emitters into catalogued public, reviewed non-public and untriaged rows."""
    public: list[Emission] = []
    internal: list[Emission] = []
    missing: list[Emission] = []
    for emission in emissions:
        if emission.code is not None:
            public.append(emission)
        elif _key(emission) in NON_PUBLIC_EMITTERS:
            internal.append(emission)
        else:
            missing.append(emission)
    return public, internal, missing


def _annotate_report(output: Path, internal: list[Emission], missing: list[Emission]) -> None:
    report = json.loads(output.read_text(encoding="utf-8"))
    for row in report["rows"]:
        key = row["path"], row["kind"], row["literal"]
        if key in NON_PUBLIC_EMITTERS:
            row["triage"] = NON_PUBLIC_EMITTERS[key]
    report["triaged_non_public"] = len(internal)
    report["untriaged"] = len(missing)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main_error_coverage(
    source_root: Path,
    tests_root: Path,
    output: Path,
    catalog: dict = ERROR_CATALOG,
) -> int:
    """Fail on uncatalogued public emitters, stale triage or duplicate catalog codes."""
    emissions = scan_source(source_root, catalog)
    public, internal, missing = triage_emissions(emissions)
    write_coverage(emissions, tests_root, output)
    _annotate_report(output, internal, missing)

    failed = False
    duplicates = duplicate_catalog_codes(source_root / "domain" / "models" / "errors.py")
    if duplicates:
        failed = True
        print("ERROR: duplicate _spec codes:", ", ".join(duplicates))
    for spec in catalog.values():
        if spec.llm and not spec.recovery.strip():
            failed = True
            print(f"ERROR: llm code without recovery: {spec.code}")
    for item in missing:
        failed = True
        print(f"ERROR: untriaged {item.kind} {item.path}:{item.line}: {item.literal}")
    uncatalogued_keys = {_key(item) for item in emissions if item.code is None}
    stale = sorted(set(NON_PUBLIC_EMITTERS) - uncatalogued_keys)
    for key in stale:
        failed = True
        print(f"ERROR: stale non-public emitter triage: {key[0]} {key[1]} {key[2]}")

    if internal:
        print(f"ℹ️ Non-public AST candidates triaged: {len(internal)}; отчёт: {output}")
    if not failed:
        print(f"✅ Public error emitters покрыты: {len(public)}; отчёт: {output}")
    return int(failed)
