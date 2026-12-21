from collections.abc import Callable

from parser_agent.engine.matchers.atoms import PATTERN_REFERENCE

from parser_agent.domain.models.issues import ExecutionResult
from parser_agent.domain.models import Atom, Composite, FieldSpec, Literal, ParserDefinition, RegistrySnapshot

from .execute import execute_parser
from .matchers.tree import parse_pattern


def normalize_parser_metadata(parser: ParserDefinition) -> ParserDefinition:
    schema = parser.record_schema or [
        FieldSpec(name=name, source=f"$.{name}", description=f"Captured field {name}")
        for name in parser.required_fields
    ]
    return parser.model_copy(update={
        "record_schema": schema,
        "description": parser.description or f"{parser.family} parser {parser.parser_id}",
    })

def enrich_record_schemas(snapshot: RegistrySnapshot) -> RegistrySnapshot:
    parsers = []
    for parser in snapshot.parsers:
        schema = list(parser.record_schema)
        names = {field.name for field in schema}
        for case in parser.evidence:
            result = execute_parser(snapshot, parser, case.raw)
            if not result["ok"]:
                continue
            for name in result["captures"]:
                if name not in names:
                    schema.append(FieldSpec(
                        name=name,
                        source=f"$.{name}",
                        required=False,
                        description=f"Captured field {name}",
                    ))
                    names.add(name)
        parsers.append(parser.model_copy(update={"record_schema": schema}))
    return snapshot.model_copy(update={"parsers": parsers})

def _fill_expected_evidence(
    snapshot: RegistrySnapshot,
    executor: Callable[[RegistrySnapshot, ParserDefinition, str], ExecutionResult] = execute_parser,
) -> RegistrySnapshot:
    """Пустой expected — выводимое поле: прогон парсера по raw даёт точные захваты.

    Заполняются только пустые expected (модель доверяет вывод системы); непустые
    не переписываются никогда — иначе evidence перестанет пинить поведение.
    Неразобранная строка остаётся пустой: validate честно вернёт
    missing_expected_captures и positive_evidence.
    """
    parsers = []
    for parser in snapshot.parsers:
        evidence = list(parser.evidence)
        changed = False
        for index, case in enumerate(evidence):
            if case.expected:
                continue
            result = executor(snapshot, parser, case.raw)
            if not result["ok"]:
                continue
            derived = {name: result["captures"][name] for name in parser.required_fields if name in result["captures"]}
            if not derived:
                continue
            evidence[index] = case.model_copy(update={"expected": derived})
            changed = True
        parsers.append(parser.model_copy(update={"evidence": evidence}) if changed else parser)
    return snapshot.model_copy(update={"parsers": parsers})


def merge_parser_evidence(previous: ParserDefinition, current: ParserDefinition) -> ParserDefinition:
    """Keep distinct positive history, but let the current version replace stale assertions."""
    evidence = list(previous.evidence)
    positions = {case.raw: index for index, case in enumerate(evidence)}
    for case in current.evidence:
        if case.raw in positions:
            # A new grammar may change or remove captures on the same RAW. Empty
            # expected is re-derived after the merge; old keys must not survive.
            evidence[positions[case.raw]] = case
        else:
            evidence.append(case)
    schema = {field.name: field for field in previous.record_schema}
    for field in current.record_schema:
        if field.name in schema:
            previous_field = schema[field.name]
            schema[field.name] = field.model_copy(update={
                "required": previous_field.required or field.required,
                "description": field.description or previous_field.description,
            })
        else:
            schema[field.name] = field
    return current.model_copy(update={
        "evidence": evidence,
        # Negative assertions are a replacement set: retaining a stale negative
        # makes a corrected parser impossible to publish. ensure_near_miss_evidence
        # adds a fresh proven near-miss after this merge.
        "negative_evidence": list(dict.fromkeys(current.negative_evidence)),
        "required_fields": list(dict.fromkeys([
            *previous.required_fields,
            *current.required_fields,
        ])),
        "record_schema": list(schema.values()),
    })

def _component_maps(
    base: RegistrySnapshot,
    literals: list[Literal] | None,
    atoms: list[Atom] | None,
    composites: list[Composite] | None,
    enrich: bool,
) -> tuple[dict[str, Literal], dict[str, Atom], dict[str, Composite]]:
    literal_map = {item.name: item for item in base.literals}
    literal_map.update({item.name: item.identified() for item in literals or []})
    atom_map = {item.name: item for item in base.atoms}
    atom_map.update({item.name: item.identified() for item in atoms or []})
    composite_map = {item.name: item for item in base.composites}
    composite_map.update({item.name: item for item in composites or []})
    if not enrich:
        return literal_map, atom_map, composite_map
    return (
        {name: item.model_copy(update={"description": item.description or f"Literal {name}"}) for name, item in literal_map.items()},
        {name: item.model_copy(update={"description": item.description or f"Atom {name}"}) for name, item in atom_map.items()},
        {name: item.model_copy(update={"description": item.description or f"Composite {name}"}) for name, item in composite_map.items()},
    )


