
from .ast import *


def __div_func(_, arguments):
    if len(arguments) != 2:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None
        elif argument.ast_type not in [AstType.ANY, AstType.NUMBER]:
            return None

    return AstExpr(arguments[0], arguments[1], AstMathOp.DIVIDE)


def __mod_func(_, arguments):
    if len(arguments) != 2:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None
        elif argument.ast_type not in [AstType.ANY, AstType.NUMBER]:
            return None

    return AstExpr(arguments[0], arguments[1], AstMathOp.MOD)


def __datetime_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    if arguments[0].ast_type == AstType.DATETIME:
        return arguments[0]
    if arguments[0].ast_type not in (AstType.ANY, AstType.STRING):
        return None

    return AstFunc(AstFunctionMapper.Datetime, arguments, AstType.DATETIME)


def __datetime_to_number_converter_func(name, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    if arguments[0].ast_type not in (AstType.ANY, AstType.DATETIME):
        return None

    func_name = None
    if name == "datetime_to_epoch":
        func_name = AstFunctionMapper.DatetimeToEpoch
    elif name == "datetime_to_epoch_ms":
        func_name = AstFunctionMapper.DatetimeToEpochMs
    elif name == "datetime_to_win_ticks":
        func_name = AstFunctionMapper.DatetimeToWinTicks
    else:
        return None

    return AstFunc(func_name, arguments, AstType.NUMBER)


def __duration_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    if arguments[0].ast_type == AstType.NUMBER:
        return arguments[0]
    if arguments[0].ast_type not in (AstType.ANY, AstType.STRING):
        return None

    return AstFunc(AstFunctionMapper.Duration, arguments, AstType.ANY)


def __match_func(_, arguments):
    if len(arguments) != 2:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None
        elif argument.ast_type not in (AstType.ANY, AstType.STRING, AstType.NULL):
            return None

    return AstFunc(AstFunctionMapper.Match, arguments, AstType.ANY)


def __number_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    if arguments[0].ast_type == AstType.NUMBER:
        return arguments[0]
    if arguments[0].ast_type not in (AstType.ANY, AstType.STRING):
        return None

    return AstFunc(AstFunctionMapper.Number, arguments, AstType.ANY)


def __regex_func(_, arguments):
    if len(arguments) != 3:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None
        if argument.ast_type == AstType.NULL:
            return argument

    if arguments[0].ast_type not in (AstType.ANY, AstType.STRING):
        return None
    if arguments[1].ast_type not in (AstType.ANY, AstType.STRING):
        return None
    if arguments[2].ast_type not in (AstType.ANY, AstType.NUMBER):
        return None

    return AstFunc(AstFunctionMapper.Regex, arguments, AstType.ANY)


def __lower_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    if arguments[0].ast_type not in (AstType.ANY, AstType.STRING, AstType.NULL):
        return None

    return AstFunc(AstFunctionMapper.Lower, arguments, AstType.STRING)


def __upper_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    if arguments[0].ast_type not in (AstType.ANY, AstType.STRING):
        return None

    return AstFunc(AstFunctionMapper.Upper, arguments, AstType.STRING)


def __substr_func(_, arguments):
    if len(arguments) != 3:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    if arguments[0].ast_type not in (AstType.ANY, AstType.STRING):
        return None
    if arguments[1].ast_type not in (AstType.ANY, AstType.NUMBER):
        return None
    if arguments[2].ast_type not in (AstType.ANY, AstType.NUMBER):
        return None

    return AstFunc(AstFunctionMapper.Substr, arguments, AstType.STRING)


def __strip_func(_, arguments):
    if len(arguments) != 3:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None
        if argument not in (AstType.ANY, AstType.STRING, AstType.NULL):
            return None

    if arguments[0].ast_type in (AstType.ANY, AstType.NULL):
        return None

    return AstFunc(AstFunctionMapper.Strip, arguments, AstType.STRING)


def __string_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    if arguments[0].ast_type == AstType.STRING:
        return arguments[0]

    return AstFunc(AstFunctionMapper.String, arguments, AstType.STRING)


def __length_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    return AstFunc(AstFunctionMapper.Length, arguments, AstType.ANY)


def __find_substr_func(_, arguments):
    if len(arguments) != 2:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None
        elif argument.ast_type not in (AstType.ANY, AstType.STRING):
            return None

    return AstFunc(AstFunctionMapper.FindSubstr, arguments, AstType.ANY)


def __in_list_func(_, arguments):
    if len(arguments) != 2:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    if arguments[0].ast_type not in (AstType.ANY, AstType.ARRAY):
        return None

    return AstFunc(AstFunctionMapper.InList, arguments, AstType.BOOLEAN)


def __join_func(_, arguments):
    if len(arguments) != 2:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    if arguments[0].ast_type not in (AstType.ANY, AstType.ARRAY, AstType.NULL):
        return None

    return AstFunc(AstFunctionMapper.Join, arguments, AstType.STRING)


def __ipv4_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    return AstFunc(AstFunctionMapper.IPV4, arguments, AstType.ANY)


def __ipv6_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    return AstFunc(AstFunctionMapper.IPV6, arguments, AstType.ANY)


def __macaddr_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    return AstFunc(AstFunctionMapper.Macaddr, arguments, AstType.ANY)


def __bool_func(_, arguments):
    if len(arguments) != 1:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    return AstFunc(AstFunctionMapper.Bool, arguments, AstType.ANY)


def __in_subnet_func(_, arguments):
    if len(arguments) != 2:
        return None

    for argument in arguments:
        if not isinstance(argument, AST_TYPED_CLASSES):
            return None

    return AstFunc(AstFunctionMapper.InSubnet, arguments, AstType.ANY)

# NOTE: You can read about MPSIEM language in "ptmpsiem7.3_developguide_ru.pdf" (stored in "docs" folder)
# NOTE: You need add all functions to Ruby and VRL language implementation


_FUNCTION_MAPPER = {
    # Math functions
    "div": __div_func,
    "mod": __mod_func,

    # Datetime functions (Chapter 4.4)
    "datetime": __datetime_func,
    "datetime_to_epoch": __datetime_to_number_converter_func,
    "datetime_to_epoch_ms": __datetime_to_number_converter_func,
    "datetime_to_win_ticks": __datetime_to_number_converter_func,
    "duration": __duration_func,
    "epoch_to_datetime": None,
    "epoch_ms_to_datetime": None,
    "hour": None,
    "minute": None,
    "second": None,
    "timezone": None,
    "win_ticks_to_datetime": None,
    "year": None,
    "month": None,
    "day": None,

    # Type conversion functions (Chapter 4.5)
    "bool": __bool_func,
    "buffer_from_base64": None,
    "decode": None,
    "ipv4": __ipv4_func,
    "maybe_ipv4": __ipv4_func,
    "ipv6": __ipv6_func,
    "maybe_ipv6": __ipv6_func,
    "join": __join_func,
    "macadr": __macaddr_func,
    "maybe_macaddr": __macaddr_func,
    "number": __number_func,
    "maybe_number": __number_func,
    "number8": __number_func,  # TODO Need test because used __number_func
    "maybe_number8": __number_func,  # TODO Need test because used __number_func
    "number16": __number_func,  # TODO Need test because used __number_func
    "maybe_number16": __number_func,  # TODO Need test because used __number_func
    "string": __string_func,

    # String functions (Chapter 4.6)
    "csv": None,
    "find_substr": __find_substr_func,
    "keyvalue": None,
    "length": __length_func,
    "lower": __lower_func,
    "match": __match_func,
    "regex": __regex_func,
    "replace": None,  # TODO Need Implementation
    "rot13": None,
    "strip": __strip_func,
    "substr": __substr_func,
    "upper": __upper_func,

    # Workning with Array functions (Chapter 4.7)
    "append": None,
    "in_list": __in_list_func,
    "is_list": None,
    "remove": None,

    # Other functions (please see in documentation this list below is not full)
    "in_subnet": __in_subnet_func,
    "coalesce": None,
    "select_query_first": None,
    "exec_query": None,
}

_ID_MAPPER = {
    "correlation_name": lambda value: AstConst(AstType.NULL),
    "timestamp": lambda value: AstConstID(AstType.DATETIME, value),
    "event.type": lambda value: AstConstID(AstType.STRING, value),
    "action.id": lambda value: AstConstID(AstType.STRING, value),
    "action.name": lambda value: AstConstID(AstType.STRING, value),
    "key": lambda value: AstConstID(AstType.STRING, value),
    "msgid": lambda value: AstConstID(AstType.STRING, value),
    "id": lambda value: AstConstID(AstType.STRING, value),
    "category.generic": lambda value: AstConstID(AstType.STRING, value),
    "category.high": lambda value: AstConstID(AstType.STRING, value),
    "category.low": lambda value: AstConstID(AstType.STRING, value),
    "assigned_src_host": lambda value: AstConstID(AstType.STRING, value),
    "assigned_src_ip": lambda value: AstFunc(AstFunctionMapper.IPAddress, [AstConstID(AstType.STRING, value)], AstType.IP_ADDRESS),
    "assigned_src_port": lambda value: AstConstID(AstType.NUMBER, value),
    "src.fqdn": lambda value: AstConstID(AstType.STRING, value),
    "src.geo.asn": lambda value: AstConstID(AstType.NUMBER, value),
    "src.geo.city": lambda value: AstConstID(AstType.STRING, value),
    "src.geo.country": lambda value: AstConstID(AstType.STRING, value),
    "src.geo.org": lambda value: AstConstID(AstType.STRING, value),
    "src.host": lambda value: AstConstID(AstType.STRING, value),
    "src.hostname": lambda value: AstConstID(AstType.STRING, value),
    "src.ip": lambda value: AstFunc(AstFunctionMapper.IPAddress, [AstConstID(AstType.STRING, value)], AstType.IP_ADDRESS),
    "src.mac": lambda value: AstFunc(AstFunctionMapper.MACAddress, [AstConstID(AstType.STRING, value)], AstType.MAC_ADDRESS),
    "src.port": lambda value: AstConstID(AstType.NUMBER, value),
    "event_src.category": lambda value: AstConstID(AstType.STRING, value),
    "event_src.fqdn": lambda value: AstConstID(AstType.STRING, value),
    "event_src.host": lambda value: AstConstID(AstType.STRING, value),
    "event_src.hostname": lambda value: AstConstID(AstType.STRING, value),
    "event_src.id": lambda value: AstConstID(AstType.STRING, value),
    "event_src.ip": lambda value: AstFunc(AstFunctionMapper.IPAddress, [AstConstID(AstType.STRING, value)], AstType.IP_ADDRESS),
    "event_src.rule": lambda value: AstConstID(AstType.STRING, value),
    "event_src.subsys": lambda value: AstConstID(AstType.STRING, value),
    "event_src.title": lambda value: AstConstID(AstType.STRING, value),
    "event_src.vendor": lambda value: AstConstID(AstType.STRING, value),
    "assigned_dst_host": lambda value: AstConstID(AstType.STRING, value),
    "assigned_dst_ip": lambda value: AstFunc(AstFunctionMapper.IPAddress, [AstConstID(AstType.STRING, value)], AstType.IP_ADDRESS),
    "assigned_dst_port": lambda value: AstConstID(AstType.NUMBER, value),
    "dst.asset": lambda value: AstConstID(AstType.UUID, value),
    "dst.fqdn": lambda value: AstConstID(AstType.STRING, value),
    "dst.geo.asn": lambda value: AstConstID(AstType.NUMBER, value),
    "dst.geo.city": lambda value: AstConstID(AstType.STRING, value),
    "dst.geo.country": lambda value: AstConstID(AstType.STRING, value),
    "dst.geo.org": lambda value: AstConstID(AstType.STRING, value),
    "dst.host": lambda value: AstConstID(AstType.STRING, value),
    "dst.hostname": lambda value: AstConstID(AstType.STRING, value),
    "dst.ip": lambda value: AstFunc(AstFunctionMapper.IPAddress, [AstConstID(AstType.STRING, value)], AstType.IP_ADDRESS),
    "dst.mac": lambda value: AstFunc(AstFunctionMapper.MACAddress, [AstConstID(AstType.STRING, value)], AstType.MAC_ADDRESS),
    "dst.port": lambda value: AstConstID(AstType.NUMBER, value),
    "action": lambda value: AstConstID(AstType.STRING, value),
    "chain_id": lambda value: AstConstID(AstType.STRING, value),
    "direction": lambda value: AstConstID(AstType.STRING, value),
    "duration": lambda value: AstConstID(AstType.NUMBER, value),
    "importance": lambda value: AstConstID(AstType.STRING, value),
    "logon_auth_method": lambda value: AstConstID(AstType.STRING, value),
    "logon_service": lambda value: AstConstID(AstType.STRING, value),
    "logon_type": lambda value: AstConstID(AstType.NUMBER, value),
    "protocol": lambda value: AstConstID(AstType.STRING, value),
    "protocol.layer7": lambda value: AstConstID(AstType.STRING, value),
    "reason": lambda value: AstConstID(AstType.STRING, value),
    "start_time": lambda value: AstConstID(AstType.DATETIME, value),
    "status": lambda value: AstConstID(AstType.STRING, value),
    "subject": lambda value: AstConstID(AstType.STRING, value),
    "subject.account.contact": lambda value: AstConstID(AstType.STRING, value),
    "subject.account.dn": lambda value: AstConstID(AstType.STRING, value),
    "subject.account.domain": lambda value: AstConstID(AstType.STRING, value),
    "subject.account.fullname": lambda value: AstConstID(AstType.STRING, value),
    "subject.account.group": lambda value: AstConstID(AstType.STRING, value),
    "subject.account.id": lambda value: AstConstID(AstType.STRING, value),
    "subject.account.name": lambda value: AstConstID(AstType.STRING, value),
    "subject.account.privileges": lambda value: AstConstID(AstType.STRING, value),
    "subject.account.session_id": lambda value: AstConstID(AstType.STRING, value),
    "subject.domain": lambda value: AstConstID(AstType.STRING, value),
    "subject.group": lambda value: AstConstID(AstType.STRING, value),
    "subject.id": lambda value: AstConstID(AstType.STRING, value),
    "subject.name": lambda value: AstConstID(AstType.STRING, value),
    "subject.privileges": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.cmdline": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.cwd": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.fullpath": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.guid": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.hash": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.id": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.meta": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.name": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.original_name": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.parent.cmdline": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.parent.fullpath": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.parent.guid": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.parent.hash": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.parent.id": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.parent.name": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.parent.path": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.path": lambda value: AstConstID(AstType.STRING, value),
    "subject.process.version": lambda value: AstConstID(AstType.STRING, value),
    "subject.state": lambda value: AstConstID(AstType.STRING, value),
    "subject.type": lambda value: AstConstID(AstType.STRING, value),
    "subject.version": lambda value: AstConstID(AstType.STRING, value),
    "object": lambda value: AstConstID(AstType.STRING, value),
    "object.account.contact": lambda value: AstConstID(AstType.STRING, value),
    "object.account.dn": lambda value: AstConstID(AstType.STRING, value),
    "object.account.domain": lambda value: AstConstID(AstType.STRING, value),
    "object.account.fullname": lambda value: AstConstID(AstType.STRING, value),
    "object.account.group": lambda value: AstConstID(AstType.STRING, value),
    "object.account.id": lambda value: AstConstID(AstType.STRING, value),
    "object.account.name": lambda value: AstConstID(AstType.STRING, value),
    "object.account.privileges": lambda value: AstConstID(AstType.STRING, value),
    "object.account.session_id": lambda value: AstConstID(AstType.STRING, value),
    "object.domain": lambda value: AstConstID(AstType.STRING, value),
    "object.fullpath": lambda value: AstConstID(AstType.STRING, value),
    "object.group": lambda value: AstConstID(AstType.STRING, value),
    "object.hash": lambda value: AstConstID(AstType.STRING, value),
    "object.id": lambda value: AstConstID(AstType.STRING, value),
    "object.name": lambda value: AstConstID(AstType.STRING, value),
    "object.new_value": lambda value: AstConstID(AstType.STRING, value),
    "object.num_value": lambda value: AstConstID(AstType.NUMBER, value),
    "object.path": lambda value: AstConstID(AstType.STRING, value),
    "object.process.cmdline": lambda value: AstConstID(AstType.STRING, value),
    "object.process.cwd": lambda value: AstConstID(AstType.STRING, value),
    "object.process.fullpath": lambda value: AstConstID(AstType.STRING, value),
    "object.process.guid": lambda value: AstConstID(AstType.STRING, value),
    "object.process.hash": lambda value: AstConstID(AstType.STRING, value),
    "object.process.id": lambda value: AstConstID(AstType.STRING, value),
    "object.process.meta": lambda value: AstConstID(AstType.STRING, value),
    "object.process.name": lambda value: AstConstID(AstType.STRING, value),
    "object.process.original_name": lambda value: AstConstID(AstType.STRING, value),
    "object.process.parent.cmdline": lambda value: AstConstID(AstType.STRING, value),
    "object.process.parent.fullpath": lambda value: AstConstID(AstType.STRING, value),
    "object.process.parent.guid": lambda value: AstConstID(AstType.STRING, value),
    "object.process.parent.hash": lambda value: AstConstID(AstType.STRING, value),
    "object.process.parent.id": lambda value: AstConstID(AstType.STRING, value),
    "object.process.parent.name": lambda value: AstConstID(AstType.STRING, value),
    "object.process.parent.path": lambda value: AstConstID(AstType.STRING, value),
    "object.process.path": lambda value: AstConstID(AstType.STRING, value),
    "object.process.version": lambda value: AstConstID(AstType.STRING, value),
    "object.property": lambda value: AstConstID(AstType.STRING, value),
    "object.query": lambda value: AstConstID(AstType.STRING, value),
    "object.state": lambda value: AstConstID(AstType.STRING, value),
    "object.storage.fullpath": lambda value: AstConstID(AstType.STRING, value),
    "object.storage.id": lambda value: AstConstID(AstType.STRING, value),
    "object.storage.name": lambda value: AstConstID(AstType.STRING, value),
    "object.storage.path": lambda value: AstConstID(AstType.STRING, value),
    "object.type": lambda value: AstConstID(AstType.STRING, value),
    "object.value": lambda value: AstConstID(AstType.STRING, value),
    "object.vendor": lambda value: AstConstID(AstType.STRING, value),
    "object.version": lambda value: AstConstID(AstType.STRING, value),
    "recv_host": lambda value: AstConstID(AstType.STRING, value),
    "recv_ipv4": lambda value: AstFunc(AstFunctionMapper.IPAddress, [AstConstID(AstType.STRING, value)], AstType.IP_ADDRESS),
    "recv_ipv6": lambda value: AstFunc(AstFunctionMapper.IPAddress, [AstConstID(AstType.STRING, value)], AstType.IP_ADDRESS),
    "recv_time": lambda value: AstConstID(AstType.DATETIME, value),
    "count": lambda value: AstConstID(AstType.NUMBER, value),
    "count.bytes": lambda value: AstConstID(AstType.NUMBER, value),
    "count.bytes_in": lambda value: AstConstID(AstType.NUMBER, value),
    "count.bytes_out": lambda value: AstConstID(AstType.NUMBER, value),
    "count.packets": lambda value: AstConstID(AstType.NUMBER, value),
    "count.packets_in": lambda value: AstConstID(AstType.NUMBER, value),
    "count.packets_out": lambda value: AstConstID(AstType.NUMBER, value),
    "datafield1": lambda value: AstConstID(AstType.STRING, value),
    "datafield2": lambda value: AstConstID(AstType.STRING, value),
    "datafield3": lambda value: AstConstID(AstType.STRING, value),
    "datafield4": lambda value: AstConstID(AstType.STRING, value),
    "datafield5": lambda value: AstConstID(AstType.STRING, value),
    "datafield6": lambda value: AstConstID(AstType.STRING, value),
    "datafield7": lambda value: AstConstID(AstType.STRING, value),
    "datafield8": lambda value: AstConstID(AstType.STRING, value),
    "datafield9": lambda value: AstConstID(AstType.STRING, value),
    "datafield10": lambda value: AstConstID(AstType.STRING, value),
    "external_link": lambda value: AstConstID(AstType.STRING, value),
    "interface": lambda value: AstConstID(AstType.STRING, value),
    "nas_fqdn": lambda value: AstConstID(AstType.STRING, value),
    "numfield1": lambda value: AstConstID(AstType.NUMBER, value),
    "numfield2": lambda value: AstConstID(AstType.NUMBER, value),
    "numfield3": lambda value: AstConstID(AstType.NUMBER, value),
    "numfield4": lambda value: AstConstID(AstType.NUMBER, value),
    "numfield5": lambda value: AstConstID(AstType.NUMBER, value),
    "nas_ip": lambda value: AstFunc(AstFunctionMapper.IPAddress, [AstConstID(AstType.STRING, value)], AstType.IP_ADDRESS),
    "tcp_flag": lambda value: AstConstID(AstType.STRING, value),
}

_COMPARE_OP_MAPPER = {
    "==": AstCompareOp.EQ,
    "!=": AstCompareOp.NE,
    ">": AstCompareOp.GT,
    ">=": AstCompareOp.GE,
    "<": AstCompareOp.LT,
    "<=": AstCompareOp.LE,
}


def map_function_to_ast(name, arguments):
    mapper = _FUNCTION_MAPPER.get(name)
    if mapper is None:
        return None

    return mapper(name, arguments)


def map_id_to_ast(id):
    mapper = _ID_MAPPER.get(id)
    if mapper is None:
        return None

    return mapper(id)


def map_compare_op_to_ast(compare_op):
    return _COMPARE_OP_MAPPER[compare_op]
