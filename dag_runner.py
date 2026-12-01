import grok
import registry_quality
import runtime
from dag_schemas import GrokAttempt, GrokDiagnosis, NodeAttempt, NodeDiagnosis, NodeRef, ParserBundle, ParserRevision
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
            for raw in existing.evidence:
                if execute_bundle(registry, candidate, raw)["ok"]:
                    issues.append({
                        "direction": "candidate_matches_sibling_evidence",
                        "bundle_id": existing.bundle_id,
                        "node_id": existing_node.node_id,
                        "raw": raw,
                    })
            for raw in candidate.evidence:
                if execute_bundle(registry, existing, raw)["ok"]:
                    issues.append({
                        "direction": "sibling_matches_candidate_evidence",
                        "bundle_id": existing.bundle_id,
                        "node_id": existing_node.node_id,
                        "raw": raw,
                    })
    return issues


def bundle_quality_issues(registry, bundle: ParserBundle, result: dict) -> list[dict]:
    if bundle.compatibility is not None:
        return registry_quality.extraction_quality_issues(
            bundle.compatibility["family"],
            result["captures"],
        )
    patterns = []
    for node in bundle.nodes:
        revision = registry.revisions[node.revision_id]
        patterns.extend(
            {"name": name, "definition": definition}
            for name, definition in registry.grok_definitions(revision.grok).items()
        )
    layers = [{
        "source": "$raw",
        "pattern": registry.revisions[bundle.nodes[0].revision_id].pattern,
    }]
    layers.extend(
        {
            "source": link.source,
            "pattern": registry.revisions[link.child.revision_id].pattern,
        }
        for link in bundle.links
    )
    family = {
        "record_schema": [
            field.model_dump(mode="json")
            for field in bundle.record_schema
        ],
        "patterns": patterns,
        "layers": layers,
        "stages": [],
    }
    return registry_quality.extraction_quality_issues(family, result["captures"])


def matching_bundles(registry, raw: str) -> list[dict]:
    matches = {}
    for bundle in registry.published_bundles():
        result = execute_bundle(registry, bundle, raw)
        if not result["ok"] or bundle_quality_issues(registry, bundle, result):
            continue
        signature = tuple((node.node_id, node.revision_id) for node in bundle.nodes)
        if signature in matches and matches[signature]["revision"] >= bundle.revision:
            continue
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


def diagnose_grok(registry, revision_id: str, input_value: str) -> dict:
    revision = registry.grok[revision_id]
    definitions = registry.grok_definitions(
        registry.grok_closure({revision.name: revision_id})
    )
    result = grok.diagnose_dependencies(revision.definition, input_value, definitions)
    if result["ok"]:
        return GrokDiagnosis(
            status="matched",
            name=revision.name,
            revision_id=revision_id,
            input=input_value,
        ).model_dump()

    attempt = GrokAttempt(
        name=revision.name,
        revision_id=revision_id,
        input=input_value,
        status="failed",
        error=result["error"],
        captures=result["captures"],
        matched=result["matched"],
        residual=result["residual"],
        partial=result["partial"],
        span=result["span"],
    )
    if not grok.GROK_REFERENCE.search(revision.definition):
        attempt.confidence = "confirmed"
    attempts = [attempt]
    failing_path = [revision.name]
    dependency_name = result.get("name")
    if not dependency_name or dependency_name not in revision.dependencies:
        return GrokDiagnosis(
            status="failed",
            name=revision.name,
            revision_id=revision_id,
            input=input_value,
            attempts=attempts,
            failing_path=failing_path,
        ).model_dump()

    exact_reference = revision.definition in {
        f"%{{{dependency_name}}}",
        f"%{{{dependency_name}:{result.get('capture')}}}",
    }
    if exact_reference:
        attempt.confidence = "confirmed"
        return GrokDiagnosis(
            status="failed",
            name=revision.name,
            revision_id=revision_id,
            input=input_value,
            attempts=attempts,
            failing_path=failing_path,
        ).model_dump()

    candidate_inputs = []
    capture = result.get("capture")
    if capture and result["captures"].get(capture):
        candidate_inputs.append(result["captures"][capture])
    if result["residual"]:
        candidate_inputs.extend([result["residual"], result["residual"].lstrip()])
    if not candidate_inputs:
        candidate_inputs.append(input_value)
    candidate_inputs = list(dict.fromkeys(candidate_inputs))

    for candidate in candidate_inputs:
        if grok.run_grok(f"%{{{dependency_name}}}", candidate, definitions)["ok"]:
            return GrokDiagnosis(
                status="failed",
                name=revision.name,
                revision_id=revision_id,
                input=input_value,
                attempts=attempts,
                failing_path=failing_path,
            ).model_dump()

    child = diagnose_grok(
        registry,
        revision.dependencies[dependency_name],
        candidate_inputs[0],
    )
    attempts.extend(child["attempts"])
    failing_path.extend(child["failing_path"])
    return GrokDiagnosis(
        status="failed",
        name=revision.name,
        revision_id=revision_id,
        input=input_value,
        attempts=attempts,
        failing_path=failing_path,
    ).model_dump()


