import hashlib
import json

import grok
from dag_schemas import CompositionEdge, GrokRevision, NodeRef, ParserBundle, ParserRevision
from schemas import GrokPattern


def canonical_hash(payload: object) -> str:
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def grok_revision_id(name: str, definition: str, dependencies: dict[str, str]) -> str:
    return canonical_hash({
        "name": name,
        "definition": definition,
        "dependencies": dependencies,
    })


def parser_revision_id(revision: ParserRevision) -> str:
    return canonical_hash({
        "node_id": revision.node.node_id,
        "pattern": revision.pattern,
        "grok": revision.grok,
        "record_schema": [field.model_dump(mode="json") for field in revision.record_schema],
        "constraints": [rule.model_dump(mode="json") for rule in revision.constraints],
    })


def validate_grok_dag(revisions: list[GrokRevision]) -> None:
    by_id = {revision.revision_id: revision for revision in revisions}
    if len(by_id) != len(revisions):
        raise ValueError("duplicate_grok_revision_id")
    for revision in revisions:
        for dependency in revision.dependencies.values():
            if dependency not in by_id:
                raise ValueError(f"unknown_grok_dependency:{revision.name}:{dependency}")

    visiting = set()
    visited = set()

    def visit(revision_id: str) -> None:
        if revision_id in visiting:
            raise ValueError(f"grok_dependency_cycle:{revision_id}")
        if revision_id in visited:
            return
        visiting.add(revision_id)
        for dependency in by_id[revision_id].dependencies.values():
            visit(dependency)
        visiting.remove(revision_id)
        visited.add(revision_id)

    for revision_id in by_id:
        visit(revision_id)


