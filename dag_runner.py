import grok
import runtime
from dag_schemas import ParserBundle, ParserRevision
from schemas import ParserResult


def execute_node(registry, revision: ParserRevision, input_value: str) -> dict:
    if revision.pattern is None:
        return {
            "ok": True,
            "captures": {},
            "matched": input_value,
            "residual": "",
            "error": None,
        }
    definitions = registry.grok_definitions(registry.grok_closure(revision.grok))
    return grok.run_grok(revision.pattern, input_value, definitions)


def execute_bundle(registry, bundle: ParserBundle, raw: str) -> dict:
    if bundle.compatibility is not None:
        result = runtime.execute_family(bundle.compatibility["family"], raw)
        parser_result = ParserResult.model_validate(result)
        validation = grok.validate_result(
            parser_result,
            bundle.record_schema,
            bundle.constraints,
        )
        return {
            "ok": validation["ok"],
            "captures": parser_result.captures,
            "residual": parser_result.residual,
            "error": parser_result.error,
            "failed_layer": parser_result.failed_layer,
            "trace": parser_result.trace,
            "issues": validation["issues"],
        }

    captures = {}
    trace = []
    current_input = raw
    for index, node in enumerate(bundle.nodes):
        revision = registry.revisions[node.revision_id]
        source = "$raw" if index == 0 else bundle.links[index - 1].source
        result = execute_node(registry, revision, current_input)
        trace.append({
            "node_id": revision.node.node_id,
            "revision_id": revision.revision_id,
            "role": revision.node.role,
            "source": source,
            "input": current_input,
            **result,
        })
        if not result["ok"]:
            return {
                "ok": False,
                "captures": captures,
                "residual": current_input,
                "error": result["error"],
                "failed_layer": revision.node.node_id,
                "trace": trace,
                "issues": [result["error"]],
            }
        captures.update(result["captures"])
        if index == len(bundle.nodes) - 1:
            break
        link = bundle.links[index]
        if link.constraints:
            dispatch = grok.validate_result(
                ParserResult(ok=True, captures=captures, residual=""),
                [],
                link.constraints,
            )
            if not dispatch["ok"]:
                return {
                    "ok": False,
                    "captures": captures,
                    "residual": current_input,
                    "error": "dispatch_constraint_failed",
                    "failed_layer": link.child.node_id,
                    "trace": trace,
                    "issues": dispatch["issues"],
                }
        if link.source == "$input":
            next_input = current_input
        else:
            next_input = result["captures"].get(link.source) or captures.get(link.source)
            if next_input is None:
                return {
                    "ok": False,
                    "captures": captures,
                    "residual": current_input,
                    "error": f"missing_source_capture:{link.source}",
                    "failed_layer": link.child.node_id,
                    "trace": trace,
                    "issues": [f"missing_source_capture:{link.source}"],
                }
        current_input = next_input

    if bundle.capture_fields or bundle.record_schema:
        output_fields = set(bundle.capture_fields) | {
            field.name
            for field in bundle.record_schema
            if field.name not in {"raw", "residual"}
        }
        captures = {
            name: value
            for name, value in captures.items()
            if name in output_fields
        }
    parser_result = ParserResult(ok=True, captures=captures, residual="", trace=trace)
    validation = grok.validate_result(
        parser_result,
        bundle.record_schema,
        bundle.constraints,
    )
    return {
        "ok": validation["ok"],
        "captures": captures,
        "residual": "",
        "error": None if validation["ok"] else "bundle_validation_failed",
        "failed_layer": None if validation["ok"] else bundle.nodes[-1].node_id,
        "trace": trace,
        "issues": validation["issues"],
    }


def sibling_overlap_issues(registry, candidate: ParserBundle) -> list[dict]:
    if candidate.compatibility is not None:
        return []
    issues = []
    for existing in registry.published_bundles():
        if (
            existing.bundle_id == candidate.bundle_id
            or existing.semantic_family == candidate.semantic_family
            or existing.compatibility is not None
        ):
            continue
        for index, candidate_node in enumerate(candidate.nodes):
            if index >= len(existing.nodes):
                continue
            existing_node = existing.nodes[index]
            if candidate_node.revision_id == existing_node.revision_id:
                continue
            if index > 0 and candidate.nodes[index - 1].revision_id != existing.nodes[index - 1].revision_id:
                continue
            candidate_revision = registry.revisions[candidate_node.revision_id]
            existing_revision = registry.revisions[existing_node.revision_id]
            if candidate_revision.pattern is None or existing_revision.pattern is None:
                continue
            for raw in existing_revision.evidence:
                if execute_node(registry, candidate_revision, raw)["ok"]:
                    issues.append({
                        "direction": "candidate_matches_sibling_evidence",
                        "bundle_id": existing.bundle_id,
                        "node_id": existing_node.node_id,
                        "raw": raw,
                    })
            for raw in candidate_revision.evidence:
                if execute_node(registry, existing_revision, raw)["ok"]:
                    issues.append({
                        "direction": "sibling_matches_candidate_evidence",
                        "bundle_id": existing.bundle_id,
                        "node_id": existing_node.node_id,
                        "raw": raw,
                    })
    return issues


def matching_bundles(registry, raw: str) -> list[dict]:
    matches = {}
    for bundle in registry.published_bundles():
        result = execute_bundle(registry, bundle, raw)
        if not result["ok"]:
            continue
        signature = tuple((node.node_id, node.revision_id) for node in bundle.nodes)
        matches[signature] = {
            "family_id": bundle.semantic_family,
            "revision": bundle.revision,
            "bundle_id": bundle.bundle_id,
            "captures": len(result["captures"]),
            "result": result,
        }
    latest_revisions = {}
    for bundle in registry.published_bundles():
        latest_revisions[bundle.semantic_family] = max(
            bundle.revision,
            latest_revisions.get(bundle.semantic_family, 0),
        )
    latest = [
        item
        for item in matches.values()
        if item["revision"] == latest_revisions[item["family_id"]]
    ]
    return latest or list(matches.values())
