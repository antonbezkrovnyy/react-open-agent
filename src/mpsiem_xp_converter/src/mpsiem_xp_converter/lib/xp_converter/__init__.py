from typing import Optional
from pydantic.v1 import BaseModel

from .lexer import Lexer
from .parser import Parser
from .ast import AstGrok, AstRule, AstProgram, AstBlock
from .vrl_translator import to_vrl
from .field_casts import preserves_appendix_field_types
from .xml_lowering import lower_xml_rule
from .utils import process_local_variables, process_grok_pattern_variables

from .error import *


class GrokInfo(BaseModel):
    kind: str
    pattern: str

    @classmethod
    def from_ast(cls, ast: AstGrok):
        return cls(
            kind=str(ast.kind),
            pattern=ast.pattern,
        )


class RuleInfo(BaseModel):
    grok: GrokInfo
    condition: Optional[str]
    body: Optional[str]

    @classmethod
    def from_ast(cls, ast: AstRule, use_local_variables: bool = False):
        if ast.grok is None:
            raise ConverterException(f"empty grok for rule: {repr(ast)}")

        grok_info = GrokInfo.from_ast(ast.grok)

        if grok_info.kind == "XML":
            lower_xml_rule(ast)
        elif use_local_variables:
            existing_variables = None 
            if grok_info.kind == "TEXT":
                existing_variables = process_grok_pattern_variables(grok_info.pattern)
            ast.local_variables = process_local_variables(ast.body, existing_variables)

        return cls(
            grok=grok_info,
            body=to_vrl(ast, 0) if ast.body else None,
            condition=to_vrl(ast.condition, 0, cast_fields=False) if ast.condition else None,
        )


class Rule(BaseModel):
    name: Optional[str]
    uuid: Optional[str]
    subformulas: Optional[dict[str, list[RuleInfo]]]
    rule_info: Optional[RuleInfo]

    @classmethod
    def from_ast(cls, ast_program: AstProgram, name: Optional[str], uuid: Optional[str]):
        subformulas = None
        if ast_program.subformulas:
            subformulas = {}
            for subformula_name, ast_formulas in ast_program.subformulas.items():
                formulas = []
                for ast_formula in ast_formulas:
                    formulas.append(RuleInfo.from_ast(ast_formula))
                subformulas[subformula_name] = formulas

        if ast_program.rule is None:
            raise ConverterException(f"empty rule: {str(ast_program)}")

        # process local variables only if there is no subformulas in the Rule
        use_local_variables = subformulas is None

        return cls(
            name=name,
            uuid=uuid,
            subformulas=subformulas,
            rule_info=RuleInfo.from_ast(ast_program.rule, use_local_variables)
        )


def translate_to_vrl(formula: str, name: Optional[str], uuid: Optional[str]) -> Rule:
    program: AstProgram = Parser().parse(Lexer().tokenize(formula))  # type: ignore
    rule = Rule.from_ast(name=name, uuid=uuid, ast_program=program)

    return rule


def translate_block_to_vrl(formula: str) -> Optional[str]:
    program: AstProgram = Parser().parse(Lexer().tokenize(formula))  # type: ignore
    if isinstance(program, AstProgram) and isinstance(program.rule, AstRule):
        if isinstance(program.rule.body, AstBlock):
            body = program.rule.body
            return to_vrl(body, 0, normalized_fields=preserves_appendix_field_types(body))

    return None
