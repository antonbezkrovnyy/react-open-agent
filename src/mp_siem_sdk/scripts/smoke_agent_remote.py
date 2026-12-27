"""Exercise one selected agent-facing validate_mp_formula against the shared sidecar."""

import argparse
import json
from types import SimpleNamespace

from remote_cisco_case import FORMULA_PATH, RAW, evidence_cases

from mp_siem_sdk import MpRemoteConfig, config_from_env


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("agent", choices=["parser", "normalization", "taxonomy"])
    arguments = parser.parse_args()
    config = config_from_env()
    assert isinstance(config, MpRemoteConfig) and config.profile == "mp_siem_28.0", config
    formula = FORMULA_PATH.read_text(encoding="utf-8")
    evidence = evidence_cases()

    if arguments.agent == "parser":
        from parser_agent.agent import tools

        report = tools.validate_mp_formula.func(formula, evidence)
    elif arguments.agent == "normalization":
        from normalization_agent.agent import tools

        session = SimpleNamespace(
            parser_id="cisco.106100.first_hit.asa_host",
            message="",
            raw=RAW,
            work={},
            saved_drafts=set(),
            allow_save=False,
        )
        registry = {item.name: item for item in tools.build_tools(session, target_mode="mp")}
        report = registry["validate_mp_formula"].invoke({"formula": formula, "evidence": evidence})
    else:
        from normalization_agent.domain.models.registry import NormalizationContext, NormalizationSnapshot
        from normalization_agent.services.runtime import RuntimeNormalization
        from parser_agent.domain.models.registry import RegistrySnapshot
        from taxonomy_agent.agent.session import TaxonomySession
        from taxonomy_agent.agent import tools
        from taxonomy_agent.domain.models.mapping import ParserMetadata, TaxonomyObservation
        from taxonomy_agent.services.runtime import RuntimeMpTaxonomy

        observation = TaxonomyObservation(
            event_description="Cisco ASA 106100",
            parser=ParserMetadata(
                parser_id="cisco.106100.first_hit.asa_host",
                family="cisco.106100.first_hit",
                parser_release=1,
                normalization_release=1,
            ),
            normalized=[],
            unused_captures=[],
            context=NormalizationContext(),
            raw_evidence=RAW,
        )
        service = RuntimeMpTaxonomy(
            RuntimeNormalization(RegistrySnapshot(version=1), NormalizationSnapshot(version=1)),
            taxonomy="mp_siem_28.0",
            semantic_mode="lexical",
        )
        session = TaxonomySession(
            "task",
            observation.raw_evidence,
            observation,
            service.load_active(),
            run_id="remote-smoke",
            case_id="remote-smoke",
        )
        registry = {item.name: item for item in tools.build_tools(session, service, target_mode="mp")}
        report = registry["validate_mp_formula"].invoke({"formula": formula, "evidence": evidence})

    print(json.dumps({
        "agent": arguments.agent,
        "profile": config.profile,
        "validation": report,
    }, ensure_ascii=False))
    assert report["ok"] and report["graph_ok"] and report["replay_ok"], report
    assert [case["status"] for case in report["cases"]] == ["normalized", "rejected", "rejected"], report
    assert all(case["ok"] for case in report["cases"]), report


if __name__ == "__main__":
    main()
