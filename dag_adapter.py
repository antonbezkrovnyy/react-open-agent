import os

import grok
import storage
from dag_registry import DAGRegistry
from dag_runner import execute_node, matching_bundles
from dag_schemas import CompositionEdge, GrokRevision, NodeRef, ParserBundle, ParserNode, ParserRevision


def register_family_grok(registry: DAGRegistry, patterns: list[dict]) -> dict[str, str]:
    by_name = {pattern["name"]: pattern for pattern in patterns}
    registered = {}
    visiting = set()

    def register(name: str) -> str:
        if name in registered:
            return registered[name]
        if name in visiting:
            raise ValueError(f"grok_dependency_cycle:{name}")
        if name not in by_name:
            raise ValueError(f"unknown_grok_dependency:{name}")
        visiting.add(name)
        item = by_name[name]
        dependencies = {
            dependency: register(dependency)
            for dependency in storage.grok_dependencies(item["definition"])
        }
        revision = registry.add_grok(GrokRevision(
            name=name,
            revision=1,
            definition=item["definition"],
            description=item["description"],
            positive_examples=item["positive_examples"],
            negative_examples=item["negative_examples"],
            dependencies=dependencies,
        ))
        visiting.remove(name)
        registered[name] = revision.revision_id
        return registered[name]

    for name in by_name:
        register(name)
    return registered


def reuse_envelope(
    registry: DAGRegistry,
    evidence: list[str],
    source: str,
    required_captures: set[str],
    expected_values: list[str],
) -> ParserRevision | None:
    candidates = []
    for revision in registry.revisions.values():
        if revision.node.role != "envelope":
            continue
        results = [execute_node(registry, revision, raw) for raw in evidence]
        if all(
            result["ok"]
            and required_captures <= result["captures"].keys()
            and result["captures"][source] == expected
            for result, expected in zip(results, expected_values, strict=True)
        ):
            candidates.append(revision)
    if len(candidates) != 1:
        return None
    revision = candidates[0]
    revision.evidence = list(dict.fromkeys([*revision.evidence, *evidence]))
    return revision


