import grok
import pipeline
import runtime
import storage
from schemas import FieldConstraint, GrokPattern, Observation, ParserResult, RecordField


GENERIC_VALUE_TYPES = {"string", "text", "free_text", "unknown", "opaque", "message"}
STRUCTURED_TERMINAL_FORMATS = {"json", "cef", "csv", "kv", "ip_port", "via_suffix"}
BROAD_DEFINITIONS = {".*", ".+"}


def broad_capture_issues(family: dict, captures: dict[str, str]) -> list[dict]:
    layers = family.get("layers", [])
    if len(layers) != 1 or layers[0].get("pattern") is None:
        return []
    definitions = {
        pattern["name"]: pattern["definition"]
        for pattern in family.get("patterns", [])
    }
    generic_fields = {
        field["name"]
        for field in family["record_schema"]
        if field["type"].lower() in GENERIC_VALUE_TYPES
    }
    issues = []
    for reference in grok.GROK_REFERENCE.finditer(layers[0]["pattern"]):
        capture = reference.group(2)
        name = reference.group(1)
        if capture not in generic_fields:
            continue
        definition = definitions.get(name)
        broad = (
            definition is not None
            and definition.strip("^$") in BROAD_DEFINITIONS
        ) or name == "GREEDYDATA"
        if broad:
            issues.append({
                "error": "structured_terminal_bypass",
                "reason": "broad_terminal_capture",
                "field": capture,
                "pattern": name,
                "definition": definition or name,
                "candidates": pipeline.probe_format(captures.get(capture, ""))["candidates"],
            })
    return issues


def extraction_quality_issues(family: dict, captures: dict[str, str]) -> list[dict]:
    intermediate_sources = {
        layer["source"]
        for layer in family.get("layers", [])[1:]
    }
    intermediate_sources.update(
        stage["source"].rsplit(".", 1)[-1]
        for stage in family.get("stages", [])[1:]
    )
    issues = broad_capture_issues(family, captures)
    structured_codecs = {"cef", "csv", "kv"}
    codec_extracted = any(
        stage.get("codec") in structured_codecs
        for stage in family.get("stages", [])
    )
    terminal_formats = STRUCTURED_TERMINAL_FORMATS - structured_codecs if codec_extracted else STRUCTURED_TERMINAL_FORMATS
    for field in family["record_schema"]:
        name = field["name"]
        if name in intermediate_sources:
            continue
        if name in {"raw", "residual"} or field["type"].lower() not in GENERIC_VALUE_TYPES:
            continue
        value = captures.get(name)
        if not value:
            continue
        candidates = [
            candidate
            for candidate in pipeline.probe_format(value)["candidates"]
            if candidate["format"] in terminal_formats
        ]
        if candidates:
            issues.append({
                "error": "structured_terminal_bypass",
                "field": name,
                "value": value,
                "candidates": candidates,
            })
    return issues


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
        issues.extend(extraction_quality_issues(family, parser_result.captures))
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
