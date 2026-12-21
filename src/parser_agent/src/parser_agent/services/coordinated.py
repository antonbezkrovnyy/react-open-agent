"""Deterministic coordinated-payload checks against an actual parser release."""
import ipaddress
import re

from parser_agent.domain.models import CoordinatedExtractionPayload, ParserDefinition, RegistrySnapshot
from parser_agent.engine import execute_parser


def _capture_name(path: str) -> str:
    """Map a neutral flattened path to the parser's flat capture namespace."""
    return path.partition(".")[2]


def _mismatch(reason: str, **details) -> dict:
    return {
        "ok": False,
        "error": "coordinated_parser_scope_mismatch",
        "message": f"coordinated_parser_scope_mismatch:{reason}",
        "details": {"reason": reason, **details},
    }


def _matches_format(value: str, format_name: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        address = None
    if format_name == "ipv4":
        return address is not None and address.version == 4
    if format_name == "ipv6":
        return address is not None and address.version == 6
    return (
        re.fullmatch(r"[A-Za-z0-9_.-]+", value) is not None
        and re.search(r"[A-Za-z]", value) is not None
        and address is None
    )


def validate_coordinated_parser_scope(
    payload: CoordinatedExtractionPayload,
    snapshot: RegistrySnapshot,
    parser: ParserDefinition,
    raw: str,
) -> dict:
    """Check flattened captures and applicability produced by a real parser execution.

    This is a coordinated-only submit gate. It does not change parser selection, verdict
    derivation, draft publication, or the ordinary case protocol.
    """
    result = execute_parser(snapshot, parser, raw)
    if not result["ok"]:
        return _mismatch(f"execution:{result['error']}", failed_layer=result.get("failed_layer"))
    captures = result["captures"]
    for capture in payload.captures:
        name = _capture_name(capture.path)
        value = captures.get(name)
        if capture.required and (name not in captures or value is None or value == ""):
            return _mismatch(f"missing_capture:{capture.path}", capture=capture.path)
        if name in captures and value is not None and not isinstance(value, str):
            return _mismatch(f"capture_type:{capture.path}", capture=capture.path)

    required_by_field = {field.name: field.required for field in parser.record_schema}
    for capture in payload.captures:
        name = _capture_name(capture.path)
        if name in required_by_field and capture.required != required_by_field[name]:
            return _mismatch(
                f"capture_required:{capture.path}",
                capture=capture.path,
                expected=required_by_field[name],
                actual=capture.required,
            )

    body = payload.body
    static_expected = {
        "cef_version": str(body.cef_version),
        "device_vendor": body.device_vendor,
        "device_product": body.device_product,
        "signature_id": body.signature_id,
        "name": body.name,
    }
    for name, expected in static_expected.items():
        actual = captures.get(name)
        if actual != expected:
            return _mismatch(f"static:{name}", capture=name, expected=expected, actual=actual)

    for condition in payload.applicability:
        name = _capture_name(condition.capture)
        actual = captures.get(name)
        if actual != condition.equals:
            return _mismatch(
                f"applicability:{condition.capture}",
                capture=condition.capture,
                expected=condition.equals,
                actual=actual,
            )

    checked_envelopes = set()
    for alternative in payload.envelope.alternatives:
        if alternative.capture in checked_envelopes:
            continue
        checked_envelopes.add(alternative.capture)
        name = _capture_name(alternative.capture)
        value = captures.get(name)
        alternatives = [item for item in payload.envelope.alternatives if item.capture == alternative.capture]
        if not isinstance(value, str) or not any(_matches_format(value, item.format) for item in alternatives):
            return _mismatch(f"envelope:{alternative.capture}", capture=alternative.capture)

    return {"ok": True}
