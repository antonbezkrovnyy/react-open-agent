"""Deterministic renderer, closed parser and static validation for the MP SIEM AST."""

import re
from typing import NoReturn

from pydantic import ValidationError

from taxonomy_agent.domain.models.mp_siem import (
    MpAssignment,
    MpCsvIndex,
    MpExpression,
    MpFieldRef,
    MpKeyLookup,
    MpKeyValueToken,
    MpRuleParseResult,
    MpSiemRule,
    MpSiemRuleVariant,
    MpSimpleToken,
    MpStaticCapture,
    MpStringLiteral,
    MpTextCapture,
    MpTextChoice,
    MpTextLiteral,
    MpTextPart,
    MpTextTemplate,
    MpToken,
    MpUntilToken,
    MpVariableRef,
)
from taxonomy_agent.domain.models.taxonomy import TaxonomyField, TaxonomySnapshot
from taxonomy_agent.engine.mapping import validate_event_values


_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*$")
_ASSIGNMENT = re.compile(r"^([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*)\s*=\s*(.+)$")
_TOKEN_CALL = re.compile(r"^([A-Z]+)\((.*)\)$", re.DOTALL)
_KEY_LOOKUP = re.compile(r"^\$([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*)\[(.*)\]$", re.DOTALL)
_SIMPLE_TYPES = {
    "IPV4": "IPAddress",
    "IPV6": "IPAddress",
    "HOSTNAME": "String",
    "NUMBER": "Number",
}


