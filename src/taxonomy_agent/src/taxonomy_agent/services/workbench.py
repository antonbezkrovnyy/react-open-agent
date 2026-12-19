"""In-memory taxonomy mapping candidate, preview and complete release validation."""

import copy

from typing import Literal

from taxonomy_agent.domain.models.mapping import MappingDefinition, MappingRule, TaxonomyObservation
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.mapping import apply_mapping, validate_mapping


class TaxonomyWorkbench:
    """Own one local candidate without saving drafts or publishing releases."""

    def __init__(self, base: TaxonomySnapshot, observation: TaxonomyObservation) -> None:
        self.base = base
        self.observation = observation
        self.work = copy.deepcopy(base.model_dump(mode="json"))
        self.work["version"] = 0
        self.work["content_hash"] = ""
        self.changes: list[dict] = []
        self.last_full_validation: dict | None = None

    @property
    def parser_id(self) -> str:
        return self.observation.parser.parser_id

    def candidate(self) -> TaxonomySnapshot:
        return TaxonomySnapshot.model_validate(self.work).identified()

    def definition(self) -> MappingDefinition | None:
        return next((
            item for item in self.candidate().mappings
            if item.parser_id == self.parser_id
            and item.normalization_release == self.observation.parser.normalization_release
        ), None)

    def upsert_mapping(self, mapping: dict) -> dict:
        """Add or replace one mapping, deriving ordinary evidence from the session observation."""
        payload = copy.deepcopy(mapping)
        payload.update({
            "parser_id": self.parser_id,
            "normalization_release": self.observation.parser.normalization_release,
            "taxonomy": self.base.taxonomy,
        })
        try:
            if payload.get("evidence") is None:
                provisional = MappingDefinition.model_construct(
                    parser_id=self.parser_id,
                    normalization_release=self.observation.parser.normalization_release,
                    taxonomy=self.base.taxonomy,
                    mappings=[MappingRule.model_validate(rule) for rule in payload.get("mappings", [])],
                    evidence=[],
                    unused_normalized_reasons=payload.get("unused_normalized_reasons", {}),
                )
                actual = apply_mapping(provisional, self.base, self.observation)
                payload["evidence"] = [{
                    "input": self.observation.model_dump(mode="json"),
                    "expected_event": actual.event,
                }]
            validated = MappingDefinition.model_validate(payload)
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        if mapping.get("parser_id", self.parser_id) != self.parser_id:
            return {"ok": False, "error": "taxonomy_mapping_scope_forbidden", "expected_parser_id": self.parser_id, "actual_parser_id": mapping.get("parser_id")}
        if mapping.get("normalization_release", self.observation.parser.normalization_release) != self.observation.parser.normalization_release:
            return {
                "ok": False,
                "error": "taxonomy_mapping_scope_forbidden",
                "expected_normalization_release": self.observation.parser.normalization_release,
                "actual_normalization_release": mapping.get("normalization_release"),
            }
        if mapping.get("taxonomy", self.base.taxonomy) != self.base.taxonomy:
            return {
                "ok": False,
                "error": "taxonomy_mapping_scope_forbidden",
                "expected_taxonomy": self.base.taxonomy,
                "actual_taxonomy": mapping.get("taxonomy"),
            }
        if any(case.input.parser.parser_id != self.parser_id for case in validated.evidence):
            return {"ok": False, "error": "taxonomy_mapping_scope_forbidden"}
        if not any(case.input == self.observation for case in validated.evidence):
            return {
                "ok": False,
                "error": "taxonomy_observation_mismatch",
                "recovery": "Use the default evidence or provide a complete custom case with the full exact observation.",
            }
        updated = copy.deepcopy(self.work)
        mappings = updated.setdefault("mappings", [])
        index = next((
            i for i, item in enumerate(mappings)
            if item.get("parser_id") == self.parser_id
            and item.get("normalization_release") == self.observation.parser.normalization_release
        ), None)
        replaced = index is not None
        serialized = validated.model_dump(mode="json")
        if index is None:
            mappings.append(serialized)
        else:
            mappings[index] = serialized
        # Parse before committing the local mutation; invalid work never replaces the last valid candidate.
        updated["content_hash"] = ""
        candidate = TaxonomySnapshot.model_validate(updated).identified()
        self.work = candidate.model_dump(mode="json")
        self.work["version"] = 0
        self.last_full_validation = None
        self.changes.append({
            "operation": "upsert_mapping",
            "parser_id": self.parser_id,
            "rules": len(validated.mappings),
            "evidence": len(validated.evidence),
            "replaced": replaced,
        })
        return {
            "ok": True,
            "parser_id": self.parser_id,
            "rules": len(validated.mappings),
            "evidence": len(validated.evidence),
            "replaced": replaced,
            "state_hash": candidate.content_hash,
            "preview_required": True,
        }

    def preview(self) -> dict:
        candidate = self.candidate()
        definition = self.definition()
        if definition is None:
            return {
                "ok": False,
                "error": "taxonomy_mapping_missing",
                "state_hash": candidate.content_hash,
                "errors": ["taxonomy_mapping_missing"],
            }
        result = apply_mapping(definition, candidate, self.observation)
        return {
            **result.model_dump(mode="json"),
            "state_hash": candidate.content_hash,
            "mapping_sequence": [rule.target for rule in definition.mappings],
        }

    def validate(self) -> dict:
        """Run target/order/coverage and exact evidence checks for the entire candidate."""
        candidate = self.candidate()
        issues: list[str] = []
        for definition in candidate.mappings:
            normalized_fields = {field.name for case in definition.evidence for field in case.input.normalized}
            issues.extend(validate_mapping(definition, candidate, normalized_fields))
        if self.definition() is None:
            issues.append("taxonomy_mapping_missing")
        issues = list(dict.fromkeys(issues))
        result = {
            "ok": not issues,
            "state_hash": candidate.content_hash,
            "issues": issues,
            "mappings": len(candidate.mappings),
            "evidence": sum(len(item.evidence) for item in candidate.mappings),
        }
        self.last_full_validation = result
        return result

    def search_mappings(
        self,
        query: str = "",
        parser_id: str | None = None,
        limit: int = 3,
        detail: Literal["summary", "full"] = "summary",
    ) -> dict:
        """Return a bounded mapping search with definitions only in explicit full detail."""
        if type(limit) is not int or not 1 <= limit <= 100:
            return {"ok": False, "error": f"invalid_search_limit:{limit}", "limit": limit}
        if detail not in {"summary", "full"}:
            return {"ok": False, "error": "invalid_tool_arguments", "detail": detail}
        candidate = self.candidate()
        terms = query.strip().lower().split()
        scope = self.parser_id if parser_id is None else parser_id
        ranked: list[tuple[tuple[int, int, int, str], dict]] = []
        for definition in candidate.mappings:
            if scope and definition.parser_id != scope:
                continue
            haystack = " ".join([
                definition.parser_id,
                definition.taxonomy,
                *(rule.source or "" for rule in definition.mappings),
                *(rule.target for rule in definition.mappings),
                *(str(rule.constant or "") for rule in definition.mappings),
                *(str(key) for rule in definition.mappings for key in (rule.value_map or {})),
                *(str(value) for rule in definition.mappings for value in (rule.value_map or {}).values()),
                *definition.unused_normalized_reasons.values(),
            ]).lower()
            if any(term not in haystack for term in terms):
                continue
            relevance = sum(haystack.count(term) for term in terms)
            rank = (
                int(definition.parser_id != self.parser_id),
                int(definition.normalization_release != self.observation.parser.normalization_release),
                -relevance,
                definition.parser_id,
            )
            summary = {
                "parser_id": definition.parser_id,
                "releases": {"normalization_release": definition.normalization_release},
                "taxonomy": definition.taxonomy,
                "rules": len(definition.mappings),
                "evidence": len(definition.evidence),
                "sources": sorted({rule.source for rule in definition.mappings if rule.source is not None}),
                "targets": [rule.target for rule in definition.mappings],
                "state_hash": candidate.content_hash,
            }
            if detail == "full":
                summary["definition"] = definition.model_dump(mode="json")
            ranked.append((rank, summary))
        ranked.sort(key=lambda item: item[0])
        selected = [item for _, item in ranked[:limit]]
        return {
            "ok": True,
            "items": selected,
            "total": len(ranked),
            "limit": limit,
            "truncated": len(ranked) > len(selected),
            "scope": scope or "*",
            "query": query,
            "state_hash": candidate.content_hash,
        }