class DAGRegistry:
    def __init__(self):
        self.grok: dict[str, GrokRevision] = {}
        self.revisions: dict[str, ParserRevision] = {}
        self.edges: dict[str, list[CompositionEdge]] = {}
        self.bundles: dict[str, ParserBundle] = {}

    def add_grok(self, revision: GrokRevision) -> GrokRevision:
        if not revision.revision_id:
            revision = revision.model_copy(update={
                "revision_id": grok_revision_id(revision.name, revision.definition, revision.dependencies)
            })
        existing = self.grok.get(revision.revision_id)
        if existing:
            return existing
        candidates = [*self.grok.values(), revision]
        validate_grok_dag(candidates)
        self.grok[revision.revision_id] = revision.model_copy(deep=True)
        return self.grok[revision.revision_id]

    def add_revision(self, revision: ParserRevision) -> ParserRevision:
        if not revision.revision_id:
            revision = revision.model_copy(update={"revision_id": parser_revision_id(revision)})
        existing = self.revisions.get(revision.revision_id)
        if existing:
            merged_evidence = list(dict.fromkeys([*existing.evidence, *revision.evidence]))
            existing.evidence = merged_evidence
            return existing
        for revision_id in revision.grok.values():
            if revision_id not in self.grok:
                raise ValueError(f"unknown_parser_grok_dependency:{revision.node.node_id}:{revision_id}")
        self.revisions[revision.revision_id] = revision.model_copy(deep=True)
        return self.revisions[revision.revision_id]

    def add_edge(self, edge: CompositionEdge) -> CompositionEdge:
        if edge.parent.revision_id not in self.revisions:
            raise ValueError(f"unknown_edge_parent:{edge.parent.revision_id}")
        if edge.child.revision_id not in self.revisions:
            raise ValueError(f"unknown_edge_child:{edge.child.revision_id}")
        edges = self.edges.setdefault(edge.parent.revision_id, [])
        if edge not in edges:
            edges.append(edge.model_copy(deep=True))
        return edge

    def add_bundle(self, bundle: ParserBundle) -> ParserBundle:
        existing = self.bundles.get(bundle.bundle_id)
        if existing:
            return existing
        for node in bundle.nodes:
            if node.revision_id not in self.revisions:
                raise ValueError(f"unknown_bundle_node:{node.revision_id}")
        for link in bundle.links:
            self.add_edge(link)
        self.bundles[bundle.bundle_id] = bundle.model_copy(deep=True)
        return self.bundles[bundle.bundle_id]

    def publish_bundle(self, bundle_id: str) -> list[dict]:
        from dag_runner import bundle_quality_issues, execute_bundle, sibling_overlap_issues

        bundle = self.bundles[bundle_id]
        if bundle.status == "published":
            return []
        issues = []
        for raw in bundle.evidence:
            result = execute_bundle(self, bundle, raw)
            if not result["ok"]:
                issues.append({
                    "error": "bundle_evidence_failed",
                    "bundle_id": bundle_id,
                    "raw": raw,
                    "parser_error": result["error"],
                    "issues": result.get("issues", []),
                })
            quality_issues = bundle_quality_issues(self, bundle, result)
            if quality_issues:
                issues.append({
                    "error": "structured_terminal_bypass",
                    "bundle_id": bundle_id,
                    "raw": raw,
                    "details": quality_issues,
                })
        issues.extend(sibling_overlap_issues(self, bundle))
        if issues:
            bundle.status = "draft"
            return issues
        bundle.status = "published"
        return []

    def grok_definitions(self, revision_ids: dict[str, str]) -> dict[str, str]:
        definitions = {}
        for name, revision_id in revision_ids.items():
            revision = self.grok[revision_id]
            if name in definitions and definitions[name] != revision.definition:
                raise ValueError(f"conflicting_grok_revisions:{name}")
            definitions[name] = revision.definition
        return definitions

    def grok_closure(self, revision_ids: dict[str, str]) -> dict[str, str]:
        closure = {}

        def add(revision_id: str) -> None:
            revision = self.grok[revision_id]
            if revision.name in closure:
                if closure[revision.name] != revision_id:
                    raise ValueError(f"conflicting_grok_revisions:{revision.name}")
                return
            closure[revision.name] = revision_id
            for dependency in revision.dependencies.values():
                add(dependency)

        for revision_id in revision_ids.values():
            add(revision_id)
        return closure

    def grok_issues(self) -> list[str]:
        validate_grok_dag(list(self.grok.values()))
        issues = []
        for revision in self.grok.values():
            dependency_ids = self.grok_closure({revision.name: revision.revision_id})
            definitions = self.grok_definitions(dependency_ids)
            pattern = GrokPattern(
                name=revision.name,
                definition=revision.definition,
                description=revision.description,
                positive_examples=revision.positive_examples,
                negative_examples=revision.negative_examples,
            )
            issues.extend(grok.validate_patterns([pattern], definitions=definitions))
        return issues

    def grok_neighborhood(self, revision_id: str, depth: int = 1) -> dict:
        center = self.grok[revision_id]
        parents = [
            revision
            for revision in self.grok.values()
            if revision_id in revision.dependencies.values()
        ]
        children = [self.grok[item] for item in center.dependencies.values()]
        descendants = []
        seen = {revision_id}
        frontier = [revision_id]
        for _ in range(max(1, min(depth, 3))):
            next_frontier = []
            for current_id in frontier:
                for dependency in self.grok[current_id].dependencies.values():
                    if dependency not in seen:
                        seen.add(dependency)
                        descendants.append(self.grok[dependency])
                        next_frontier.append(dependency)
            frontier = next_frontier
        parent_ids = {revision.revision_id for revision in parents}
        siblings = [
            revision
            for revision in self.grok.values()
            if revision.revision_id != revision_id
            and parent_ids.intersection(revision.dependencies.values())
        ]
        bundles = [
            bundle.bundle_id
            for bundle in self.bundles.values()
            if any(
                revision_id in self.grok_closure(self.revisions[node.revision_id].grok).values()
                for node in bundle.nodes
            )
        ]

        def summary(revision: GrokRevision) -> dict:
            return {
                "name": revision.name,
                "revision": revision.revision,
                "revision_id": revision.revision_id,
                "definition": revision.definition,
                "description": revision.description,
            }

        return {
            "center": summary(center),
            "parents": [summary(revision) for revision in parents],
            "children": [summary(revision) for revision in children],
            "descendants": [summary(revision) for revision in descendants],
            "siblings": [summary(revision) for revision in siblings],
            "variants": [
                summary(revision)
                for revision in self.grok.values()
                if revision.name == center.name and revision.revision_id != revision_id
            ],
            "bundles": bundles,
        }

    def node_neighborhood(self, center: NodeRef, depth: int = 1) -> dict:
        revision = self.revisions[center.revision_id]
        parents = [
            edge
            for edges in self.edges.values()
            for edge in edges
            if edge.child == center
        ]
        children = self.edges.get(center.revision_id, [])
        descendants = []
        seen = {center.revision_id}
        frontier = [center.revision_id]
        for _ in range(max(1, min(depth, 3))):
            next_frontier = []
            for current_id in frontier:
                for edge in self.edges.get(current_id, []):
                    if edge.child.revision_id not in seen:
                        seen.add(edge.child.revision_id)
                        descendants.append(edge)
                        next_frontier.append(edge.child.revision_id)
            frontier = next_frontier
        siblings = []
        for parent in parents:
            siblings.extend(
                edge
                for edge in self.edges.get(parent.parent.revision_id, [])
                if edge.child != center
            )

        def summary(edge: CompositionEdge, parent: bool) -> dict:
            ref = edge.parent if parent else edge.child
            item = self.revisions[ref.revision_id]
            return {
                "node_id": item.node.node_id,
                "revision_id": item.revision_id,
                "role": item.node.role,
                "semantic_family": item.node.semantic_family,
                "source": edge.source,
            }

        return {
            "center": {
                "node_id": revision.node.node_id,
                "revision_id": revision.revision_id,
                "role": revision.node.role,
                "semantic_family": revision.node.semantic_family,
            },
            "parents": [summary(edge, True) for edge in parents],
            "children": [summary(edge, False) for edge in children],
            "descendants": [summary(edge, False) for edge in descendants],
            "siblings": [summary(edge, False) for edge in siblings],
            "variants": [
                {
                    "node_id": item.node.node_id,
                    "revision_id": item.revision_id,
                    "role": item.node.role,
                    "semantic_family": item.node.semantic_family,
                }
                for item in self.revisions.values()
                if item.node.node_id == revision.node.node_id and item.revision_id != center.revision_id
            ],
            "bundles": [
                bundle.bundle_id
                for bundle in self.bundles.values()
                if center in bundle.nodes
            ],
        }

    def published_bundles(self) -> list[ParserBundle]:
        return [bundle for bundle in self.bundles.values() if bundle.status == "published"]