class _ParseFailure(Exception):
    """Internal control flow converted to a typed public parser result."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _parse_error(detail: str) -> NoReturn:
    raise _ParseFailure(f"mp_parse_error:{detail}")


def _unsupported(detail: str) -> NoReturn:
    raise _ParseFailure(f"mp_unsupported_construct:{detail}")


def _safe_string(value: str) -> bool:
    return not any(character in "\"'\\" or ord(character) < 32 for character in value)


def _string(value: str) -> MpStringLiteral:
    if not _safe_string(value):
        _unsupported("string_escaping")
    return MpStringLiteral(kind="string", value=value)


def _quoted_string(source: str) -> MpStringLiteral:
    source = source.strip()
    if len(source) < 2 or not source.startswith('"') or not source.endswith('"'):
        _parse_error("expected_double_quoted_string")
    value = source[1:-1]
    if '"' in value:
        _unsupported("quoted_string_escaping")
    return _string(value)


def _render_string(value: str) -> str:
    return f'"{value}"'


def _render_variable(variable: MpVariableRef) -> str:
    return f"${variable.name}"


def _render_token(token: MpToken) -> str:
    if isinstance(token, MpSimpleToken):
        return token.kind
    if isinstance(token, MpUntilToken):
        return f"UNTIL({_render_string(token.delimiter)})"
    return (
        "KEYVALUE("
        f"{_render_string(token.pair_separator)}, "
        f"{_render_string(token.key_separator)}, "
        f"{_render_string(token.value_escape)})"
    )


def _render_capture(capture: MpTextCapture) -> str:
    token = _render_token(capture.token)
    if capture.target is None:
        return token
    if isinstance(capture.target, MpVariableRef):
        return f"{_render_variable(capture.target)}={token}"
    return f"{capture.target.name}={token}"


def _render_text_part(part: MpTextPart) -> str:
    if isinstance(part, MpTextLiteral):
        return part.text
    if isinstance(part, MpTextCapture):
        return f"{{{_render_capture(part)}}}"
    if isinstance(part, MpStaticCapture):
        return f"{{{part.target.name}={_render_string(part.value)}}}"
    return f"{{{('|'.join(_render_capture(option) for option in part.options))}}}"


def _render_expression(expression: MpExpression) -> str:
    if isinstance(expression, MpStringLiteral):
        return _render_string(expression.value)
    if isinstance(expression, MpKeyLookup):
        return f"{_render_variable(expression.variable)}[{_render_string(expression.key.value)}]"
    return (
        "csv("
        f"{_render_expression(expression.source)}, "
        f"{_render_string(expression.delimiter.value)}, "
        f"{_render_string(expression.escape.value)})[{expression.index}]"
    )


def render_mp_rule(rule: MpSiemRule) -> str:
    """Serialize the supported AST deterministically without changing its semantics."""
    template = "".join(_render_text_part(part) for part in rule.text.parts)
    assignments = "\n".join(
        f"{assignment.target.name} = {_render_expression(assignment.expression)}"
        for assignment in rule.assignments
    )
    return f"TEXT = '{template}'\n\n{assignments}\n"


def _split_top_level(source: str, delimiter: str) -> list[str]:
    parts: list[str] = []
    start = 0
    quoted = False
    parentheses = 0
    for index, character in enumerate(source):
        if character == '"':
            quoted = not quoted
        elif not quoted:
            if character == "(":
                parentheses += 1
            elif character == ")":
                parentheses -= 1
                if parentheses < 0:
                    _parse_error("unbalanced_parentheses")
            elif character == delimiter and parentheses == 0:
                parts.append(source[start:index])
                start = index + 1
    if quoted:
        _parse_error("unterminated_double_quote")
    if parentheses != 0:
        _parse_error("unbalanced_parentheses")
    parts.append(source[start:])
    return parts


def _top_level_assignment(source: str) -> tuple[str, str] | None:
    quoted = False
    parentheses = 0
    for index, character in enumerate(source):
        if character == '"':
            quoted = not quoted
        elif not quoted:
            if character == "(":
                parentheses += 1
            elif character == ")":
                parentheses -= 1
            elif character == "=" and parentheses == 0:
                return source[:index], source[index + 1:]
    return None


def _group_end(template: str, start: int) -> int:
    quoted = False
    parentheses = 0
    for index in range(start, len(template)):
        character = template[index]
        if character == '"':
            quoted = not quoted
        elif not quoted:
            if character == "{":
                _unsupported("nested_text_group")
            if character == "(":
                parentheses += 1
            elif character == ")":
                parentheses -= 1
                if parentheses < 0:
                    _parse_error("unbalanced_parentheses")
            elif character == "}" and parentheses == 0:
                return index
    _parse_error("unterminated_text_group")


def _parse_target(source: str) -> MpVariableRef | MpFieldRef:
    target = source.strip()
    if target.startswith("$"):
        name = target[1:]
        if _NAME.fullmatch(name) is None:
            _parse_error("invalid_variable_target")
        return MpVariableRef(kind="variable", name=name)
    if _NAME.fullmatch(target) is None:
        _parse_error("invalid_field_target")
    return MpFieldRef(kind="field", name=target)


def _parse_token(source: str) -> MpToken:
    token = source.strip()
    if token in _SIMPLE_TYPES:
        return MpSimpleToken(kind=token)  # type: ignore[arg-type]
    match = _TOKEN_CALL.fullmatch(token)
    if match is None:
        _unsupported(f"token:{token}")
    name, raw_arguments = match.groups()
    arguments = [_quoted_string(item) for item in _split_top_level(raw_arguments, ",")]
    if name == "UNTIL":
        if len(arguments) != 1:
            _unsupported("UNTIL_arity")
        if not arguments[0].value:
            _parse_error("empty_UNTIL_delimiter")
        return MpUntilToken(kind="UNTIL", delimiter=arguments[0].value)
    if name == "KEYVALUE":
        if len(arguments) != 3:
            _unsupported("KEYVALUE_arity")
        pair_separator, key_separator, value_escape = (item.value for item in arguments)
        if len(pair_separator) != 1 or len(key_separator) != 1 or len(value_escape) > 1:
            _unsupported("KEYVALUE_separator_width")
        return MpKeyValueToken(
            kind="KEYVALUE",
            pair_separator=pair_separator,
            key_separator=key_separator,
            value_escape=value_escape,
        )
    _unsupported(f"token:{name}")


def _parse_capture(source: str) -> MpTextCapture | MpStaticCapture:
    assignment = _top_level_assignment(source)
    if assignment is None:
        token = _parse_token(source)
        if not isinstance(token, MpSimpleToken) or token.kind != "NUMBER":
            _unsupported("anonymous_non_NUMBER_token")
        return MpTextCapture(kind="capture", target=None, token=token)
    raw_target, raw_value = assignment
    target = _parse_target(raw_target)
    value = raw_value.strip()
    if value.startswith('"'):
        if not isinstance(target, MpFieldRef):
            _unsupported("static_variable_capture")
        return MpStaticCapture(kind="static_capture", target=target, value=_quoted_string(value).value)
    return MpTextCapture(kind="capture", target=target, token=_parse_token(value))


def _parse_text(template: str) -> MpTextTemplate:
    if not template:
        _unsupported("empty_TEXT")
    parts: list[MpTextPart] = []
    literal_start = 0
    index = 0
    while index < len(template):
        character = template[index]
        if character in "'\\\r\n" or ord(character) < 32:
            _unsupported("TEXT_literal_escaping_or_control")
        if character == "}":
            _parse_error("unexpected_text_group_end")
        if character != "{":
            index += 1
            continue
        if index > literal_start:
            parts.append(MpTextLiteral(kind="literal", text=template[literal_start:index]))
        end = _group_end(template, index + 1)
        content = template[index + 1:end]
        alternatives = _split_top_level(content, "|")
        if len(alternatives) > 1:
            captures = [_parse_capture(option) for option in alternatives]
            if any(not isinstance(option, MpTextCapture) or not isinstance(option.target, MpFieldRef) for option in captures):
                _unsupported("non_field_choice_alternative")
            parts.append(MpTextChoice(
                kind="choice",
                options=tuple(option for option in captures if isinstance(option, MpTextCapture)),
            ))
        else:
            if not content.strip():
                _unsupported("empty_text_group")
            parts.append(_parse_capture(content))
        index = end + 1
        literal_start = index
    if literal_start < len(template):
        parts.append(MpTextLiteral(kind="literal", text=template[literal_start:]))
    return MpTextTemplate(parts=tuple(parts))


def _call_end(source: str, start: int) -> int:
    quoted = False
    depth = 0
    for index in range(start, len(source)):
        character = source[index]
        if character == '"':
            quoted = not quoted
        elif not quoted:
            if character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
                if depth == 0:
                    return index
                if depth < 0:
                    break
    _parse_error("unterminated_csv_call")


def _parse_key_lookup(source: str) -> MpKeyLookup:
    match = _KEY_LOOKUP.fullmatch(source.strip())
    if match is None:
        _unsupported("expression")
    name, raw_key = match.groups()
    return MpKeyLookup(
        kind="key_lookup",
        variable=MpVariableRef(kind="variable", name=name),
        key=_quoted_string(raw_key),
    )


def _parse_expression(source: str) -> MpExpression:
    expression = source.strip()
    if expression.startswith('"'):
        return _quoted_string(expression)
    if expression.startswith("csv("):
        end = _call_end(expression, 3)
        suffix = expression[end + 1:].strip()
        if suffix != "[0]":
            _unsupported("csv_index_other_than_zero")
        arguments = _split_top_level(expression[4:end], ",")
        if len(arguments) != 3:
            _unsupported("csv_arity")
        return MpCsvIndex(
            kind="csv_index",
            source=_parse_key_lookup(arguments[0]),
            delimiter=_quoted_string(arguments[1]),
            escape=_quoted_string(arguments[2]),
            index=0,
        )
    return _parse_key_lookup(expression)


def _parse_rule(source: str) -> MpSiemRule:
    source = source.strip()
    if not source.startswith("TEXT"):
        _parse_error("missing_TEXT")
    index = 4
    while index < len(source) and source[index].isspace():
        index += 1
    if index >= len(source) or source[index] != "=":
        _parse_error("missing_TEXT_assignment")
    index += 1
    while index < len(source) and source[index].isspace():
        index += 1
    if index >= len(source) or source[index] != "'":
        _unsupported("TEXT_quote_style")
    index += 1
    end = source.find("'", index)
    if end == -1:
        _parse_error("unterminated_TEXT")
    text = _parse_text(source[index:end])
    remainder = source[end + 1:]
    assignments: list[MpAssignment] = []
    for line in remainder.splitlines():
        statement = line.strip()
        if not statement:
            continue
        match = _ASSIGNMENT.fullmatch(statement)
        if match is None:
            _parse_error("invalid_assignment")
        target, expression = match.groups()
        assignments.append(MpAssignment(
            target=MpFieldRef(kind="field", name=target),
            expression=_parse_expression(expression),
        ))
    if not assignments:
        _parse_error("missing_assignments")
    return MpSiemRule(text=text, assignments=tuple(assignments))


def parse_mp_rule(source: str) -> MpRuleParseResult:
    """Parse only the closed MP subset and return stable failures for invalid input."""
    try:
        rule = _parse_rule(source)
    except _ParseFailure as failure:
        return MpRuleParseResult(ok=False, errors=[failure.code])
    except ValidationError:
        return MpRuleParseResult(ok=False, errors=["mp_parse_error:invalid_structure"])
    return MpRuleParseResult(ok=True, rule=rule)


def _token_type(token: MpToken) -> str:
    if isinstance(token, MpSimpleToken):
        return _SIMPLE_TYPES[token.kind]
    if isinstance(token, MpUntilToken):
        return "String"
    return "KeyValue"


def _unique(errors: list[str]) -> list[str]:
    return list(dict.fromkeys(errors))


def validate_mp_rule(rule: MpSiemRule, taxonomy: TaxonomySnapshot) -> list[str]:
    """Validate static MP candidate invariants without emulating MP runtime behavior."""
    fields = {field.name: field for field in taxonomy.fields}
    errors: list[str] = []
    variables: dict[str, str] = {}
    owners: dict[str, str] = {}
    producers: set[str] = set()
    possibly_nonempty: set[str] = set()
    concrete: dict[str, object] = {}

    def register_target(name: str, owner: str, value_type: str, *, nonempty: bool) -> TaxonomyField | None:
        previous = owners.get(name)
        if previous is not None and previous != owner:
            errors.append(f"mp_duplicate_target:{name}")
        else:
            owners[name] = owner
        producers.add(name)
        if nonempty:
            possibly_nonempty.add(name)
        definition = fields.get(name)
        if definition is None:
            errors.append(f"unknown_taxonomy_field:{name}")
            return None
        if definition.automatic:
            errors.append(f"automatic_field_forbidden:{name}")
            return None
        if definition.field_type != value_type:
            errors.append(
                f"mp_capture_type_mismatch:{name}:expected={definition.field_type}:actual={value_type}",
            )
        return definition

    def register_capture(capture: MpTextCapture, owner: str) -> None:
        value_type = _token_type(capture.token)
        target = capture.target
        if target is None:
            if not isinstance(capture.token, MpSimpleToken) or capture.token.kind != "NUMBER":
                errors.append("mp_unsupported_construct:anonymous_non_NUMBER_token")
            return
        if isinstance(target, MpVariableRef):
            if target.name in variables:
                errors.append(f"mp_duplicate_variable:{target.name}")
            else:
                variables[target.name] = value_type
            return
        register_target(target.name, owner, value_type, nonempty=True)

    for part_index, part in enumerate(rule.text.parts):
        if isinstance(part, MpTextCapture):
            owner = f"capture:{part_index}"
            if isinstance(part.token, MpKeyValueToken) and part_index != len(rule.text.parts) - 1:
                target = part.target.name if part.target is not None else "anonymous"
                errors.append(f"mp_keyvalue_not_terminal:{target}")
            register_capture(part, owner)
        elif isinstance(part, MpStaticCapture):
            definition = register_target(
                part.target.name,
                f"static:{part_index}",
                "String",
                nonempty=part.value != "",
            )
            if definition is not None:
                concrete.setdefault(part.target.name, part.value)
        elif isinstance(part, MpTextChoice):
            owner = f"choice:{part_index}"
            for option in part.options:
                if not isinstance(option.target, MpFieldRef):
                    errors.append("mp_unsupported_construct:non_field_choice_alternative")
                    continue
                register_capture(option, owner)

    def validate_lookup(lookup: MpKeyLookup, target: str) -> None:
        variable_type = variables.get(lookup.variable.name)
        if variable_type is None:
            errors.append(f"mp_undefined_variable:{lookup.variable.name}")
        elif variable_type != "KeyValue":
            errors.append(
                f"mp_expression_type_mismatch:{target}:expected=KeyValue:variable={variable_type}",
            )

    for index, assignment in enumerate(rule.assignments):
        name = assignment.target.name
        expression = assignment.expression
        owner = f"assignment:{index}"
        previous = owners.get(name)
        if previous is not None and previous != owner:
            errors.append(f"mp_duplicate_target:{name}")
        owners[name] = owner
        producers.add(name)
        definition = fields.get(name)
        if definition is None:
            errors.append(f"unknown_taxonomy_field:{name}")
        elif definition.automatic:
            errors.append(f"automatic_field_forbidden:{name}")
        if isinstance(expression, MpStringLiteral):
            if expression.value:
                possibly_nonempty.add(name)
            if definition is not None and not definition.automatic:
                concrete.setdefault(name, expression.value)
            continue
        if isinstance(expression, MpKeyLookup):
            validate_lookup(expression, name)
            possibly_nonempty.add(name)
            if definition is not None and definition.field_type not in {"String", "DateTime"}:
                errors.append(
                    f"mp_expression_type_mismatch:{name}:expected={definition.field_type}:expression=key_lookup",
                )
            continue
        validate_lookup(expression.source, name)
        possibly_nonempty.add(name)
        if definition is not None and definition.field_type != "IPAddress":
            errors.append(
                f"mp_expression_type_mismatch:{name}:expected={definition.field_type}:expression=csv_index",
            )

    errors.extend(validate_event_values(concrete, taxonomy))
    for name in sorted(field.name for field in taxonomy.fields if field.required):
        if name not in producers or name not in possibly_nonempty:
            errors.append(f"missing_required_field:{name}")
    return _unique(errors)


def validate_mp_variant(variant: MpSiemRuleVariant, taxonomy: TaxonomySnapshot) -> list[str]:
    """Validate target/reference identity and static rule invariants, not import compatibility."""
    errors: list[str] = []
    if variant.target != taxonomy.taxonomy:
        errors.append(f"taxonomy_mismatch:expected={variant.target}:actual={taxonomy.taxonomy}")
    if variant.taxonomy_reference_hash != taxonomy.content_hash:
        errors.append(
            "mp_reference_hash_mismatch:"
            f"expected={variant.taxonomy_reference_hash}:actual={taxonomy.content_hash}",
        )
    errors.extend(validate_mp_rule(variant.rule, taxonomy))
    return _unique(errors)