def failed_bundle_diagnosis(registry, bundle: ParserBundle, raw: str) -> NodeDiagnosis:
    result = execute_bundle(registry, bundle, raw)
    trace = result["trace"]
    failed_index = next(
        (
            index
            for index, node in enumerate(bundle.nodes)
            if node.node_id == result["failed_layer"]
        ),
        len(trace) - 1,
    )
    failed_index = max(0, min(failed_index, len(bundle.nodes) - 1))
    failed_node = bundle.nodes[failed_index]
    failed_trace = trace[failed_index] if failed_index < len(trace) else None
    parent = bundle.nodes[failed_index - 1] if failed_index > 0 else None
    if failed_trace is not None and "source" in failed_trace and "input" in failed_trace:
        input_path = failed_trace["source"]
        input_value = failed_trace["input"]
        if input_path == "$input":
            for link_index in range(failed_index - 2, -1, -1):
                candidate_source = bundle.links[link_index].source
                if candidate_source != "$input":
                    input_path = candidate_source
                    break
    elif failed_index == 0:
        input_path = "$raw"
        input_value = raw
    else:
        link = bundle.links[failed_index - 1]
        input_path = link.source
        previous = trace[failed_index - 1]
        if link.source == "$input":
            input_value = previous["input"]
        else:
            input_value = previous["captures"].get(link.source, "")
    parent_captures = {}
    for item in trace[:failed_index]:
        parent_captures.update(item["captures"])

    revision = registry.revisions[failed_node.revision_id]
    prefix = None
    grok_diagnostics = []
    if revision.pattern is not None and bundle.compatibility is None:
        prefix = grok.diagnose_pattern(
            revision.pattern,
            input_value,
            registry.grok_definitions(registry.grok_closure(revision.grok)),
        )
        references = list(grok.GROK_REFERENCE.finditer(revision.pattern))
        exact_single_reference = (
            len(references) == 1
            and references[0].span() == (0, len(revision.pattern))
        )
        can_isolate_atom = exact_single_reference or (
            prefix is not None
            and prefix["ok"]
            and bool(prefix["residual"])
        )
        if can_isolate_atom:
            for reference in references:
                name = reference.group(1)
                if name not in revision.grok:
                    continue
                diagnosis = diagnose_grok(registry, revision.grok[name], input_value)
                if diagnosis["status"] == "failed":
                    grok_diagnostics.append(diagnosis)
    attempt = NodeAttempt(
        bundle_id=bundle.bundle_id,
        node_id=failed_node.node_id,
        revision_id=failed_node.revision_id,
        status="failed",
        error=result["error"],
        captures=result["captures"],
        matched=prefix["matched"] if prefix else "",
        residual=prefix["residual"] if prefix else result["residual"],
        partial=prefix["partial"] if prefix else False,
        span=prefix["span"] if prefix else None,
        issues=result["issues"],
    )
    return NodeDiagnosis(
        status="failed",
        raw=raw,
        bundle_id=bundle.bundle_id,
        depth=failed_index,
        parent=parent,
        failed_node=failed_node,
        input_path=input_path,
        input_value=input_value,
        parent_captures=parent_captures,
        attempts=[attempt],
        grok=grok_diagnostics,
    )


def diagnose(registry, raw: str, bundle_ids: list[str] | None = None) -> dict:
    candidates = (
        [registry.bundles[bundle_id] for bundle_id in bundle_ids]
        if bundle_ids is not None
        else registry.published_bundles()
    )
    for bundle in candidates:
        result = execute_bundle(registry, bundle, raw)
        if result["ok"]:
            failed_node = bundle.nodes[-1]
            parent = bundle.nodes[-2] if len(bundle.nodes) > 1 else None
            return NodeDiagnosis(
                status="matched",
                raw=raw,
                bundle_id=bundle.bundle_id,
                depth=len(bundle.nodes) - 1,
                parent=parent,
                failed_node=failed_node,
                input_path="$raw",
                input_value=raw,
                parent_captures=result["captures"],
                result=result,
            ).model_dump()

    failures = [failed_bundle_diagnosis(registry, bundle, raw) for bundle in candidates]
    if not failures:
        return NodeDiagnosis(
            status="failed",
            raw=raw,
            bundle_id="unmatched",
            depth=0,
            parent=None,
            failed_node=NodeRef(node_id="unknown", revision_id="unknown"),
            input_path="$raw",
            input_value=raw,
        ).model_dump()
    best = max(failures, key=lambda item: item.depth)
    attempts = []
    for bundle in candidates:
        for index, node in enumerate(bundle.nodes):
            if index != best.depth:
                continue
            if best.parent is None and index == 0:
                attempts.extend(failed_bundle_diagnosis(registry, bundle, raw).attempts)
            elif index > 0 and bundle.nodes[index - 1] == best.parent:
                attempts.extend(failed_bundle_diagnosis(registry, bundle, raw).attempts)
    unique = {}
    for attempt in attempts:
        unique[(attempt.bundle_id, attempt.revision_id)] = attempt
    best.attempts = list(unique.values())
    return best.model_dump()
