from pathlib import Path

import pytest

from taxonomy_agent.services.workbench import TaxonomyWorkbench
from taxonomy_agent.reference import load_taxonomy
from conftest import cisco_rules, constant_rule, normalized_rule

pytestmark = pytest.mark.mp
CORPUS = Path(__file__).parents[2] / "parser_agent" / "tests" / "data" / "artifact_cisco_firewall.log"


def mapping_payload(rules, candidate):
    return {
        "mappings": [rule.model_dump(mode="json") for rule in rules],
        "unused_normalized_reasons": candidate.mappings[0].unused_normalized_reasons,
    }


def test_ordinary_mapping_preserves_corpus_observations_and_rejects_changed_constants(observation, candidate):
    raw_two = next(line for line in CORPUS.read_text(encoding="utf-8").splitlines() if "OUTSIDE_ACL" in line)
    base = load_taxonomy("mp_siem_28.0").model_copy(update={"mappings": []}).identified()
    workbench = TaxonomyWorkbench(base, observation)
    first = workbench.upsert_mapping(mapping_payload(cisco_rules(), candidate))
    assert first["ok"] is True, first
    first_case = workbench.definition().evidence[0]
    assert first_case.input.raw_evidence == observation.raw_evidence

    second_observation = observation.model_copy(update={"raw_evidence": raw_two})
    workbench.observation = second_observation
    second = workbench.upsert_mapping(mapping_payload(cisco_rules(), candidate))
    assert second["ok"] is True, second
    evidence = workbench.definition().evidence
    assert len(evidence) == 2
    assert evidence[0].input.raw_evidence == observation.raw_evidence
    assert evidence[0].input.event_description == observation.event_description
    assert evidence[1].input.raw_evidence == raw_two

    changed = [
        normalized_rule("acl_name", "subject.name", value_map={"CSM_FW_ACL_": "OUTSIDE_ACL"})
        if rule.target == "subject.name" else rule
        for rule in cisco_rules()
    ]
    regression = workbench.upsert_mapping(mapping_payload(changed, candidate))
    assert regression["error"] == "taxonomy_mapping_regression"
    assert regression["changed_fields"]["subject.name"]["expected"] == "CSM_FW_ACL_"
    assert regression["changed_fields"]["subject.name"]["actual"] == "OUTSIDE_ACL"
    assert len(workbench.definition().evidence) == 2


def test_additive_output_is_allowed_but_migration_requires_custom_evidence(observation, candidate):
    raw_two = next(line for line in CORPUS.read_text(encoding="utf-8").splitlines() if "OUTSIDE_ACL" in line)
    base = load_taxonomy("mp_siem_28.0").model_copy(update={"mappings": []}).identified()
    workbench = TaxonomyWorkbench(base, observation)
    assert workbench.upsert_mapping(mapping_payload(cisco_rules(), candidate))["ok"] is True

    workbench.observation = observation.model_copy(update={"raw_evidence": raw_two})
    additive = [*cisco_rules(), constant_rule("datafield20", "additional evidence")]
    added = workbench.upsert_mapping(mapping_payload(additive, candidate))
    assert added["ok"] is True, added
    assert len(workbench.definition().evidence) == 2
    assert all(case.expected_event["datafield20"] == "additional evidence" for case in workbench.definition().evidence)


def test_custom_migration_cannot_replace_history_with_observation_constant(observation, candidate):
    raw_two = next(line for line in CORPUS.read_text(encoding="utf-8").splitlines() if "OUTSIDE_ACL" in line)
    base = load_taxonomy("mp_siem_28.0").model_copy(update={"mappings": []}).identified()
    workbench = TaxonomyWorkbench(base, observation)
    assert workbench.upsert_mapping(mapping_payload(cisco_rules(), candidate))["ok"] is True
    workbench.observation = observation.model_copy(update={"raw_evidence": raw_two})
    changed = [
        constant_rule("subject.name", "OUTSIDE_ACL") if rule.target == "subject.name" else rule
        for rule in cisco_rules()
    ]
    from taxonomy_agent.engine.mapping import apply_mapping

    provisional = workbench.definition().model_copy(update={"mappings": changed})
    actual = apply_mapping(provisional, base, workbench.observation)
    rejected = workbench.upsert_mapping({
        "mappings": [rule.model_dump(mode="json") for rule in changed],
        "evidence": [{
            "input": workbench.observation.model_dump(mode="json"),
            "expected_event": actual.event,
        }],
    })
    assert rejected["ok"] is False, rejected
    assert rejected["error"] == "taxonomy_constant_not_invariant"
    assert rejected["target"] == "subject.name"


def test_observation_constant_can_be_removed_through_exact_migration(observation, candidate):
    base = load_taxonomy("mp_siem_28.0").model_copy(update={"mappings": []}).identified()
    workbench = TaxonomyWorkbench(base, observation)
    assert workbench.upsert_mapping(mapping_payload(cisco_rules(), candidate))["ok"] is True
    changed = [rule for rule in cisco_rules() if rule.target != "subject.name"]
    from taxonomy_agent.engine.mapping import apply_mapping

    provisional = workbench.definition().model_copy(update={"mappings": changed})
    actual = apply_mapping(provisional, base, observation)
    migrated = workbench.upsert_mapping({
        "mappings": [rule.model_dump(mode="json") for rule in changed],
        "evidence": [{
            "input": observation.model_dump(mode="json"),
            "expected_event": actual.event,
        }],
    })
    assert migrated["ok"] is True, migrated
    assert "subject.name" not in workbench.definition().evidence[0].expected_event
