from collections import OrderedDict
from copy import deepcopy
from threading import RLock
from typing import cast

from parser_agent.config import Settings
from parser_agent.engine.matchers.atoms import PATTERN_REFERENCE

from parser_agent.domain.models.issues import ExecutionResult, Issue, IssueKind, ValidationReport, ValidationScope
from parser_agent.domain.models import Atom, ParserDefinition, RegistrySnapshot

from .build import build_snapshot, ensure_near_miss_evidence
from .dispatch import dispatch
from .execute import execute_parser
from .matchers.components import catch_all_composite, execute_component


# Only successful pure validation results are cached. A transient timeout or invalid
# candidate is always recomputed rather than becoming a persistent release blocker.
_VALIDATION_CACHE: OrderedDict[tuple[str, tuple[object, ...]], dict] = OrderedDict()
_VALIDATION_CACHE_LOCK = RLock()


def clear_validation_cache() -> None:
    """Clear successful validation results for isolated tests and explicit maintenance."""
    with _VALIDATION_CACHE_LOCK:
        _VALIDATION_CACHE.clear()


def atom_pattern_issues(atom: Atom) -> list[dict]:
    dynamic = False
    whitespace = False
    in_class = False
    index = 0
    while index < len(atom.pattern):
        char = atom.pattern[index]
        if char == "\\":
            if index + 1 < len(atom.pattern) and atom.pattern[index + 1] in "dDsSwWbB":
                dynamic = True
            index += 2
            continue
        if char == "[":
            in_class = True
            dynamic = True
        elif char == "]":
            in_class = False
        elif char == "." or char in "*+{":
            dynamic = True
        elif char == "?" and (index == 0 or atom.pattern[index - 1] != ":"):
            dynamic = True
        elif char.isspace() and not in_class:
            whitespace = True
        index += 1
    issues = []
    if "%{" in atom.pattern:
        issues.append({"kind": "architecture", "error": "atom_contains_component_reference", "name": atom.name})
    if not dynamic:
        issues.append({"kind": "architecture", "error": "static_atom_should_be_literal", "name": atom.name})
    elif whitespace:
        issues.append({"kind": "architecture", "error": "composite_atom_pattern", "name": atom.name})
    return issues

def field_contract_issues(snapshot: RegistrySnapshot, parser: ParserDefinition) -> list[dict]:
    issues = []
    if not parser.description.strip():
        issues.append({"kind": "documentation", "parser_id": parser.parser_id, "error": "missing_parser_description"})
    if not snapshot.family_descriptions.get(parser.family, "").strip():
        issues.append({"kind": "documentation", "parser_id": parser.parser_id, "error": "missing_family_description"})
    required = {field.name for field in parser.record_schema if field.required}
    if required != set(parser.required_fields):
        issues.append({
            "kind": "schema_required_mismatch",
            "parser_id": parser.parser_id,
            "required_fields": sorted(parser.required_fields),
            "schema_required": sorted(required),
        })
    names = [field.name for field in parser.record_schema]
    if len(names) != len(set(names)):
        issues.append({"kind": "duplicate_schema_field", "parser_id": parser.parser_id})
    for field in parser.record_schema:
        if not field.description.strip():
            issues.append({"kind": "missing_field_description", "parser_id": parser.parser_id, "field": field.name})
        if not field.source.startswith("$"):
            issues.append({
                "kind": "invalid_field_source",
                "parser_id": parser.parser_id,
                "field": field.name,
                "source": field.source,
                "expected": ["$raw", "$raw.<capture>", "$.<capture>"],
            })
        if field.category == "static" and field.value is None:
            issues.append({"kind": "missing_static_value", "parser_id": parser.parser_id, "field": field.name})
        if field.category == "dynamic" and field.value is not None:
            issues.append({"kind": "dynamic_field_has_static_value", "parser_id": parser.parser_id, "field": field.name})
    return issues

def unreachable_components(snapshot: RegistrySnapshot) -> list[dict]:
    reachable = set()
    pending = []
    for parser in snapshot.parsers:
        pending.extend(
            layer.composite for layer in parser.layers
            if layer.kind == "pattern"
        )
    composites = {item.name: item for item in snapshot.composites}
    while pending:
        name = pending.pop()
        if name in reachable:
            continue
        reachable.add(name)
        composite = composites.get(name)
        if composite is not None:
            pending.extend(match.group(1) for match in PATTERN_REFERENCE.finditer(composite.pattern))
    components = [
        *[(item.name, "literal") for item in snapshot.literals],
        *[(item.name, "atom") for item in snapshot.atoms],
        *[(item.name, "composite") for item in snapshot.composites],
    ]
    return [
        {"kind": "unreachable_component", "component_kind": component_kind, "name": name}
        for name, component_kind in components
        if name not in reachable
    ]