def adapt_family(registry: DAGRegistry, family: dict) -> list[dict]:
    family_id = family["family_id"]
    revision = family["revision"]
    record_schema = family["record_schema"]
    constraints = family["constraints"]
    evidence = family["evidence"]
    bundle_id = f"{family_id}@{revision}"

    if not family["layers"] or any(
        not pattern["positive_examples"] or not pattern["negative_examples"]
        for pattern in family["patterns"]
    ):
        node = ParserNode(node_id=f"compat:{family_id}@{revision}", role="message", semantic_family=family_id)
        parser_revision = registry.add_revision(ParserRevision(
            node=node,
            revision=revision,
            pattern=None,
            evidence=evidence,
        ))
        bundle = ParserBundle(
            bundle_id=bundle_id,
            semantic_family=family_id,
            revision=revision,
            nodes=[NodeRef(node_id=node.node_id, revision_id=parser_revision.revision_id)],
            evidence=evidence,
            record_schema=record_schema,
            constraints=constraints,
            compatibility={"family": family},
        )
        registry.add_bundle(bundle)
        return registry.publish_bundle(bundle_id)

    pattern_ids = register_family_grok(registry, family["patterns"])
    definitions = {
        pattern["name"]: pattern["definition"]
        for pattern in family["patterns"]
    }
    capture_fields = set()
    layers = family["layers"]
    for layer in layers:
        capture_fields.update(grok.compile_grok(layer["pattern"], definitions).groupindex)
    nodes = []
    links = []
    revisions = []
    current_inputs = evidence

    for index, layer in enumerate(layers):
        is_last = index == len(layers) - 1
        if index == 0:
            role = "envelope" if len(layers) > 1 else "message"
            node_id = f"envelope:{layer['name']}" if len(layers) > 1 else f"{family_id}/{layer['name']}"
        elif is_last:
            role = "message"
            node_id = f"{family_id}/{layer['name']}"
        else:
            role = "payload"
            node_id = f"{family_id}/{layer['name']}"
        node = ParserNode(node_id=node_id, role=role, semantic_family=family_id)
        direct_ids = {
            name: pattern_ids[name]
            for name in storage.grok_dependencies(layer["pattern"])
        }
        grok_ids = registry.grok_closure(direct_ids)
        parser_revision = None
        if index == 0 and len(layers) > 1:
            parser_revision = reuse_envelope(
                registry,
                current_inputs,
                layers[1]["source"],
                set(grok.compile_grok(layers[0]["pattern"], definitions).groupindex),
                [
                    grok.run_grok(layers[0]["pattern"], raw, definitions)["captures"][layers[1]["source"]]
                    for raw in current_inputs
                ],
            )
        if parser_revision is None:
            parser_revision = registry.add_revision(ParserRevision(
                node=node,
                revision=revision,
                pattern=layer["pattern"],
                grok=grok_ids,
                record_schema=record_schema if is_last else [],
                constraints=constraints if is_last else [],
                evidence=current_inputs,
            ))
        revisions.append(parser_revision)
        nodes.append(NodeRef(
            node_id=parser_revision.node.node_id,
            revision_id=parser_revision.revision_id,
        ))

        if not is_last:
            next_source = layers[index + 1]["source"]
            next_inputs = []
            for raw in current_inputs:
                result = execute_node(registry, parser_revision, raw)
                if not result["ok"]:
                    return [{
                        "error": "flat_adapter_layer_failed",
                        "family_id": family_id,
                        "revision": revision,
                        "layer": layer["name"],
                        "raw": raw,
                        "parser_error": result["error"],
                    }]
                if next_source not in result["captures"]:
                    return [{
                        "error": "flat_adapter_missing_source",
                        "family_id": family_id,
                        "revision": revision,
                        "source": next_source,
                        "raw": raw,
                    }]
                next_inputs.append(result["captures"][next_source])
            links.append((nodes[-1], next_source))
            current_inputs = next_inputs

    bundle_nodes = []
    bundle_links = []
    for index, (node, parser_revision) in enumerate(zip(nodes, revisions)):
        bundle_nodes.append(node)
        if index < len(links):
            source = links[index][1]
            if len(layers) == 2 and index == 0:
                owner = ParserNode(node_id=family_id, role="payload", semantic_family=family_id)
                owner_revision = registry.add_revision(ParserRevision(
                    node=owner,
                    revision=revision,
                    pattern=None,
                    evidence=current_inputs,
                ))
                owner_ref = NodeRef(node_id=owner.node_id, revision_id=owner_revision.revision_id)
                bundle_links.append(CompositionEdge(
                    parent=node,
                    child=owner_ref,
                    source=source,
                ))
                bundle_nodes.append(owner_ref)
                bundle_links.append(CompositionEdge(
                    parent=owner_ref,
                    child=nodes[index + 1],
                    source="$input",
                ))
            else:
                bundle_links.append(CompositionEdge(
                    parent=node,
                    child=nodes[index + 1],
                    source=source,
                ))
    bundle = ParserBundle(
        bundle_id=bundle_id,
        semantic_family=family_id,
        revision=revision,
        nodes=bundle_nodes,
        links=bundle_links,
        evidence=evidence,
        record_schema=record_schema,
        constraints=constraints,
        capture_fields=sorted(capture_fields),
    )
    registry.add_bundle(bundle)
    return registry.publish_bundle(bundle_id)


def build_dag_registry() -> tuple[DAGRegistry, list[dict]]:
    registry = DAGRegistry()
    issues = []
    for item in storage.list_parser_revisions():
        if item.get("target", "research") != "research":
            continue
        saved = storage.get_family(item["family_id"], item["revision"])
        if not saved["ok"]:
            continue
        try:
            issues.extend(adapt_family(registry, saved["family"]))
        except Exception as error:
            issues.append({
                "error": "flat_adapter_failed",
                "family_id": item["family_id"],
                "revision": item["revision"],
                "message": f"{type(error).__name__}: {error}",
            })
    return registry, issues


