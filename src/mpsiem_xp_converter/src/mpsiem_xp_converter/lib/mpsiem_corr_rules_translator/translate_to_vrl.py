# The upstream unused curses.ascii import was removed: _curses is unavailable on Windows.
import re
import logging
import json
import re
import base64

from typing import List
from xml.etree.ElementInclude import include

from .ast import *
from .rule_groups import *

ASCII_SYMBOL_PATTERN = r"\"\\u[\d\w]{4}\""
REGEX_PATTERN = r'(\\+)([^\\])'


def __make_ident(body: str, ident: int) -> str:
    if ident <= 0:
        return body
    return '\n'.join(" " * ident + line for line in body.splitlines()) + "\n"


def __get_string_invariant(value: str) -> str:
    text = value
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("\\'", "'")
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1].replace('\\"', '"')
    return text


def __replace_unescaped_symbols(text, rule_id: str | None = None):
    def replacer(match):
        backslashes = match.group(1)
        unescaped_symbol = match.group(2)
        if len(backslashes) % 2 == 1:
            if unescaped_symbol == "v":
                logging.warning(msg=f" Rule: {rule_id}: wrong regex symbol used: \\v in constant: {match.group(0)}")
            return backslashes + "\\" + unescaped_symbol
        else:
            return match.group(0)

    return re.sub(REGEX_PATTERN, replacer, text)


def __translate_switch_case_value(ast: AstConst) -> str:
    value = ast.value
    if value is None:
        return "\"\""
    elif isinstance(value, bool):
        return "true" if value else "false"
    elif isinstance(value, int):
        return f"\"{str(value)}\""
    elif isinstance(value, str):
        return value.lower()
    else:
        raise BaseException(f"Unexpected AST Const node: {ast}")


def __translate_const(current_node: AstConst, rule_id: str | None = None) -> str:
    value = current_node.value
    if value is None:
        return "null"
    elif isinstance(value, bool):
        return "true" if value else "false"
    elif isinstance(value, int):
        return str(value)
    elif isinstance(value, str):
        text = __get_string_invariant(value)

        if re.fullmatch(ASCII_SYMBOL_PATTERN, value):
            if text == "\\u0000":
                return "\"\\0\""
            if text == "\\u0009":
                return "\"\\t\""
            if text == "\\u000D":
                return "\"\\r\""
            return f"decode_base64!(\"{base64.b64encode(text.encode('utf-8')).decode('ascii')}\")"

        # text = str(eval(value))  <-- does not work due to \v usage in regex
        if re.search(REGEX_PATTERN, text):
            text = __replace_unescaped_symbols(text, rule_id=rule_id)
        return '"' + text.replace('"', '\\"') + '"'
    else:
        raise BaseException(f"Unexpected AST Const node: {current_node}")


def __translate_ast_id(current_node: AstId) -> str:
    return f'."{current_node.name.replace(".", "_")}"'


def __translate_ast_table_column(current_node: AstTableColumn) -> str:
    return f"row.\"{str(current_node.name)}\""


def __translate_ast_table_func(current_node: AstTableFunc, rule_id: str | None = None) -> str:
    return f"(mp_table_search(\"{current_node.table_name}\") -> |index, row| {{ {translate_to_vrl(current_node.args[0], rule_id=rule_id)} }})"


def __translate_ast_func(ast: AstFunc, path: List[str] = [], rule_id: str | None = None) -> str:
    func_name_str = f"mp_{ast.name}"
    func_args = list(map(lambda part: translate_to_vrl(part, rule_id=rule_id), ast.args))
    func_str = ""
    if func_name_str == "mp_coalesce":
        func_str = f"{func_name_str}([{', '.join(func_args)}])"
    elif func_name_str == "mp_submessage":
        func_str = f". = {func_name_str}({', '.join(func_args)}, .)"
    else:
        if func_name_str == "mp_regex" and len(func_args) == 2:
            logging.warning(msg=f" Rule: {rule_id} wrong regex arguments usage (only 2 args): {func_args}")
        func_str = f"{func_name_str}({', '.join(func_args)})"

    if len(path) == 0:
        return func_str
    else:
        return f"get!({func_str}, [{', '.join(path)}])"


def __translate_ast_array(current_node: AstArray, path: List[str] = [], rule_id: str | None = None) -> str:
    arr_parts = ",".join(map(lambda part: translate_to_vrl(part, rule_id=rule_id), current_node.items))
    arr_str = f"[{arr_parts}]"
    if len(path) == 0:
        return arr_str
    else:
        return f"get!({arr_str}, [{', '.join(path)}])"


def __translate_ast_term(current_node: AstTerm, rule_id: str | None = None) -> str:
    term_str = translate_to_vrl(current_node.node, rule_id=rule_id)
    if current_node.is_escaped:
        term_str = f"({term_str})"
    if current_node.is_negative:
        term_str = f"mp_uminus({term_str})"
    if current_node.is_negative_logical:
        term_str = f"mp_not({term_str})"
    return term_str


