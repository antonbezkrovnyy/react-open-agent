from __future__ import annotations

import logging
import re
from typing import Dict, List, Pattern

from .lib import xp_converter
from .lib.mpsiem_corr_rules_translator import (
    FilterFunction,
    FilterFunctionArg,
    build_rules_tree,
    parse_correlation_rule_to_ast,
    replace_ast_id_with_column,
)
from .lib.mpsiem_corr_rules_translator.ast import (
    AstConst,
    AstId,
    AstQuery,
    AstTerm,
)
from .models import (
    ConversionStatus,
    CorrRuleFilterOutput,
    CorrRuleOutput,
    CorrRulesData,
    CorrRulesInput,
    MacroInput,
    NormRuleOutput,
    NormRulesInput,
    NormRulesData,
)


_RE_EVENT_FILTER = re.compile(r'\s+filter\s*{', re.MULTILINE | re.IGNORECASE)
_RE_QUERY_FILTER = re.compile(r'\bquery\s+(?P<name>[\w]+)\s*\((?P<args>[$\w\s,]*)\)\s+from\s+(?P<table>[\w\.]+)\s*{', re.MULTILINE | re.IGNORECASE)
_RE_EVENT_NAME = re.compile(r'event\s+([\w\-]+):', re.MULTILINE | re.IGNORECASE)


def convert_norm_rules(input_data: NormRulesInput) -> NormRulesData:
    output = NormRulesData()

    for input_rule in input_data.rules:
        if not input_rule.formula or len(input_rule.formula) == 0:
            output.results.append(
                NormRuleOutput(
                    id=input_rule.id,
                    name=input_rule.name,
                    status=ConversionStatus.FAILURE,
                    error_message="Не удалось скачать правило с MPSIEM",
                )
            )
            continue

        try:
            if input_rule.name.split("/")[-1] == "appendix.xp":
                output.appendix = xp_converter.translate_block_to_vrl(
                    input_rule.formula
                )
                output.results.append(
                    NormRuleOutput(
                        id=input_rule.id,
                        name=input_rule.name,
                        status=ConversionStatus.SUCCESS,
                    )
                )
                continue

            converted_rule = xp_converter.translate_to_vrl(
                input_rule.formula,
                input_rule.name,
                input_rule.id,
            )
            if (converted_rule.rule_info is None or converted_rule.rule_info.grok.pattern is None):
                raise ValueError("При конвертации правила обнаружили пустое ключевое слово")
            if converted_rule.rule_info.body is None:
                raise ValueError("Не удалось обработать содержимое правила")

            output.rules.append(converted_rule)
            output.results.append(
                NormRuleOutput(
                    id=input_rule.id,
                    name=input_rule.name,
                    status=ConversionStatus.SUCCESS,
                )
            )
        except xp_converter.UnsupportedException as error:
            output.results.append(
                NormRuleOutput(
                    id=input_rule.id,
                    name=input_rule.name,
                    status=ConversionStatus.FAILURE,
                    error_message=(f"Возникла ошибка при конвертации правила: {str(error)}"),
                )
            )
        except BaseException as error:
            output.results.append(
                NormRuleOutput(
                    id=input_rule.id,
                    name=input_rule.name,
                    status=ConversionStatus.FAILURE,
                    error_message=(f"Возникла непредвиденная ошибка при конвертации правила: {str(error)}"),
                )
            )

    return output


