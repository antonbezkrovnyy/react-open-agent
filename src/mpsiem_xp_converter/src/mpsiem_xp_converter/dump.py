from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any, TextIO, Union

import yaml
#from jinja2 import Environment, PackageLoader

from .lib.mpsiem_corr_rules_translator import translate_to_vrl
from .models import (
    CorrRulesData,
    CorrRulesOutput,
    NormRulesData,
    NormRulesOutput,
)


_SIMPLE_STR_PATTERN = re.compile(r"^\w[\w\d_]*$")


def _yaml_str_presenter(
    dumper: yaml.Dumper,
    data: str,
    trim_multiline: bool = False,
) -> yaml.ScalarNode:
    if len(data.splitlines()) > 1:
        if trim_multiline:
            data = "\n".join(line.rstrip() for line in data.strip().splitlines())
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    if _SIMPLE_STR_PATTERN.search(data):
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=None)
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style='"')


class _NormalizationRulesDumper(yaml.Dumper):
    pass

_NormalizationRulesDumper.add_representer(str, _yaml_str_presenter)

class _CorrelationRulesDumper(yaml.Dumper):
    pass

_CorrelationRulesDumper.add_representer(
    str,
    lambda dumper, data: _yaml_str_presenter(dumper, data, trim_multiline=True),
)


def dump_norm_rules(
    output: NormRulesData,
    stream_or_path: Union[str, Path, TextIO],
) -> None:
    document = {
        "appendix": output.appendix,
        "rules": [rule.dict() for rule in output.rules],
    }
    _dump_yaml(document, stream_or_path, _NormalizationRulesDumper)


def dump_corr_rules(
    output: CorrRulesData,
    stream_or_path: Union[str, Path, TextIO],
) -> None:
    body = (
        translate_to_vrl(output.rule_groups)
        if output.rule_groups is not None
        else ""
    )
    document = {
        "tables": {
            table.name: {
                "rows": table.rows,
                "regex_columns": table.regex_columns,
            }
            for table in output.tables
        },
        "body": body,
    }
    _dump_yaml(document, stream_or_path, _CorrelationRulesDumper)


def dump_norm_results(
    output: NormRulesOutput,
    stream_or_path: Union[str, Path, TextIO],
) -> None:
    _dump_results(
        json.loads(output.json()),
        stream_or_path,
        _NormalizationRulesDumper,
    )


def dump_corr_results(
    output: CorrRulesOutput,
    stream_or_path: Union[str, Path, TextIO],
) -> None:
    _dump_results(
        json.loads(output.json()),
        stream_or_path,
        _CorrelationRulesDumper,
    )


def dump_norm_rules_to_string(output: NormRulesData) -> str:
    stream = io.StringIO()
    dump_norm_rules(output, stream)
    return stream.getvalue()


def dump_corr_rules_to_string(output: CorrRulesData) -> str:
    stream = io.StringIO()
    dump_corr_rules(output, stream)
    return stream.getvalue()


# def render_corr_rules_ruby(
#     output: CorrRulesOutput,
#     ruby_script_filename: str,
# ) -> RubyConfigs:
#     environment = Environment(
#         loader=PackageLoader("mpsiem_xp_converter", "templates/logstash")
#     )
#     logstash = environment.get_template("siem_filter.conf").render(
#         ruby_script_filepath=ruby_script_filename
#     )

#     if output.rule_groups is None:
#         rules = environment.get_template(
#             "siem_correlation_rules_empty.rb"
#         ).render()
#     else:
#         rules = environment.get_template(
#             "siem_correlation_rules.rb"
#         ).render(
#             ruby_code=translate_to_ruby(output.rule_groups, identation=4),
#             tables_data=translate_tables_to_ruby(output.tables),
#         )
#     return RubyConfigs(logstash=logstash, rules=rules)


# def dump_corr_rules_ruby(
#     output: CorrRulesOutput,
#     logstash_path: Union[str, Path],
#     ruby_path: Union[str, Path],
# ) -> None:
#     configs = render_corr_rules_ruby(output, Path(ruby_path).name)
#     Path(logstash_path).write_text(configs.logstash, encoding="utf-8")
#     Path(ruby_path).write_text(configs.rules, encoding="utf-8")


def _is_yaml_path(stream_or_path: Union[str, Path, TextIO]) -> bool:
    if isinstance(stream_or_path, (str, Path)):
        return Path(stream_or_path).suffix.lower() in {".yml", ".yaml"}
    return False


def _dump_results(
    document: dict[str, Any],
    stream_or_path: Union[str, Path, TextIO],
    dumper: type[yaml.Dumper],
) -> None:
    if _is_yaml_path(stream_or_path):
        _dump_yaml(document, stream_or_path, dumper)
        return
    _dump_json(document, stream_or_path)


def _dump_json(
    document: dict[str, Any],
    stream_or_path: Union[str, Path, TextIO],
) -> None:
    if isinstance(stream_or_path, (str, Path)):
        with Path(stream_or_path).open("w", encoding="utf-8") as stream:
            json.dump(document, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        return
    json.dump(document, stream_or_path, ensure_ascii=False, indent=2)
    stream_or_path.write("\n")


def _dump_yaml(
    document: dict[str, Any],
    stream_or_path: Union[str, Path, TextIO],
    dumper: type[yaml.Dumper],
) -> None:
    if isinstance(stream_or_path, (str, Path)):
        with Path(stream_or_path).open("w", encoding="utf-8") as stream:
            _write_yaml(document, stream, dumper)
        return
    _write_yaml(document, stream_or_path, dumper)


def _write_yaml(
    document: dict[str, Any],
    stream: TextIO,
    dumper: type[yaml.Dumper],
) -> None:
    yaml.dump(
        document,
        stream,
        Dumper=dumper,
        indent=2,
        width=1000,
        sort_keys=False,
        allow_unicode=True,
        explicit_start=True,
        explicit_end=True,
    )
