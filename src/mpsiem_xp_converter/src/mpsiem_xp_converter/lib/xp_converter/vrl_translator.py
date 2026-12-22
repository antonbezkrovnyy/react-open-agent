from .ast import *
from .field_casts import can_assign_directly, field_type
import json
import re
import base64

UNICODE_ESCAPE_IN_JSON_STRING = re.compile(r"\\u[0-9a-fA-F]{4}\b")
UNARY_FUNCTIONS = {
    AstUnaryOp.MINUS: "mp_uminus",
    AstUnaryOp.NOT: "mp_not",
}


def _convert_ast_string_const(value: str) -> str:
    if value == "\u0000":
        return "\"\\0\""
    if value == "\u0009":
        return "\"\\t\""
    if value == "\u000D":
        return "\"\\r\""
    str_value = json.dumps(value, ensure_ascii=False)

    if UNICODE_ESCAPE_IN_JSON_STRING.search(str_value):
        return f"decode_base64!(\"{base64.b64encode(value.encode('utf-8')).decode('ascii')}\")"
    return str_value


def _with_ident(body: str, ident: int) -> str:
    ident_str = " " * ident

    return f"{ident_str}{body}"


def _convert_ast_var_assign(ast: AstVarAssign, ident: int) -> str:
    if isinstance(ast.var, str):
        var = ast.var
        if ast.is_local:
            return f"vrl_tmp_{var.replace('.', '_')[1:]}"
        else:
            if not var.startswith("$"):  # We change only global variable eg `event.src.title` to `event_src_title`.
                var = var.replace(".", "_")

            return f".\"{var}\""
    else:
        raise ConverterException(f"unknown ast part: {ast}")


def _apply_expr_props(ast: AstPropsMixin, expr_str: str) -> str:
    if ast.is_escaped:
        expr_str = f"({expr_str})"
    for op in ast.unary_operators:
        expr_str = f"{UNARY_FUNCTIONS[op]}({expr_str})"
    return expr_str


def _convert_ast_drop(ast: AstDrop, ident: int) -> str:
    return "abort"


def _convert_ast_var(ast: AstVar) -> str:
    if ast.is_local:
        return f"vrl_tmp_{ast.id.replace('.', '_')[1:]}"
    id_str = ast.id
    if not id_str.startswith("$"):  # We change only global variable eg `event.src.title` to `event_src_title`.
        id_str = id_str.replace(".", "_")

    return '.' + json.dumps(id_str, ensure_ascii=False)


VrlNode = Union[AstRule, AstBlock, AstStatement, AstExpr, AstTerm, AstDrop, AstConst, AstIf, AstSwitch]
MAX_SWITCH_HASH_BRANCHES = 99


