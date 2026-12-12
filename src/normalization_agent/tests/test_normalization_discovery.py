from langchain_core.messages import AIMessage

from normalization_agent.agent.discovery import discover_semantic_issues, merge_candidates
from normalization_agent.domain.models.dream import DreamDiscoveryResponse
from normalization_agent.services.maintenance import compact_semantic_structures
from tests.test_normalization_maintenance import drift_snapshots, temporal_snapshot


class FakeDiscoveryModel:
    def __init__(self, response):
        self.response = response
        self.messages = []

    def invoke(self, messages):
        self.messages = messages
        return AIMessage(content=self.response.model_dump_json())


def test_discovery_finds_case_drift_from_observations_not_prompt_instruction():
    parser_snapshot, snapshot = drift_snapshots()
    response = DreamDiscoveryResponse(
        summary="Protocol casing is inconsistent",
        findings=[{
            "kind": "semantic_value_drift",
            "summary": "Transport protocol uses inconsistent casing",
            "evidence": ["Observed values differ only by case"],
            "action": "Use one canonical transport vocabulary",
            "parser_ids": ["test.auth", "test.other", "test.third"],
            "field": "network_protocol",
            "canonical_form": "lowercase",
        }],
    )
    model = FakeDiscoveryModel(response)
    result = discover_semantic_issues(parser_snapshot, snapshot, model)
    assert result["ok"] is True
    assert "TCP" not in model.messages[0].content
    assert "TCP" in model.messages[1].content
    drift = result["candidates"][0]
    assert drift["kind"] == "semantic_value_drift"
    assert drift["field"] == "network_protocol"

    after, _ = compact_semantic_structures(parser_snapshot, snapshot, result["candidates"])
    repeated = discover_semantic_issues(parser_snapshot, after, model)
    assert repeated["candidates"] == []


def test_discovery_temporal_finding_is_filtered_after_resolution():
    parser_snapshot, snapshot = temporal_snapshot()
    response = DreamDiscoveryResponse(
        summary="Absolute timestamp is missing",
        findings=[{
            "kind": "missing_event_timestamp",
            "summary": "Temporal captures are not combined",
            "evidence": ["year/month/day/time captures exist without timestamp"],
            "action": "Combine proven temporal parts",
            "parser_ids": [snapshot.normalization_profiles[0].parser_id],
        }],
    )
    model = FakeDiscoveryModel(response)
    result = discover_semantic_issues(parser_snapshot, snapshot, model)
    assert result["candidates"][0]["transform"] == "timestamp_parts_v1"
    analysis = {"candidates": [], "summary": {}}
    merge_candidates(analysis, result["candidates"])
    assert analysis["summary"]["temporal_gaps"] == 1
