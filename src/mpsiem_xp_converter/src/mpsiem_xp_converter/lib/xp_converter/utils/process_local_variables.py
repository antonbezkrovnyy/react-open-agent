import re

from ..ast import *
from ..error import *

GROK_PATTERN_CAPTURED_VARIABLE_RE = re.compile(r'\$([\w\.]+)=')


def __process_local_variables_statement(ast_part: AstStatement, local_variables: set[str], existing_variables: Optional[set[str]] = None):
    var_name = ast_part.assign_variable.var
    if var_name.startswith("$") and len(var_name) > 1:
        if existing_variables is None or var_name not in existing_variables:
            ast_part.assign_variable.is_local = True
            local_variables.add(var_name)
    __process_local_variables(ast_part.expr, local_variables, existing_variables)


def __process_local_variables_const(ast_part: AstConst, local_variables: set[str], existing_variables: Optional[set[str]] = None):
    if ast_part.value is not None and isinstance(ast_part.value, AstVar):
        var_name = ast_part.value.id
        if var_name.startswith("$") and len(var_name) > 1:
            if var_name in local_variables:
                ast_part.value.is_local = True
    elif ast_part.value is not None and isinstance(ast_part.value, AstFunc):
        for arg in ast_part.value.args:
            __process_local_variables(arg, local_variables, existing_variables)
    elif ast_part.value is not None and isinstance(ast_part.value, AstArr):
        for item in ast_part.value.items:
            __process_local_variables(item, local_variables, existing_variables)
    for path in ast_part.path:
        __process_local_variables(path, local_variables, existing_variables)


def __process_local_variables(
    ast_part: Union[
        AstBlock, AstStatement, AstExpr, AstTerm, AstDrop, AstConst, AstIf, AstSwitch,
    ],
    local_variables: set[str],
    existing_variables: Optional[set[str]] = None
):
    if isinstance(ast_part, AstBlock):
        for chunk in ast_part.chunks:
            __process_local_variables(chunk, local_variables, existing_variables)
    elif isinstance(ast_part, AstStatement):
        __process_local_variables_statement(ast_part, local_variables, existing_variables)
    elif isinstance(ast_part, AstExpr):
        __process_local_variables(ast_part.lhs_node, local_variables, existing_variables)
        __process_local_variables(ast_part.rhs_node, local_variables, existing_variables)
    elif isinstance(ast_part, AstTerm):
        __process_local_variables(ast_part.node, local_variables, existing_variables)
    elif isinstance(ast_part, AstDrop):
        pass
    elif isinstance(ast_part, AstConst):
        __process_local_variables_const(ast_part, local_variables, existing_variables)
    elif isinstance(ast_part, AstIf):
        __process_local_variables(ast_part.condition, local_variables, existing_variables)
        if ast_part.body is not None:
            __process_local_variables(ast_part.body, local_variables, existing_variables)
        if ast_part.elif_branches is not None:
            for branch in ast_part.elif_branches:
                __process_local_variables(branch.condition, local_variables, existing_variables)
                if branch.body is not None:
                    __process_local_variables(branch.body, local_variables, existing_variables)
        if ast_part.else_branch is not None:
            __process_local_variables(ast_part.else_branch, local_variables, existing_variables)
    elif isinstance(ast_part, AstSwitch):
        __process_local_variables(ast_part.condition, local_variables, existing_variables)
        if ast_part.branches is not None:
            for branch in ast_part.branches:
                __process_local_variables(branch.value, local_variables, existing_variables)
                if branch.body is not None:
                    __process_local_variables(branch.body, local_variables, existing_variables)
    else:
        raise ConverterException(f"unknown ast part: {ast_part}")


def process_local_variables(ast_block: Optional[AstBlock], existing_variables: Optional[set[str]] = None) -> Optional[set[str]]:
    if ast_block is None:
        return None
    local_variables: set[str] = set()
    __process_local_variables(ast_block, local_variables, existing_variables)
    return local_variables

def process_grok_pattern_variables(pattern: str) -> set[str]:
    return {f"${name}" for name in GROK_PATTERN_CAPTURED_VARIABLE_RE.findall(pattern)}