def _parser_map(
    base: RegistrySnapshot,
    parsers: list[ParserDefinition] | None,
    enrich: bool,
) -> dict[str, ParserDefinition]:
    parser_map = {
        item.parser_id: normalize_parser_metadata(item) if enrich else item
        for item in base.parsers
    }
    for item in parsers or []:
        if item.parser_id in parser_map:
            item = merge_parser_evidence(parser_map[item.parser_id], item)
        parser_map[item.parser_id] = normalize_parser_metadata(item) if enrich else item
    return parser_map


def _resolve_dependencies(
    literal_map: dict[str, Literal],
    atom_map: dict[str, Atom],
    composite_map: dict[str, Composite],
) -> dict[str, str]:
    resolved = {}
    visiting = set()

    def resolve(name: str) -> str:
        if name in resolved:
            return resolved[name]
        if name in visiting:
            raise ValueError(f"dependency_cycle:{name}")
        if name in literal_map:
            identifier = literal_map[name].id
        elif name in atom_map:
            identifier = atom_map[name].id
        elif name in composite_map:
            visiting.add(name)
            composite = composite_map[name]
            references = {match.group(1) for match in PATTERN_REFERENCE.finditer(composite.pattern)}
            if not references:
                raise ValueError(f"composite_has_no_dependencies:{name}")
            dependencies = {reference: resolve(reference) for reference in sorted(references)}
            identifier = composite.model_copy(update={"dependencies": dependencies}).identified().id
            visiting.remove(name)
        else:
            raise ValueError(f"unknown_dependency:{name}")
        resolved[name] = identifier
        return identifier

    for name in set(literal_map) | set(atom_map) | set(composite_map):
        resolve(name)
    return resolved


def _check_composite_patterns(snapshot: RegistrySnapshot) -> None:
    for composite in snapshot.composites:
        parse_pattern(composite.pattern)


def build_snapshot(
    base: RegistrySnapshot | None = None,
    atoms: list[Atom] | None = None,
    composites: list[Composite] | None = None,
    parsers: list[ParserDefinition] | None = None,
    family_descriptions: dict[str, str] | None = None,
    enrich: bool = True,
    literals: list[Literal] | None = None,
) -> RegistrySnapshot:
    base = base or RegistrySnapshot()
    literal_map, atom_map, composite_map = _component_maps(base, literals, atoms, composites, enrich)
    parser_map = _parser_map(base, parsers, enrich)
    names = set(literal_map) | set(atom_map) | set(composite_map)
    if len(names) != len(literal_map) + len(atom_map) + len(composite_map):
        raise ValueError("component_names_must_be_unique")
    resolved = _resolve_dependencies(literal_map, atom_map, composite_map)
    families = dict(base.family_descriptions)
    families.update(family_descriptions or {})
    for parser in parser_map.values():
        if not families.get(parser.family):
            families[parser.family] = parser.description or parser.family
    snapshot = RegistrySnapshot(
        family_descriptions=families,
        literals=sorted(literal_map.values(), key=lambda item: item.name),
        atoms=sorted(atom_map.values(), key=lambda item: item.name),
        composites=sorted(resolved_composites(composite_map, resolved), key=lambda item: item.name),
        parsers=sorted(parser_map.values(), key=lambda item: item.parser_id),
    )
    _check_composite_patterns(snapshot)
    if not enrich:
        return snapshot
    return enrich_record_schemas(ensure_near_miss_evidence(_fill_expected_evidence(snapshot)))

def resolved_composites(composites: dict[str, Composite], resolved: dict[str, str]) -> list[Composite]:
    result = []
    for name, composite in composites.items():
        references = {match.group(1) for match in PATTERN_REFERENCE.finditer(composite.pattern)}
        dependencies = {reference: resolved[reference] for reference in sorted(references)}
        result.append(composite.model_copy(update={"dependencies": dependencies}).identified())
    return result

def compute_near_miss_evidence(
    snapshot: RegistrySnapshot,
    executor: Callable[[RegistrySnapshot, ParserDefinition, str], ExecutionResult] = execute_parser,
) -> dict[str, list[str]]:
    evidence = {}
    for parser in snapshot.parsers:
        negative = set(parser.negative_evidence)
        candidates = [
            (other.family != parser.family, case.raw)
            for other in snapshot.parsers
            if other.parser_id != parser.parser_id
            for case in other.evidence
        ]
        for _, raw in sorted(candidates):
            if not executor(snapshot, parser, raw)["ok"]:
                negative.add(raw)
                break
        evidence[parser.parser_id] = sorted(negative)
    return evidence


def apply_near_miss_evidence(
    snapshot: RegistrySnapshot,
    evidence: dict[str, list[str]],
) -> RegistrySnapshot:
    parsers = [
        parser.model_copy(update={
            "negative_evidence": evidence.get(parser.parser_id, parser.negative_evidence),
        })
        for parser in snapshot.parsers
    ]
    return snapshot.model_copy(update={"parsers": parsers})


def ensure_near_miss_evidence(
    snapshot: RegistrySnapshot,
    executor: Callable[[RegistrySnapshot, ParserDefinition, str], ExecutionResult] = execute_parser,
) -> RegistrySnapshot:
    return apply_near_miss_evidence(snapshot, compute_near_miss_evidence(snapshot, executor))