_CACHE_KEY = None
_CACHE_REGISTRY = None
_CACHE_ISSUES = []


def cached_dag_registry() -> tuple[DAGRegistry, list[dict]]:
    global _CACHE_KEY, _CACHE_REGISTRY, _CACHE_ISSUES
    key = (
        os.getenv("RESEARCH_DB", "research/log_research.db"),
        tuple(sorted(
            (item["family_id"], item["revision"])
            for item in storage.list_parser_revisions()
        )),
    )
    if key != _CACHE_KEY:
        _CACHE_REGISTRY, _CACHE_ISSUES = build_dag_registry()
        _CACHE_KEY = key
    return _CACHE_REGISTRY, _CACHE_ISSUES


def matching_parsers(raw: str, allow_partial: bool = False) -> list[dict]:
    registry, issues = cached_dag_registry()
    if issues and not allow_partial:
        raise RuntimeError(f"DAG adapter issues: {issues}")
    return matching_bundles(registry, raw)


def diagnose_grok_revision(name: str, input_value: str, revision_id: str | None = None) -> dict:
    registry, issues = cached_dag_registry()
    if issues:
        return {"status": "adapter_error", "error": "dag_adapter_failed", "details": issues}
    from dag_runner import diagnose_grok

    revision_ids = (
        [revision_id]
        if revision_id is not None
        else [item.revision_id for item in registry.grok.values() if item.name == name]
    )
    if not revision_ids:
        return {"status": "not_found", "name": name}
    return {
        "status": "ok",
        "matches": [
            diagnose_grok(registry, item, input_value)
            for item in revision_ids
        ],
    }


def diagnose(raw: str, family_id: str | None = None, revision: int | None = None) -> dict:
    registry, issues = cached_dag_registry()
    if issues:
        return {"status": "adapter_error", "error": "dag_adapter_failed", "details": issues}
    bundle_ids = None
    if family_id is not None:
        if revision is None:
            revision = max(
                bundle.revision
                for bundle in registry.bundles.values()
                if bundle.semantic_family == family_id
            )
        bundle_ids = [f"{family_id}@{revision}"]
    from dag_runner import diagnose as diagnose_bundles

    return diagnose_bundles(registry, raw, bundle_ids=bundle_ids)


def parser_neighborhood(family_id: str, revision: int, depth: int = 1) -> dict:
    registry, issues = cached_dag_registry()
    if issues:
        return {"ok": False, "error": "dag_adapter_failed", "details": issues}
    bundle_id = f"{family_id}@{revision}"
    bundle = registry.bundles.get(bundle_id)
    if bundle is None:
        return {"ok": False, "error": "not_found", "family_id": family_id, "revision": revision}
    result = registry.node_neighborhood(bundle.nodes[-1], depth=depth)
    result.update({
        "ok": True,
        "bundle_id": bundle_id,
        "bundle_path": [
            {
                "node_id": node.node_id,
                "revision_id": node.revision_id,
                "role": registry.revisions[node.revision_id].node.role,
            }
            for node in bundle.nodes
        ],
        "related_bundles": [
            item.bundle_id
            for item in registry.bundles.values()
            if item.semantic_family == family_id
        ],
    })
    return result


def grok_neighborhood(name: str, revision_id: str | None = None, depth: int = 1) -> dict:
    registry, issues = cached_dag_registry()
    if issues:
        return {"ok": False, "error": "dag_adapter_failed", "details": issues}
    revision_ids = (
        [revision_id]
        if revision_id is not None
        else [item.revision_id for item in registry.grok.values() if item.name == name]
    )
    if not revision_ids:
        return {"ok": False, "error": "not_found", "name": name}
    try:
        return {
            "ok": True,
            "matches": [
                registry.grok_neighborhood(item, depth=depth)
                for item in revision_ids
            ],
        }
    except KeyError:
        return {"ok": False, "error": "not_found", "name": name, "revision_id": revision_id}
