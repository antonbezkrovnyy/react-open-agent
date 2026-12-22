"""Assignment types mirror TYPE_DEFINITION in Saturn's value_normalizer."""

from .ast import AstArr, AstBlock, AstConst, AstExpr, AstFunc, AstIf, AstStatement, AstTerm, AstVar

FIELD_TYPES = {
    "src_port": "number",
    "dst_port": "number",
    "assigned_src_port": "number",
    "assigned_dst_port": "number",
    "src_geo_asn": "number",
    "dst_geo_asn": "number",
    "external_src_geo_asn": "number",
    "external_dst_geo_asn": "number",
    "duration": "number",
    "logon_type": "number",
    "object_num_value": "number",
    "count": "number",
    "count_bytes": "number",
    "count_bytes_in": "number",
    "count_bytes_out": "number",
    "count_packets": "number",
    "count_packets_in": "number",
    "count_packets_out": "number",
    "count_subevents": "number",
    "numfield1": "number",
    "numfield2": "number",
    "numfield3": "number",
    "numfield4": "number",
    "numfield5": "number",
    "bad_risk_score": "number",
    "bad_risk_score_raw": "number",
    "bad_triggered_rule_score_raw": "number",
    "bad_clustering_cluster_size": "number",
    "incident_aggregation_timeout": "number",
    "src_ip": "ipaddr",
    "dst_ip": "ipaddr",
    "assigned_src_ip": "ipaddr",
    "assigned_dst_ip": "ipaddr",
    "event_src_ip": "ipaddr",
    "nas_ip": "ipaddr",
    "external_src_ip": "ipaddr",
    "external_dst_ip": "ipaddr",
    "recv_ipv4": "ipaddr",
    "recv_ipv6": "ipaddr",
    "src_mac": "macaddr",
    "dst_mac": "macaddr",
    "event_src_mac": "macaddr",
    "external_src_mac": "macaddr",
    "external_dst_mac": "macaddr",
    "time": "datetime",
    "start_time": "datetime",
    "original_time": "datetime",
    "recv_time": "datetime",
    "bad_hack_tracker_is_hacker": "bool",
}


STRING_CALLS = {
    ("string", 1), ("lower", 1), ("upper", 1), ("strip", 3),
    ("substr", 3), ("join", 1), ("join", 2),
}


def field_type(name: str) -> str:
    return FIELD_TYPES.get(name.replace(".", "_"), "string")


def preserves_appendix_field_types(block: AstBlock) -> bool:
    """Saturn normalizes ordinary fields on entry. Typed writes preserve that
    guarantee unless some expression can replace the event (e.g. submessage).
    Only enable field copies when all executable parts of the block are known.
    """
    pending: list[object] = [block]
    while pending:
        node = pending.pop()
        match node:
            case AstBlock():
                pending.extend(node.chunks)
            case AstStatement():
                pending.append(node.expr)
            case AstIf():
                pending.extend((node.condition, node.body, node.else_branch))
                for branch in node.elif_branches or ():
                    pending.extend((branch.condition, branch.body))
            case AstExpr():
                pending.extend((node.lhs_node, node.rhs_node))
            case AstTerm():
                pending.append(node.node)
            case AstConst():
                pending.append(node.value)
                pending.extend(node.path)
            case AstFunc():
                signature = (node.name, len(node.args))
                if node.name != "coalesce" and signature != ("find_substr", 2) and signature not in STRING_CALLS:
                    return False
                pending.extend(node.args)
            case AstArr():
                pending.extend(node.items)
            case AstVar() | str() | int() | None:
                continue
            case _:
                return False
    return True


def _is_text_field_read(expr: AstExpr | AstTerm) -> bool:
    match expr:
        case AstTerm(unary_operators=[], node=AstConst(path=[], value=AstVar(id=name, is_local=False))):
            return not name.startswith("$") and field_type(name) in ("string", "ipaddr", "macaddr")
        case _:
            return False


def can_assign_directly(kind: str, expr: AstExpr | AstTerm, *, normalized_fields: bool = False) -> bool:
    """Whether this assignment can emit just the source expression."""
    if kind == "bool":
        return True
    if not isinstance(expr, AstTerm) or expr.unary_operators:
        return False
    if not isinstance(expr.node, AstConst) or expr.node.path:
        return False

    value = expr.node.value
    if value is None:
        return True
    if kind == "string" and normalized_fields and _is_text_field_read(expr):
        return True
    if isinstance(value, AstFunc):
        if kind == "string":
            if normalized_fields and value.name == "coalesce":
                return bool(value.args) and all(map(_is_text_field_read, value.args))
            return (value.name, len(value.args)) in STRING_CALLS
        if len(value.args) != 1:
            return False
        if kind == "ipaddr":
            return value.name in ("ipaddr", "ipv4", "ipv6")
        return value.name == kind
    if isinstance(value, str):
        # A VRL string template can evaluate to a non-string.
        return kind == "string" and "{{" not in value
    if type(value) is int:
        return kind == "number" and -(2**63) <= value < 2**63
    return False