def parser_pattern_captures(snapshot: RegistrySnapshot, parser: ParserDefinition) -> set[str] | None:
    """Captures, статически видимые в pattern-only parser; для codec — неизвестно."""
    if any(layer.kind == "codec" for layer in parser.layers):
        return None
    composites = {item.name: item for item in snapshot.composites}
    captures: set[str] = set()
    visited: set[str] = set()

    def visit(name: str) -> None:
        if name in visited:
            return
        visited.add(name)
        composite = composites.get(name)
        if composite is None:
            return
        for match in PATTERN_REFERENCE.finditer(composite.pattern):
            reference, capture = match.groups()
            if capture:
                captures.add(capture)
            if reference in composites:
                visit(reference)

    for layer in parser.layers:
        if layer.composite:
            visit(layer.composite)
    return captures


def authoring_issues(snapshot: RegistrySnapshot) -> list[dict]:
    """Ошибки авторинга с точным recovery до записи нового draft.

    Release validation остаётся финальным гейтом; эти проверки лишь не дают
    сохранить заведомо неисполняемый contract и угадывать его по actual=None.
    """
    issues = []
    for parser in snapshot.parsers:
        captures = parser_pattern_captures(snapshot, parser)
        if captures is None:
            continue
        for condition in parser.applicability:
            if condition.field not in captures:
                issues.append({
                    "error": f"applicability_requires_capture:{condition.field}",
                    "parser_id": parser.parser_id,
                    "field": condition.field,
                    "captures": sorted(captures),
                    "recovery": "Удали условие на статическом теге либо добавь capture с этим именем",
                })
        for field in parser.record_schema:
            if field.category == "static" and (field.source == "$raw" or field.name not in captures):
                issues.append({
                    "error": f"static_field_requires_capture:{field.name}",
                    "parser_id": parser.parser_id,
                    "field": field.name,
                    "source": field.source,
                    "captures": sorted(captures),
                    "recovery": f"Захвати Literal через %{{NAME:{field.name}}} и укажи source=$raw.{field.name}",
                })
    return issues


def component_validation_issues(snapshot: RegistrySnapshot) -> list[dict]:
    issues = []
    try:
        normalized = build_snapshot(snapshot, enrich=False)
        # version — метаданные публикации (publication считает content_hash до штампа),
        # поэтому сверяем пины и идентичность при равных version, а не номер релиза.
        stored = snapshot.model_copy(update={"version": normalized.version})
        if normalized.content_hash() != stored.content_hash():
            issues.append({"kind": "structure", "error": "invalid_identity_or_dependency_pins"})
    except Exception as error:
        return [{"kind": "structure", "error": str(error)}]
    for literal in snapshot.literals:
        if not literal.description.strip():
            issues.append({"kind": "documentation", "name": literal.name, "error": "missing_literal_description"})
        issues.extend(pattern_example_issues(snapshot, literal.name, literal.values, literal.negative_examples))
    for atom in snapshot.atoms:
        if not atom.description.strip():
            issues.append({"kind": "documentation", "name": atom.name, "error": "missing_atom_description"})
        issues.extend(atom_pattern_issues(atom))
        issues.extend(pattern_example_issues(snapshot, atom.name, atom.positive_examples, atom.negative_examples))
    for composite in snapshot.composites:
        if not composite.description.strip():
            issues.append({"kind": "documentation", "name": composite.name, "error": "missing_composite_description"})
        issues.extend(pattern_example_issues(snapshot, composite.name, composite.positive_examples, composite.negative_examples))
    return issues

def _validate_snapshot_uncached(snapshot: RegistrySnapshot) -> dict:
    executions: dict[tuple[str, str], ExecutionResult] = {}

    def execute(current: RegistrySnapshot, parser: ParserDefinition, raw: str) -> ExecutionResult:
        key = (parser.parser_id, raw)
        if key not in executions:
            executions[key] = execute_parser(current, parser, raw)
        return executions[key]

    issues = component_validation_issues(snapshot)
    issues.extend(unreachable_components(snapshot))
    snapshot = ensure_near_miss_evidence(snapshot, executor=execute)
    positive_raw = set()
    for parser in snapshot.parsers:
        issues.extend(field_contract_issues(snapshot, parser))
        for layer in parser.layers:
            if layer.kind == "pattern" and catch_all_composite(snapshot, cast(str, layer.composite)):
                issues.append({
                    "kind": "catch_all",
                    "parser_id": parser.parser_id,
                    "composite": layer.composite,
                })
        if len(snapshot.parsers) > 1:
            sibling_raw = {
                case.raw
                for other in snapshot.parsers
                if other.parser_id != parser.parser_id
                for case in other.evidence
            }
            if not sibling_raw.intersection(parser.negative_evidence):
                issues.append({"kind": "missing_near_miss", "parser_id": parser.parser_id})
        for case in parser.evidence:
            positive_raw.add(case.raw)
            result = execute(snapshot, parser, case.raw)
            if not result["ok"]:
                issues.append({
                    "kind": "semantic" if cast(str, result["error"]).startswith("invalid_field_type") else "positive_evidence",
                    "parser_id": parser.parser_id,
                    "raw": case.raw,
                    "error": result["error"],
                })
                continue
            missing_expected = [name for name in parser.required_fields if name not in case.expected]
            if missing_expected:
                issues.append({
                    "kind": "missing_expected_captures",
                    "parser_id": parser.parser_id,
                    "fields": missing_expected,
                    "raw": case.raw,
                })
            undocumented = sorted(set(result["captures"]) - {field.name for field in parser.record_schema})
            if undocumented:
                issues.append({
                    "kind": "undocumented_captures",
                    "parser_id": parser.parser_id,
                    "fields": undocumented,
                    "raw": case.raw,
                })
            for name, expected in case.expected.items():
                if result["captures"].get(name) != expected:
                    issues.append({
                        "kind": "capture_mismatch",
                        "parser_id": parser.parser_id,
                        "field": name,
                        "expected": expected,
                        "actual": result["captures"].get(name),
                        "raw": case.raw,
                    })
        for raw in parser.negative_evidence:
            if execute(snapshot, parser, raw)["ok"]:
                issues.append({"kind": "negative_evidence", "parser_id": parser.parser_id, "raw": raw})
    for raw in sorted(positive_raw):
        result = dispatch(snapshot, raw, execution_cache=executions)
        if result["status"] != "covered":
            issues.append({"kind": "global_dispatch", "raw": raw, "error": result["status"]})
    return validation_report(issues, len(positive_raw))


