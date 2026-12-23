"""Live LLM smoke: Cisco first_hit fixture → submitted new_mapping → unpublished draft.

Run from src/taxonomy_agent with the normal PARSER_AI_* and EMBED_* configuration:
    uv run python tmp/smoke_agent.py
Real configured embeddings are used by default; no lexical override is applied here.
"""

import json
import os
from pathlib import Path

from agent_core.trajectory import TrajectoryRecorder
from dotenv import load_dotenv
from normalization_agent.domain.models.registry import (
    FieldDefinition,
    NormalizationContext,
    NormalizationResult,
    NormalizationSnapshot,
    Provenance,
)
from normalization_agent.services.runtime import RuntimeNormalization
from parser_agent.domain.models.registry import RegistrySnapshot


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp"
FIXTURE = ROOT / "tests" / "fixtures" / "cisco_first_hit.json"
TRACE = TMP / "smoke_taxonomy_trace.jsonl"
REPORT = TMP / "smoke_taxonomy_report.json"
DATABASE = TMP / "smoke_taxonomy.db"
load_dotenv(ROOT.parent / "parser_agent" / ".env")
os.environ["TAXONOMY_DATABASE_URL"] = f"sqlite:///{DATABASE.as_posix()}"
os.environ.pop("TAXONOMY_SEMANTIC_MODE", None)
os.environ.pop("PARSER_SEMANTIC_MODE", None)

from taxonomy_agent import agent  # noqa: E402
from taxonomy_agent.domain.models.mapping import TaxonomyObservation  # noqa: E402
from taxonomy_agent.engine.observation import build_observation  # noqa: E402
from taxonomy_agent.services.runtime import RuntimeMpTaxonomy  # noqa: E402


class FixtureTaxonomyService(RuntimeMpTaxonomy):
    """Use the current normalized fixture while retaining real taxonomy/search/persistence."""

    def __init__(self, observation: TaxonomyObservation, inspection: dict):
        self._fixture_observation = observation
        self._fixture_inspection = inspection
        normalization = RuntimeNormalization(
            RegistrySnapshot(version=1),
            NormalizationSnapshot(
                version=1,
                normalization_fields=[FieldDefinition.model_validate(item) for item in inspection["field_metadata"]],
            ),
        )
        super().__init__(normalization)

    def inspect_normalization(self, parser_id: str, raw: str, context: dict | None = None) -> dict:
        assert parser_id == self._fixture_observation.parser.parser_id
        return self._fixture_inspection


def fixture_observation() -> tuple[TaxonomyObservation, dict]:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    normalized = NormalizationResult(
        ok=True,
        parser_id=data["parser_id"],
        raw=data["raw"],
        context=NormalizationContext(),
        captures={},
        normalized=data["normalized"],
        lineage=[Provenance.model_validate(item) for item in data["lineage"]],
        unused_captures=data["unused_captures"],
        errors=[],
        parser_trace=[],
    )
    metadata = [FieldDefinition.model_validate(item) for item in data["field_metadata"]]
    description = "Parser for semantic variant cisco.106100.first_hit.asa_host"
    built = build_observation(
        normalized,
        parser_description=description,
        family="cisco.106100",
        parser_release=1,
        normalization_release=1,
        field_metadata=metadata,
    )
    assert built.ok and built.observation is not None, built.errors
    observation = built.observation
    inspection = {
        "ok": True,
        "errors": [],
        "normalization": normalized.model_dump(mode="json"),
        "parser": {
            "parser_id": observation.parser.parser_id,
            "family": observation.parser.family,
            "description": description,
            "parser_release": 1,
            "normalization_release": 1,
        },
        "field_metadata": [item.model_dump(mode="json") for item in metadata],
        "observation": observation.model_dump(mode="json"),
    }
    return observation, inspection


