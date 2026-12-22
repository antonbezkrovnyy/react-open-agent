import argparse
import json
import logging
from pathlib import Path
from typing import Sequence

from .converter import convert_corr_rules, convert_norm_rules
from .dump import dump_corr_results, dump_corr_rules, dump_norm_results, dump_norm_rules
from .models import (
    ConversionStatus,
    CorrRuleOutput,
    CorrRulesInput,
    CorrRulesOutput,
    NormRuleOutput,
    NormRulesInput,
    NormRulesOutput,
)

logger = logging.getLogger(__name__)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mpsiem_xp_converter")
    subparsers = parser.add_subparsers(dest="command", required=True)

    dump_parser = subparsers.add_parser("dump", help="Convert ruleset JSON to YAML")
    dump_parser.add_argument(
        "--type",
        choices=("normalization", "correlation"),
        required=True,
        dest="rules_type",
    )
    dump_parser.add_argument("--input", type=Path, required=True)
    dump_parser.add_argument("--output", type=Path, required=True)
    dump_parser.add_argument("--results", type=Path, default=None)

    args = parser.parse_args(argv)
    _configure_logging()
    _log_dump_paths(args.rules_type, args.input, args.output, args.results)

    with args.input.open(encoding="utf-8") as stream:
        document = json.load(stream)

    if args.rules_type == "normalization":
        data = convert_norm_rules(NormRulesInput.parse_obj(document))
        dump_norm_rules(data, args.output)
        if args.results is not None:
            dump_norm_results(NormRulesOutput(results=data.results), args.results)
        _log_rule_counts(data.results)
    else:
        data = convert_corr_rules(CorrRulesInput.parse_obj(document))
        dump_corr_rules(data, args.output)
        if args.results is not None:
            dump_corr_results(CorrRulesOutput(results=data.results), args.results)
        _log_rule_counts(data.results)
    return 0


def _configure_logging() -> None:
    if logging.getLogger().handlers:
        return
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


def _log_dump_paths(
    rules_type: str,
    input_path: Path,
    output_path: Path,
    results_path: Path | None,
) -> None:
    logger.info("Conversion type: %s", rules_type)
    logger.info("Input file: %s", input_path)
    logger.info("Output file: %s", output_path)
    if results_path is not None:
        logger.info("Results file: %s", results_path)


def _log_rule_counts(results: Sequence[NormRuleOutput | CorrRuleOutput]) -> None:
    total = len(results)
    succeeded = sum(1 for result in results if result.status == ConversionStatus.SUCCESS)
    failed = sum(1 for result in results if result.status == ConversionStatus.FAILURE)
    logger.info(
        "Converted Rules: %s provided, %s converted successfully, %s failed",
        total,
        succeeded,
        failed,
    )