class _VrlEmitter:
    def __init__(self, cast_fields: bool, normalized_fields: bool):
        self.cast_fields = cast_fields
        self.normalized_fields = normalized_fields

    def _rule(self, ast: AstRule, ident: int) -> str:
        body = ""
        # add local variables assigments
        if ast.local_variables is not None:
            for local_var in sorted(ast.local_variables):
                body += _with_ident(f"vrl_tmp_{local_var.replace('.', '_')[1:]} = null;\n", ident)

        # add ast body
        if ast.body is not None:
            body += self.emit(ast.body, ident)

        return body

    def _block(self, ast: AstBlock, ident: int) -> str:
        translated_chunks = map(lambda p: _with_ident(self.emit(p, ident), ident), ast.chunks)

        return ";\n".join(translated_chunks) + "\n"

    def _statement(self, ast: AstStatement, ident: int) -> str:
        target = ast.assign_variable
        destination = _convert_ast_var_assign(target, ident)
        expr = self.emit(ast.expr, ident).lstrip()
        if self.cast_fields and not target.var.startswith("$"):
            kind = field_type(target.var)
            if not can_assign_directly(kind, ast.expr, normalized_fields=self.normalized_fields):
                expr = f"mp_{kind}({expr})"
        return f"{destination} = {expr}"

    def _expr(self, ast: AstExpr, ident: int) -> str:
        lhs_str = self.emit(ast.lhs_node, ident)
        rhs_str = self.emit(ast.rhs_node, ident)
        expr_str = None
        if ast.op == AstExprCompareOp.EQ:
            expr_str = f"mp_eq({lhs_str}, {rhs_str})"
        elif ast.op == AstExprCompareOp.NE:
            expr_str = f"mp_ne({lhs_str}, {rhs_str})"
        elif ast.op == AstExprCompareOp.GT:
            expr_str = f"mp_gt({lhs_str}, {rhs_str})"
        elif ast.op == AstExprCompareOp.GE:
            expr_str = f"mp_ge({lhs_str}, {rhs_str})"
        elif ast.op == AstExprCompareOp.LT:
            expr_str = f"mp_lt({lhs_str}, {rhs_str})"
        elif ast.op == AstExprCompareOp.LE:
            expr_str = f"mp_le({lhs_str}, {rhs_str})"
        elif ast.op == AstExprConditionOp.AND:
            expr_str = f"mp_and({lhs_str}, {rhs_str})"
        elif ast.op == AstExprConditionOp.OR:
            expr_str = f"mp_or({lhs_str}, {rhs_str})"
        elif ast.op == AstExprMathOp.PLUS:
            expr_str = f"mp_add({lhs_str}, {rhs_str})"
        elif ast.op == AstExprMathOp.MINUS:
            expr_str = f"mp_sub({lhs_str}, {rhs_str})"
        elif ast.op == AstExprMathOp.TIMES:
            expr_str = f"mp_mul({lhs_str}, {rhs_str})"
        else:
            raise ConverterException(f"unknown op: {ast.op}")

        return _apply_expr_props(ast, expr_str)

    def _term(self, ast: AstTerm, ident: int) -> str:
        return _apply_expr_props(ast, self.emit(ast.node, ident))

    def _arr(self, ast: AstArr) -> str:
        arr_parts = ",".join(map(lambda part: self.emit(part, 0), ast.items))
        return f"[{arr_parts}]"

    def _func(self, ast: AstFunc) -> str:
        func_name_str = f"mp_{ast.name}"
        func_args = map(lambda part: self.emit(part, 0), ast.args)
        func_str = ""
        if func_name_str == "mp_coalesce":
            func_str = f"{func_name_str}([{', '.join(func_args)}])"
        elif func_name_str == "mp_submessage":
            func_str = f". = {func_name_str}({', '.join(func_args)}, .)"
        else:
            func_str = f"{func_name_str}({', '.join(func_args)})"

        return func_str

    def _const(self, ast: AstConst, ident: int) -> str:
        value, path = ast.value, ast.path
        if isinstance(value, AstVar) and value.id == "$":
            # Parser guarantees a literal first segment. Root always reads the event,
            # even when a local with the same name exists; never rewrite the AST.
            root = path[0]
            assert isinstance(root, AstTerm) and isinstance(root.node, AstConst)
            assert isinstance(root.node.value, str)
            value = AstVar("$" + root.node.value)
            path = path[1:]

        base = self._const_value(value)
        if path:
            selectors = ", ".join(self.emit(part, 0) for part in path)
            # Slash carries list-illusion semantics even for ordinary values. This
            # choice depends on source syntax, not the rule's format or provenance.
            getter = "mp_xml_get" if ast.list_illusion else "mp_get"
            return f"{getter}({base}, [{selectors}])"
        return base

    def _const_value(self, value: Union[int, bool, str, NoneType, AstArr, AstFunc, AstVar]) -> str:
        if isinstance(value, NoneType):
            return "null"
        if isinstance(value, bool):
            bool_str = "false"
            if value:
                bool_str = "true"
            return bool_str
        if isinstance(value, int):
            return str(value)
        if isinstance(value, str):
            return _convert_ast_string_const(value)
        if isinstance(value, AstArr):
            return self._arr(value)
        if isinstance(value, AstFunc):
            return self._func(value)
        if isinstance(value, AstVar):
            return _convert_ast_var(value)
        else:
            raise ConverterException(f"unknown ast const value: {value}")

    def _if(self, ast: AstIf, ident: int) -> str:
        if_str = ""
        if_str += f"{{if mp_bool({self.emit(ast.condition, 0)}) {{\n"

        if ast.body:
            if_str += self.emit(ast.body, ident + 2)
        else:
            if_str += _with_ident("null\n", ident + 2)

        if ast.elif_branches:
            for elif_branch in ast.elif_branches:
                if_str += _with_ident(f"}} else if mp_bool({self.emit(elif_branch.condition, 0)}) {{\n", ident)

                if elif_branch.body:
                    if_str += self.emit(elif_branch.body, ident + 2)
                else:
                    if_str += _with_ident("null\n", ident + 2)

        if_str += _with_ident("} else {\n", ident)
        if ast.else_branch:
            if_str += self.emit(ast.else_branch, ident + 2)
        else:
            if_str += _with_ident("null\n", ident + 2)
        if_str += _with_ident("}}", ident)

        return if_str

    def _switch(self, ast: AstSwitch, ident: int) -> str:
        branches = ast.branches or []
        if len(branches) > MAX_SWITCH_HASH_BRANCHES or not all(
            isinstance(branch.value, AstTerm)
            and not branch.value.unary_operators
            and isinstance(branch.value.node, AstConst)
            and isinstance(branch.value.node.value, (int, bool, str, NoneType))
            for branch in branches
        ):
            return self._switch_via_if_else(ast, ident)

        condition = self.emit(ast.condition, 0)
        keys: List[str] = []
        values_body: List[str] = []
        absent_value = "null"
        for branch in branches:
            keys.append(self.emit(branch.value.node, 0))
            if branch.body:
                ast_block = branch.body
                if len(ast_block.chunks) == 1 and \
                        isinstance(ast_block.chunks[0], AstTerm) and \
                        isinstance(ast_block.chunks[0].node, AstConst) and \
                        isinstance(ast_block.chunks[0].node.value, (int, bool, str, NoneType, AstArr)):
                    vrl_body = self.emit(ast_block.chunks[0], 0)
                    value_body_item = _with_ident(f"{vrl_body},\n", ident + 2)

                    values_body.append(value_body_item)
                else:
                    vrl_body = self.emit(branch.body, ident + 4)
                    value_body_item = _with_ident(f"{{\n{vrl_body}", ident + 2)
                    value_body_item += _with_ident("},\n", ident + 2)

                    values_body.append(value_body_item)
            else:
                values_body.append(_with_ident("null", ident + 2))

        switch_str = ""
        switch_str += _with_ident(f"switch_hash(\n", ident)
        switch_str += _with_ident(f"{condition},\n", ident + 2)
        switch_str += _with_ident(f"{absent_value},\n", ident + 2)
        switch_str += _with_ident(f"[{', '.join(keys)}],\n", ident + 2)
        switch_str += "".join(values_body)
        switch_str += _with_ident(f")", ident)
        return switch_str

    def _switch_via_if_else(self, ast: AstSwitch, ident: int) -> str:
        switch_str = ""

        is_first = True
        if ast.branches:
            for elif_branch in ast.branches:
                if is_first:
                    switch_str += f"{{if (vrl_mp_tmp = {self.emit(ast.condition, 0)}; vrl_mp_tmp == {self.emit(elif_branch.value, 0)}) {{\n"
                    is_first = False
                else:
                    switch_str += _with_ident(
                        f"}} else if (vrl_mp_tmp == {self.emit(elif_branch.value, 0)}) {{\n", ident)

                if elif_branch.body:
                    switch_str += self.emit(elif_branch.body, ident + 2)
                else:
                    switch_str += _with_ident("null\n", ident + 2)
        if is_first:
            # in case when empty switch case
            switch_str = _with_ident("null\n", ident)
        else:
            switch_str += _with_ident("} else {\n", ident)
            switch_str += _with_ident("null\n", ident + 2)
            switch_str += _with_ident("}}", ident)

        return switch_str

    def emit(self, ast_part: VrlNode, ident: int) -> str:
        if isinstance(ast_part, AstRule):
            return self._rule(ast_part, ident)
        elif isinstance(ast_part, AstBlock):
            return self._block(ast_part, ident)
        elif isinstance(ast_part, AstStatement):
            return self._statement(ast_part, ident)
        elif isinstance(ast_part, AstExpr):
            return self._expr(ast_part, ident)
        elif isinstance(ast_part, AstTerm):
            return self._term(ast_part, ident)
        elif isinstance(ast_part, AstDrop):
            return _convert_ast_drop(ast_part, ident)
        elif isinstance(ast_part, AstConst):
            return self._const(ast_part, ident)
        elif isinstance(ast_part, AstIf):
            return self._if(ast_part, ident)
        elif isinstance(ast_part, AstSwitch):
            return self._switch(ast_part, ident)
        else:
            raise ConverterException(f"unknown ast part: {ast_part}")


def to_vrl(ast_part: VrlNode, ident: int, *, cast_fields: bool = True, normalized_fields: bool = False) -> str:
    return _VrlEmitter(cast_fields, normalized_fields).emit(ast_part, ident)
