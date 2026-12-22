import re
import json
from typing import Any, List

from .ast import *
from .rule_groups import *
from ...models import TableInput


# escape characters
# if_not_escaped = true  => escape, only if the character is not escaped
# if_not_escaped = false => escape anyway


def __escape_characters(text: str, characters: list[str], if_not_escaped: bool) -> str:
    characters_to_escape_re = r"(" + r"|".join(map(lambda value: re.escape(value), characters)) + r")"
    if if_not_escaped:
        characters_to_escape_re = r"(?<!\\)" + characters_to_escape_re
    return re.sub(characters_to_escape_re, r"\\\1", text)


def __check_node_is_string_value(node) -> bool:
    if isinstance(node, AstTerm) and isinstance(node.node, AstConst) and isinstance(node.node.value, str):
        return True

    return False


def __translate_const(current_node: AstConst) -> str:
    value = current_node.value
    if value is None:
        return "nil"
    elif isinstance(value, bool):
        return "true" if value else "false"
    elif isinstance(value, int):
        return str(value)
    elif isinstance(value, str):
        return value
    else:
        raise BaseException(f"Unexpected AST node: {current_node}")


def __translate_ast_id(current_node: AstId) -> str:
    normalized_id_str = str(current_node.name).replace(".", "_")
    return f"event.get('{normalized_id_str}')"


def __translate_ast_table_column(current_node: AstTableColumn) -> str:
    return f"r[:{str(current_node.name)}]"


def __translate_ast_table_func(current_node: AstTableFunc) -> str:
    code = f"(@tables.search(\"{current_node.table_name}\") {{ |r| {translate_to_ruby(current_node.args[0])} }})"
    return code


def __translate_ast_func(current_node: AstFunc) -> str:
    name = current_node.name
    arg_list = [translate_to_ruby(arg) for arg in current_node.args]
    if name == "regex" and len(arg_list) == 3 and __check_node_is_string_value(current_node.args[1]):
        if arg_list[1] == "\"*\"":
            arg_list[1] = "'.*'"
        else:
            # make a single-quoted string + escape quote iteself
            if arg_list[1][0] == '"' and arg_list[1][-1] == '"':
                arg_list[1] = "'" + __escape_characters(arg_list[1][1:-1], ["'"], True) + "'"
    elif name == "match" and len(arg_list) == 2 and __check_node_is_string_value(current_node.args[1]):
        if arg_list[1][0] == '"' and arg_list[1][-1] == '"':
            arg_list[1] = "'" + __escape_characters(arg_list[1][1:-1], ["'"], True) + "'"

    args = ", ".join(arg_list)
    return f"XPLib.{name}({args})"


def __translate_ast_array(current_node: AstArray) -> str:
    item_list = [translate_to_ruby(item) for item in current_node.items]
    items_str = ", ".join(item_list)
    return f"[{items_str}]"


def __translate_ast_term(current_node: AstTerm) -> str:
    node_str = translate_to_ruby(current_node.node)

    if current_node.is_escaped:
        node_str = f"({node_str})"
    if current_node.is_negative:
        node_str = f"-{node_str}"
    if current_node.is_negative_logical:
        node_str = f"!{node_str}"

    return node_str


def __translate_ast_expr(current_node: AstExpr) -> str:
    lhs_str = translate_to_ruby(current_node.lhs_node)
    rhs_str = translate_to_ruby(current_node.rhs_node)
    op = current_node.op.value

    node_str = f"{lhs_str} {op} {rhs_str}"

    if current_node.is_escaped:
        node_str = f"({node_str})"
    if current_node.is_negative:
        node_str = f"-{node_str}"
    if current_node.is_negative_logical:
        node_str = f"!{node_str}"

    return node_str


def __translate_rule_group(current_node: RuleGroup, identation) -> str:
    body = ""
    if current_node.value is not None:
        when_value = str(translate_to_ruby(current_node.value)).lower()
        if current_node.value.value is None:
            when_value = "\"\""
        elif isinstance(current_node.value.value, int):
            when_value = f'"{when_value}"'
        body += " " * identation + f"when {when_value}\n"
    if isinstance(current_node.rules, RuleGroups):
        body += translate_to_ruby(current_node.rules, identation + 2)
    elif isinstance(current_node.rules, list):
        for rule in current_node.rules:
            body += " " * (identation + 2) + f"# {rule}\n"
            body += " " * (identation + 2) + f"if {translate_to_ruby(rule)}\n"
            body += " " * (identation + 4) + "event.tag(\"not_drop\")\n"
            body += " " * (identation + 4) + f"event.set(\"correlation_rule\", \"{rule.id}\")\n"
            body += " " * (identation + 4) + "return [event]\n"
            body += " " * (identation + 2) + "end\n"
    return body


def __translate_rule_groups(current_node: RuleGroups, identation) -> str:
    rule_group_without_value = None
    rule_group_list_with_value = []
    if len(current_node.rule_group_list) == 0:
        return ""
    for rule in current_node.rule_group_list:
        if rule.value is None:
            rule_group_without_value = rule
        else:
            rule_group_list_with_value.append(rule)

    body = ""
    if len(rule_group_list_with_value) > 0:
        body += " " * identation + f"case {translate_to_ruby(current_node.ast_id)}.to_s.downcase\n"
        for rule in rule_group_list_with_value:
            body += translate_to_ruby(rule, identation)
        body += " " * identation + "end\n"

    if rule_group_without_value is not None:
        body += translate_to_ruby(rule_group_without_value, identation - 2)

    return body


def translate_to_ruby(current_node, identation: int = 2) -> str:
    if isinstance(current_node, AstConst):
        return __translate_const(current_node)
    elif isinstance(current_node, AstId):
        return __translate_ast_id(current_node)
    elif isinstance(current_node, AstTableColumn):
        return __translate_ast_table_column(current_node)
    elif isinstance(current_node, AstTableFunc):
        return __translate_ast_table_func(current_node)
    elif isinstance(current_node, AstFunc):
        return __translate_ast_func(current_node)
    elif isinstance(current_node, AstArray):
        return __translate_ast_array(current_node)
    elif isinstance(current_node, AstTerm):
        return __translate_ast_term(current_node)
    elif isinstance(current_node, AstExpr):
        return __translate_ast_expr(current_node)
    elif isinstance(current_node, RuleGroup):
        return __translate_rule_group(current_node, identation)
    elif isinstance(current_node, RuleGroups):
        return __translate_rule_groups(current_node, identation)
    else:
        raise BaseException(f"Unexpected AST node: {current_node}")


def __translate_table_row(row: Any, identation: int = 4) -> str:
    return " " * identation + json.dumps(row).replace("null", "nil")


def __translate_table_data(table: TableInput, identation: int = 2) -> str:
    space = " " * identation

    if len(table.rows) == 0:
        return space + f"\"{table.name}\" => []"

    code = space + f"\"{table.name}\" => [\n"
    for row in table.rows:
        code += __translate_table_row(row, identation + 2) + ",\n"
    return code + space + "]"


def translate_tables_to_ruby(tables: List[TableInput], identation: int = 6) -> str:
    code = ""
    for table in tables:
        code += __translate_table_data(table, identation) + ",\n"
    return code