def validate_snapshot(snapshot: RegistrySnapshot) -> dict:
    """Reuse a successful pure validation result without sharing mutable reports."""
    settings = Settings.from_env(require_database=False)
    key = (snapshot.content_hash(), settings.execution_fingerprint())
    with _VALIDATION_CACHE_LOCK:
        cached = _VALIDATION_CACHE.get(key)
        if cached is not None:
            _VALIDATION_CACHE.move_to_end(key)
            return deepcopy(cached)
    result = _validate_snapshot_uncached(snapshot)
    if result["ok"]:
        with _VALIDATION_CACHE_LOCK:
            _VALIDATION_CACHE[key] = deepcopy(result)
            _VALIDATION_CACHE.move_to_end(key)
            while len(_VALIDATION_CACHE) > settings.validation_cache_results:
                _VALIDATION_CACHE.popitem(last=False)
    return result


def validate_components(snapshot: RegistrySnapshot) -> dict:
    return validation_report(component_validation_issues(snapshot), 0)

def validation_report(issues: list[dict], evidence: int) -> dict:
    typed_issues = [Issue.model_validate(issue) for issue in issues]
    architecture_kinds = {
        IssueKind.ARCHITECTURE,
        IssueKind.STRUCTURE,
        IssueKind.UNREACHABLE_COMPONENT,
        IssueKind.CATCH_ALL,
        IssueKind.SCHEMA_REQUIRED_MISMATCH,
        IssueKind.INVALID_FIELD_SOURCE,
        IssueKind.MISSING_NEAR_MISS,
    }
    scopes = {
        "architecture": {
            "ok": not any(issue.kind in architecture_kinds for issue in typed_issues),
            "checks": ["component_taxonomy", "dependencies", "layers", "catch_all", "field_contract"],
        },
        "execution": {
            "ok": not any(
                issue.kind not in architecture_kinds | {IssueKind.DOCUMENTATION, IssueKind.SEMANTIC}
                for issue in typed_issues
            ),
            "checks": ["component_examples", "parser_evidence", "global_dispatch"],
        },
        "semantic": {
            "ok": not any(issue.kind == IssueKind.SEMANTIC for issue in typed_issues),
            "checks": ["field_value_types"],
        },
        "documentation": {
            "ok": not any(issue.kind == IssueKind.DOCUMENTATION for issue in typed_issues),
            "checks": ["required_descriptions"],
        },
    }
    return ValidationReport(
        ok=not typed_issues,
        issues=typed_issues,
        evidence=evidence,
        scopes={name: ValidationScope(**scope) for name, scope in scopes.items()},
        not_checked=["independent_golden", "unknown_generalization"],
    ).model_dump(mode="json")

def pattern_example_issues(snapshot: RegistrySnapshot, name: str, positive: list[str], negative: list[str]) -> list[dict]:
    issues = []
    for raw in positive:
        result = execute_component(snapshot, name, raw)
        if not result["ok"]:
            issue = {"kind": "PATTERN_POSITIVE", "name": name, "raw": raw, "error": result["error"]}
            for key in ("failing_path", "matched_prefix", "failed_input", "remaining_input", "residual", "trace"):
                if result.get(key) is not None:
                    issue[key] = result[key]
            issues.append(issue)
    for raw in negative:
        if execute_component(snapshot, name, raw)["ok"]:
            issues.append({"kind": "PATTERN_NEGATIVE", "name": name, "raw": raw})
    return issues