def __translate_ast_expr(current_node: AstExpr, rule_id: str | None = None) -> str:
    lhs_str = translate_to_vrl(current_node.lhs_node, rule_id=rule_id)
    rhs_str = translate_to_vrl(current_node.rhs_node, rule_id=rule_id)
    expr_str = None
    if current_node.op == AstExprCompareOp.EQ:
        expr_str = f"mp_eq({lhs_str}, {rhs_str})"
    elif current_node.op == AstExprCompareOp.NE:
        expr_str = f"mp_ne({lhs_str}, {rhs_str})"
    elif current_node.op == AstExprCompareOp.GT:
        expr_str = f"mp_gt({lhs_str}, {rhs_str})"
    elif current_node.op == AstExprCompareOp.GE:
        expr_str = f"mp_ge({lhs_str}, {rhs_str})"
    elif current_node.op == AstExprCompareOp.LT:
        expr_str = f"mp_lt({lhs_str}, {rhs_str})"
    elif current_node.op == AstExprCompareOp.LE:
        expr_str = f"mp_le({lhs_str}, {rhs_str})"
    elif current_node.op == AstExprConditionOp.AND:
        expr_str = f"mp_and({lhs_str}, {rhs_str})"
    elif current_node.op == AstExprConditionOp.OR:
        expr_str = f"mp_or({lhs_str}, {rhs_str})"
    elif current_node.op == AstExprMathOp.PLUS:
        expr_str = f"mp_add({lhs_str}, {rhs_str})"
    elif current_node.op == AstExprMathOp.MINUS:
        expr_str = f"mp_sub({lhs_str}, {rhs_str})"
    elif current_node.op == AstExprMathOp.TIMES:
        expr_str = f"mp_mul({lhs_str}, {rhs_str})"
    else:
        raise BaseException(f"Unexpected operator node: {current_node.op}")

    if current_node.is_escaped:
        expr_str = f"({expr_str})"
    if current_node.is_negative:
        expr_str = f"mp_uminus({expr_str})"
    if current_node.is_negative_logical:
        expr_str = f"mp_not({expr_str})"

    return expr_str


def __translate_rule_group(current_node: RuleGroup, ident: int) -> str:
    body = ""
    if isinstance(current_node.rules, RuleGroups):
        body += translate_to_vrl(current_node.rules)
    elif isinstance(current_node.rules, list):
        # no rules in list => all statements are False in current switch-case
        if len(current_node.rules) == 0:
            body += "null\n"

        # the only rule with True => all statements will be true in current switch-case
        elif len(current_node.rules) == 1 and isinstance(current_node.rules[0], AstTerm) \
                and isinstance(current_node.rules[0].node, AstConst) and isinstance(current_node.rules[0].node.value, bool) \
                and current_node.rules[0].node.value:
            # main (first) rule of the group
            rule_id = current_node.rules[0].id
            body += f"return \"{rule_id}\";\n"
            # skipped rules for that group (that also would match that pattern)
            skipped_rules = list(filter(lambda r: r.id != rule_id, current_node.skipped))
            if len(skipped_rules) > 0:
                body += "# skipped: " + ", ".join(map(lambda r: str(r.id), skipped_rules)) + "\n"

        # different rules are applied
        else:
            for rule in current_node.rules:
                body += f"if (mp_bool({translate_to_vrl(rule, rule_id=rule.id)}))" + " {\n"
                body += f"  return \"{rule.id}\";\n"
                body += "}\n"

    return __make_ident(body, ident)


def __translate_rule_groups(current_node: RuleGroups, ident) -> str:
    rule_empty_group = None
    rule_groups_with_value = []

    # empty rule_group_list => all statements are False in current switch-case for current current_node.ast_id
    if len(current_node.rule_group_list) == 0:
        return f"null  # due to {current_node.ast_id.name}\n"

    # define groups with value and 'empty group'
    for rule_group in current_node.rule_group_list:
        if rule_group.value is None:
            rule_empty_group = rule_group
        else:
            rule_groups_with_value.append(rule_group)

    # temp variable for switch-case statement
    temp_var_name = f"vrl_tmp_{current_node.ast_id.name.replace('.', '_')}"

    body = ""
    is_first = True
    # building switch-case options with values
    if len(rule_groups_with_value) > 0:
        for rule_group in rule_groups_with_value:
            if is_first:
                body += f"if ({temp_var_name} = downcase(to_string!({translate_to_vrl(current_node.ast_id, 0)})); {temp_var_name} == {__translate_switch_case_value(rule_group.value)}) {{\n"
                is_first = False
            else:
                body += f"}} else if ({temp_var_name} == {__translate_switch_case_value(rule_group.value)}) {{\n"

            body += translate_to_vrl(rule_group, 2)

        body += "}\n"

    if rule_empty_group is not None:
        body += translate_to_vrl(rule_empty_group)

    body += ""

    return __make_ident(body, ident)


def translate_to_vrl(current_node, identation: int = 0, rule_id: str | None = None) -> str:
    if isinstance(current_node, AstConst):
        return __translate_const(current_node, rule_id=rule_id)
    elif isinstance(current_node, AstId):
        return __translate_ast_id(current_node)
    elif isinstance(current_node, AstTableColumn):
        return __translate_ast_table_column(current_node)
    elif isinstance(current_node, AstTableFunc):
        return __translate_ast_table_func(current_node, rule_id=rule_id)
    elif isinstance(current_node, AstFunc):
        return __translate_ast_func(current_node, rule_id=rule_id)
    elif isinstance(current_node, AstArray):
        return __translate_ast_array(current_node, rule_id=rule_id)
    elif isinstance(current_node, AstTerm):
        return __translate_ast_term(current_node, rule_id=rule_id)
    elif isinstance(current_node, AstExpr):
        return __translate_ast_expr(current_node, rule_id=rule_id)
    elif isinstance(current_node, RuleGroup):
        return __translate_rule_group(current_node, identation)
    elif isinstance(current_node, RuleGroups):
        return __translate_rule_groups(current_node, identation)
    else:
        raise BaseException(f"Unexpected AST node: {current_node}")