def main() -> None:
    for artifact in (TRACE, REPORT, DATABASE):
        artifact.unlink(missing_ok=True)
    observation, inspection = fixture_observation()
    service = FixtureTaxonomyService(observation, inspection)
    with TrajectoryRecorder(TRACE, {"smoke": "taxonomy_cisco_first_hit"}) as trajectory:
        result = agent.suggest(
            service,
            observation.parser.parser_id,
            observation.raw_evidence,
            create_case=True,
            allow_save=True,
            allow_publish=False,
            trajectory=trajectory,
            recursion_limit=140,
        )
        trace = trajectory.summary()
    case = result.get("case") or {}
    submitted = (case.get("form") or {}).get("submitted_result") or {}
    draft_id = (result.get("draft") or {}).get("draft_id")
    draft = service.get_draft(draft_id) if draft_id else None
    open_feedback = service.feedback("open")
    work = result.get("work") or {}
    definitions = work.get("mappings") or []
    rules = definitions[0].get("mappings", []) if len(definitions) == 1 else []
    targets = {rule.get("source"): rule.get("target") for rule in rules}
    event = (result.get("preview") or {}).get("event") or {}
    expected_fallbacks = {
        "acl_hit_first_hex": "0x6921d058",
        "acl_hit_last_hex": "0x00000000",
        "acl_hit_kind": "first_hit",
    }
    fallback_checks = {
        source: {
            "target": target,
            "value": event.get(target),
            "ok": isinstance(target, str) and target.startswith("datafield") and event.get(target) == value,
        }
        for source, value in expected_fallbacks.items()
        if (target := targets.get(source)) is not None
    }
    for source in expected_fallbacks.keys() - fallback_checks.keys():
        fallback_checks[source] = {"target": None, "value": None, "ok": False}
    for source, value in {"source_interface": "Outside", "destination_interface": "PUB_DMZ"}.items():
        target = targets.get(source)
        fallback_checks[source] = {
            "target": target,
            "value": event.get(target) if target else None,
            "ok": bool(target) and event.get(target) == value,
        }
    hit_count_target = targets.get("acl_hit_count")
    fallback_checks["acl_hit_count"] = {
        "target": hit_count_target,
        "value": event.get(hit_count_target) if hit_count_target else None,
        "ok": hit_count_target == "count.packets" and event.get(hit_count_target) == 1,
    }
    fallback_ok = all(check["ok"] for check in fallback_checks.values())
    semantic_checks = {
        "deny_status": event.get("status") == "success",
        "warning_importance": event.get("importance") == "medium",
        "deny_category": all(event.get(key) == value for key, value in {
            "category.generic": "Access",
            "category.high": "Authorization",
            "category.low": "Network",
        }.items()),
        "acl_subject": event.get("subject") == "rule" and event.get("subject.name") == "CSM_FW_ACL_",
        "acl_name_exactly_once": list(event.values()).count("CSM_FW_ACL_") == 1,
        "no_unknown_datafields": all(
            not str(key).startswith("datafield") or value != "Unknown" for key, value in event.items()
        ),
    }
    semantic_ok = all(semantic_checks.values())
    report = {
        "ok": bool(result.get("ok")) and fallback_ok and semantic_ok,
        "error": result.get("error"),
        "response": result.get("response"),
        "case_status": case.get("status"),
        "verdict": submitted.get("verdict"),
        "draft_id": draft_id,
        "draft_status": None if draft is None else draft["status"],
        "active_release": service.load_active().version,
        "research_id": result.get("research_id"),
        "model_metrics": result.get("model_metrics"),
        "open_feedback": open_feedback,
        "fallback_checks": fallback_checks,
        "semantic_checks": semantic_checks,
        "trace": trace,
        "result": result,
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    assert result.get("ok"), report
    assert case.get("status") == "submitted"
    assert submitted.get("verdict") == "new_mapping"
    assert draft_id and draft is not None and draft["status"] == "draft"
    assert service.load_active().version == 0, "smoke must not publish"
    assert open_feedback["total"] == 0, open_feedback
    assert fallback_ok, fallback_checks
    assert semantic_ok, semantic_checks
    print(json.dumps({key: value for key, value in report.items() if key != "result"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
