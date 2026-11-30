import grok
import runtime
import storage
from schemas import FieldConstraint, GrokPattern, Observation, ParserResult, RecordField


def evaluate_family(family: dict, observations: list[Observation]) -> dict:
    record_schema = [RecordField.model_validate(field) for field in family["record_schema"]]
    constraints = [FieldConstraint.model_validate(rule) for rule in family["constraints"]]
    results = []
    for index, observation in enumerate(observations, 1):
        if not observation.raw:
            results.append({
                "observation": index,
                "ok": False,
                "issues": ["invalid_observation: raw не должен быть пустой строкой"],
            })
            continue
        try:
            parser_result = ParserResult.model_validate(runtime.execute_family(family, observation.raw))
        except Exception as error:
            results.append({
                "observation": index,
                "ok": False,
                "raw": observation.raw,
                "issues": [f"parser_exception:{type(error).__name__}:{error}"],
            })
            continue
        validation = grok.validate_result(parser_result, record_schema, constraints)
        issues = list(validation["issues"])
        for name, expected in observation.expected.items():
            actual = parser_result.captures.get(name)
            if actual != str(expected):
                issues.append(f"capture_mismatch:{name}:expected={expected}:actual={actual}")
        results.append({
            "observation": index,
            "ok": not issues,
            "raw": observation.raw,
            "captures": parser_result.captures,
            "residual": parser_result.residual,
            "failed_layer": parser_result.failed_layer,
            "issues": issues,
        })
    return {"ok": bool(results) and all(item["ok"] for item in results), "results": results}


def cross_family_issues(candidate: dict, evidence: list[str], per_revision_limit: int = 3) -> list[dict]:
    candidate_observations = [Observation(raw=raw) for raw in evidence]
    issues = []
    for item in storage.list_parser_revisions():
        family_id = item["family_id"]
        revision = item["revision"]
        if family_id == candidate["family_id"] or item.get("target", "research") != "research":
            continue
        saved = storage.get_family(family_id, revision)
        if not saved["ok"]:
            continue
        existing = saved["family"]
        existing_observations = [
            Observation(raw=raw)
            for raw in existing["evidence"][:per_revision_limit]
        ]
        candidate_evaluation = evaluate_family(candidate, existing_observations)
        for result in candidate_evaluation["results"]:
            if result["ok"]:
                issues.append({
                    "direction": "candidate_matches_existing_evidence",
                    "family_id": family_id,
                    "revision": revision,
                    "raw": result["raw"],
                    "captures": result["captures"],
                })
        existing_evaluation = evaluate_family(existing, candidate_observations)
        for result in existing_evaluation["results"]:
            if result["ok"]:
                issues.append({
                    "direction": "existing_matches_candidate_evidence",
                    "family_id": family_id,
                    "revision": revision,
                    "raw": result["raw"],
                    "captures": result["captures"],
                })
    return issues


def grok_registry_issues() -> list[str]:
    patterns = [
        GrokPattern.model_validate({
            key: value
            for key, value in item.items()
            if key in GrokPattern.model_fields
        })
        for item in storage.list_grok()
    ]
    return grok.validate_patterns(patterns)
