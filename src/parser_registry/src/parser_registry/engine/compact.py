from collections import defaultdict

from parser_registry.domain.models import RegistrySnapshot

from .build import build_snapshot
from .dispatch import dispatch
from .matchers.atoms import PATTERN_REFERENCE


def _rewrite_pattern(pattern: str, aliases: dict[str, str]) -> str:
    def replace(match) -> str:
        name = aliases.get(match.group(1), match.group(1))
        capture = f":{match.group(2)}" if match.group(2) else ""
        return f"%{{{name}{capture}}}"

    return PATTERN_REFERENCE.sub(replace, pattern)


def _reachable(snapshot: RegistrySnapshot) -> set[str]:
    composites = {item.name: item for item in snapshot.composites}
    reachable = set()
    pending = [layer.composite for parser in snapshot.parsers for layer in parser.layers if layer.composite]
    while pending:
        name = pending.pop()
        if name in reachable:
            continue
        reachable.add(name)
        composite = composites.get(name)
        if composite is not None:
            pending.extend(match.group(1) for match in PATTERN_REFERENCE.finditer(composite.pattern))
    return reachable


def _merge_examples(members: list, attribute: str) -> list[str]:
    return list(dict.fromkeys(value for item in members for value in getattr(item, attribute)))


def _merge_descriptions(members: list) -> str:
    return "\n".join(dict.fromkeys(item.description.strip() for item in members if item.description.strip()))


def _compact_pass(snapshot: RegistrySnapshot) -> tuple[RegistrySnapshot, list[dict], list[dict], dict[str, str]]:
    reachable = _reachable(snapshot)
    removed = [
        {"kind": kind, "name": item.name}
        for kind, items in (
            ("literal", snapshot.literals),
            ("atom", snapshot.atoms),
            ("composite", snapshot.composites),
        )
        for item in items
        if item.name not in reachable
    ]
    removed_names = {item["name"] for item in removed}
    aliases: dict[str, str] = {}
    merged = []
    working = snapshot

    for collection, kind in (("literals", "literal"), ("atoms", "atom"), ("composites", "composite")):
        items = [item for item in getattr(working, collection) if item.name not in removed_names]
        groups = defaultdict(list)
        for item in items:
            if kind == "literal":
                signature = (kind, tuple(item.values))
            elif kind == "atom":
                signature = (kind, item.pattern)
            else:
                signature = (kind, item.syntax, _rewrite_pattern(item.pattern, aliases))
            groups[signature].append(item)

        compacted_items = []
        for group in groups.values():
            members = sorted(group, key=lambda item: item.name)
            canonical = members[0]
            for alias in members[1:]:
                aliases[alias.name] = canonical.name
            if len(members) > 1:
                merged.append({
                    "kind": kind,
                    "canonical": canonical.name,
                    "aliases": [item.name for item in members[1:]],
                })
            updates = {
                "description": _merge_descriptions(members),
                "negative_examples": _merge_examples(members, "negative_examples"),
            }
            if kind != "literal":
                updates["positive_examples"] = _merge_examples(members, "positive_examples")
            if kind == "composite":
                updates["pattern"] = _rewrite_pattern(canonical.pattern, aliases)
            compacted_items.append(canonical.model_copy(update=updates))
        working = working.model_copy(update={collection: compacted_items})

    composites = [
        item.model_copy(update={"pattern": _rewrite_pattern(item.pattern, aliases)})
        for item in working.composites
    ]
    parsers = []
    for parser in working.parsers:
        layers = [
            layer.model_copy(update={"composite": aliases.get(layer.composite, layer.composite)})
            if layer.composite
            else layer
            for layer in parser.layers
        ]
        parsers.append(parser.model_copy(update={"layers": layers}))
    return working.model_copy(update={"composites": composites, "parsers": parsers}), merged, removed, aliases


def compaction_equivalence(before: RegistrySnapshot, after: RegistrySnapshot) -> dict:
    raw_values = sorted({
        raw
        for parser in before.parsers
        for raw in [*(case.raw for case in parser.evidence), *parser.negative_evidence]
    })
    issues = []
    for raw in raw_values:
        try:
            previous = dispatch(before, raw)
            current = dispatch(after, raw)
        except Exception as error:
            issues.append({"kind": "execution_error", "raw": raw, "error": f"{type(error).__name__}: {error}"})
            continue
        previous_result = previous.get("result", {})
        current_result = current.get("result", {})
        previous_matches = sorted(item["parser_id"] for item in previous.get("matches", []))
        current_matches = sorted(item["parser_id"] for item in current.get("matches", []))
        if (
            previous["status"] != current["status"]
            or previous.get("parser_id") != current.get("parser_id")
            or previous_matches != current_matches
            or previous_result.get("captures", {}) != current_result.get("captures", {})
            or previous_result.get("residual") != current_result.get("residual")
        ):
            issues.append({
                "kind": "behavior_mismatch",
                "raw": raw,
                "before": {
                    "status": previous["status"],
                    "parser_id": previous.get("parser_id"),
                    "captures": previous_result.get("captures", {}),
                    "residual": previous_result.get("residual"),
                },
                "after": {
                    "status": current["status"],
                    "parser_id": current.get("parser_id"),
                    "captures": current_result.get("captures", {}),
                    "residual": current_result.get("residual"),
                },
            })
    return {"ok": not issues, "checks": len(raw_values), "issues": issues}


def compact_snapshot(snapshot: RegistrySnapshot) -> tuple[RegistrySnapshot, dict]:
    working = snapshot
    merged = []
    removed = []
    changed = False
    for _ in range(len(snapshot.literals) + len(snapshot.atoms) + len(snapshot.composites) + 1):
        working, pass_merged, pass_removed, aliases = _compact_pass(working)
        merged.extend(pass_merged)
        removed.extend(pass_removed)
        if not aliases and not pass_removed:
            break
        changed = True
    else:
        raise RuntimeError("compaction_did_not_converge")

    if not changed:
        return snapshot, {
            "status": "unchanged",
            "changed": False,
            "before": _counts(snapshot),
            "after": _counts(snapshot),
            "merged": [],
            "removed": [],
            "equivalence": {"ok": True, "checks": 0, "issues": []},
        }

    compacted = build_snapshot(
        literals=working.literals,
        atoms=working.atoms,
        composites=working.composites,
        parsers=working.parsers,
        family_descriptions=working.family_descriptions,
        enrich=False,
    ).model_copy(update={"version": snapshot.version})
    equivalence = compaction_equivalence(snapshot, compacted)
    return compacted, {
        "status": "compacted" if equivalence["ok"] else "rejected",
        "changed": compacted.content_hash() != snapshot.content_hash(),
        "before": _counts(snapshot),
        "after": _counts(compacted),
        "merged": merged,
        "removed": removed,
        "equivalence": equivalence,
    }


def _counts(snapshot: RegistrySnapshot) -> dict[str, int]:
    return {
        "literals": len(snapshot.literals),
        "atoms": len(snapshot.atoms),
        "composites": len(snapshot.composites),
        "parsers": len(snapshot.parsers),
    }