def convert_corr_rules(input_data: CorrRulesInput) -> CorrRulesData:
    output = CorrRulesData(tables=input_data.tables)
    filter_functions = _build_correlation_macro_filter_functions(input_data.macros)
    table_names = [table.name for table in input_data.tables]
    converted_asts = []

    for input_rule in input_data.rules:
        if not input_rule.formula or len(input_rule.formula) == 0:
            output.results.append(
                CorrRuleOutput(
                    id=input_rule.id,
                    name=input_rule.name,
                    status=ConversionStatus.FAILURE,
                    error_message="Не удалось скачать правило с MPSIEM", 
                    filters=[]
                )
            )
            continue

        formula = re.sub(r"^\s*#.*$", "", input_rule.formula, flags=re.MULTILINE)
        conditions = _get_correlation_formula_blocks(formula, _RE_EVENT_FILTER)
        event_names = _RE_EVENT_NAME.findall(formula)
        if not conditions:
            output.results.append(
                CorrRuleOutput(
                    id=input_rule.id,
                    name=input_rule.name,
                    status=ConversionStatus.FAILURE,
                    error_message="В правиле не найдено условие filter",
                    filters=[]
                )
            )
            continue

        rule_filters: List[CorrRuleFilterOutput] = []
        rule_status = ConversionStatus.SUCCESS
        rule_error_message = None
        for index, (condition, _, _) in enumerate(conditions):
            event_name = event_names[index] if index < len(event_names) else None
            filter_name = f"{input_rule.name} event: {event_name}" if event_name else input_rule.name
            try:
                queries = _build_correlation_queries(
                    formula,
                    filter_name,
                    filter_functions,
                    table_names,
                )
                ast = parse_correlation_rule_to_ast(
                    condition,
                    filter_functions=filter_functions,
                    table_names=table_names,
                    correlation_rule_queries=queries,
                    id=filter_name,
                )

                filter_error_message = None
                filter_status = ConversionStatus.SUCCESS

                if ast is None:
                    filter_error_message = "При конвертации правила оно преобразовалось в пустое правило"
                    filter_status = ConversionStatus.FAILURE
                    #raise ValueError(f"При конвертации правила оно преобразовалось в пустое правило")
                elif isinstance(ast, AstTerm) and isinstance(ast.node, AstConst) and isinstance(ast.node.value, bool):
                    #if ast.node.value:
                    filter_error_message = "Невозможно перевести правило в автоматическом режиме, возможно, правило относится к корреляционным событиям"
                    filter_status = ConversionStatus.FAILURE
                    #raise ValueError(f"Невозможно перевести правило в автоматическом режиме, возможно, правило относится к корреляционным событиям")
                else:
                    converted_asts.append(ast)

                rule_filters.append(
                    CorrRuleFilterOutput(
                        id=input_rule.id,
                        name=filter_name,
                        status=filter_status,
                        error_message=filter_error_message,
                    )
                )
            except BaseException as error:
                filter_error_message = str(error).strip()
                rule_filters.append(
                    CorrRuleFilterOutput(
                        id=input_rule.id,
                        name=filter_name,
                        status=ConversionStatus.FAILURE,
                        error_message=(f"Возникла ошибка при конвертации правила {filter_name}: {filter_error_message}"),
                    )
                )
                logging.error(msg=f"Возникла ошибка при конвертации правила {filter_name}: {filter_error_message}")
        rule_status = ConversionStatus.FAILURE if any(
            rule_filter.status == ConversionStatus.FAILURE for rule_filter in rule_filters
        ) else ConversionStatus.SUCCESS
        rule_error_message = "\n".join(
            f"{failed_filter.name} error: {failed_filter.error_message}"
            for failed_filter in rule_filters
            if failed_filter.status == ConversionStatus.FAILURE
        ) or None
        output.results.append(
            CorrRuleOutput(
                id=input_rule.id,
                name=input_rule.name,
                status=rule_status,
                error_message=rule_error_message,
                filters=rule_filters
            )
        )
    if converted_asts:
        output.rule_groups = build_rules_tree(converted_asts)
    return output


def _build_correlation_macro_filter_functions(macros: List[MacroInput]) -> Dict[str, FilterFunction]:
    result = {}

    for macro in macros:
        name = f"filter::{macro.name}"
        args = []
        for argument in sorted(macro.arguments, key=lambda item: item.index):
            default_value = argument.default_value
            if isinstance(default_value, str):
                default_value = f'"{default_value}"'

            args.append(FilterFunctionArg(name=argument.name, default_value=default_value))

        result[name] = FilterFunction(
            name=name, 
            body=str(macro.get_formula_content()), 
            args=args
        )
    return result


def _build_correlation_queries(
    formula: str,
    rule_name: str,
    filter_functions: Dict[str, FilterFunction],
    table_names: List[str],
) -> List[AstQuery]:
    queries = []
    for query_filter, match, close_brace_pos in _get_correlation_formula_blocks(formula, _RE_QUERY_FILTER):
        try:
            name = match["name"]
            table = match["table"]
            tail = formula[close_brace_pos + 1:].lstrip()
            if tail.startswith("qhandler"):
                continue
            if table not in table_names:
                continue
            args = [
                AstId(argument.strip())
                for argument in str(match["args"]).split(",")
                if argument.strip()
            ]
            expression = parse_correlation_rule_to_ast(
                query_filter,
                filter_functions=filter_functions,
                table_names=table_names,
                correlation_rule_queries=queries,
                id=f"{rule_name} query: {name}",
            )
            queries.append(
                AstQuery(
                    name,
                    table,
                    args,
                    replace_ast_id_with_column(expression),
                )
            )
        except BaseException as error:
            logging.error(
                "Возникла ошибка при конвертации query %s: %s",
                match["name"] if match else "none",
                error,
            )
    return queries


def _get_correlation_formula_blocks(
    formula: str,
    pattern: Pattern[str],
) -> List[tuple[str, re.Match[str], int]]:
    blocks = []
    for match in pattern.finditer(formula):
        current_pos = match.end()
        brackets_deep = 1
        is_string = False
        string_quote = None
        slash_count = 0
        for character in formula[current_pos:]:
            if is_string:
                if character == string_quote:
                    if slash_count % 2 == 0:
                        is_string = False
                    slash_count = 0
                elif character == "\\":
                    slash_count += 1
                else:
                    slash_count = 0
            else:
                if character == "{":
                    brackets_deep += 1
                elif character == "}":
                    brackets_deep -= 1
                elif character in ("'", '"'):
                    is_string = True
                    string_quote = character

                if brackets_deep == 0:
                    break
            current_pos += 1

        if current_pos != len(formula):
            blocks.append((formula[match.end():current_pos], match, current_pos))
    return blocks
