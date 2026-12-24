"""Agent-local Factory candidate workbench with controller-derived evidence and replay."""

from taxonomy_agent.domain.models.factory import (
    FACTORY_CORE_SCHEMA_VERSION,
    FactoryEventType,
    FactoryEventTypeDictionary,
    FactoryInput,
    FactoryMappingDefinition,
    FactoryMappingEvidence,
    FactoryModuleDefinition,
    FactoryModuleReuseReview,
    FactoryNegativeModuleEvidence,
    FactoryPositiveModuleEvidence,
    FactoryRegistryDraft,
    FactoryReuseReview,
    FactorySnapshot,
)
from taxonomy_agent.engine.factory import apply_factory, validate_factory_snapshot


class FactoryWorkbench:
    """Mutate one local candidate without save/publish capabilities or RAW-derived mappings."""

    def __init__(self, base: FactorySnapshot | None, record: FactoryInput) -> None:
        self.base = base.identified() if base is not None else None
        self.base_version = base.version if base is not None else 0
        self.base_content_hash = base.content_hash if base is not None else ""
        self.record = record
        self._candidate = None if base is None else base.model_copy(update={
            "version": 0,
            "event_types": base.event_types.model_copy(update={"version": 0}),
        }).identified()
        self.reuse_reviews: list[FactoryReuseReview] = []
        self.module_reuse_reviews: list[FactoryModuleReuseReview] = []
        self.changes: list[str] = []
        self.last_full_validation: dict | None = None

    def candidate(self) -> FactorySnapshot | None:
        return self._candidate

    def candidate_hash(self) -> str:
        return "" if self._candidate is None else self._candidate.content_hash

    def _execution_snapshot(self) -> FactorySnapshot | None:
        if self._candidate is None:
            return None
        version = max(self.base_version, 1)
        return self._candidate.model_copy(update={
            "version": version,
            "core_schema_version": FACTORY_CORE_SCHEMA_VERSION,
            "event_types": self._candidate.event_types.model_copy(update={"version": version}),
        }).identified()

    def preview(self) -> dict:
        snapshot = self._execution_snapshot()
        if snapshot is None:
            return {"ok": False, "errors": ["factory_required_module_missing:origin_v1"], "state_hash": ""}
        execution = apply_factory(snapshot, self.record)
        return {
            "ok": execution.ok,
            "result": execution.result.model_dump(mode="json"),
            "errors": list(execution.errors),
            "state_hash": self.candidate_hash(),
        }

    def validate(self) -> dict:
        preview = self.preview()
        snapshot = self._execution_snapshot()
        diagnostics: list[dict] = []
        issues = (
            ["factory_required_module_missing:origin_v1"]
            if snapshot is None
            else validate_factory_snapshot(snapshot, diagnostics=diagnostics)
        )
        report = {
            "ok": not issues and preview["ok"],
            "state_hash": self.candidate_hash(),
            "issues": issues,
            "preview_errors": preview["errors"],
            "evidence_diagnostics": diagnostics,
        }
        self.last_full_validation = report
        return report

    def search(self, query: str, *, limit: int = 5) -> dict:
        """Reuse-first bounded search across event types, modules and mappings in the current candidate."""
        tokens = [token for token in query.casefold().split() if token]
        if self._candidate is None:
            return {"ok": True, "items": [], "total": 0}
        items = []
        for kind, name, description in [
            *[( "event_type", item.value, item.description) for item in self._candidate.event_types.values],
            *[( "module", item.name, item.description) for item in self._candidate.modules],
            *[( "mapping", item.parser_id, f"Core mapping for {item.parser_id}") for item in self._candidate.mappings],
        ]:
            haystack = f"{kind} {name} {description}".casefold()
            if all(token in haystack for token in tokens):
                items.append({"kind": kind, "name": name, "description": description})
        return {"ok": True, "items": items[:limit], "total": len(items)}

    def upsert_event_type(self, definition: FactoryEventType, *, reuse_review: FactoryReuseReview | None = None) -> dict:
        """Add or evolve one canonical event type and its module references."""
        if self._candidate is None:
            return {"ok": False, "error": "factory_required_module_missing:origin_v1"}
        existing = next((item for item in self._candidate.event_types.values if item.value == definition.value), None)
        was_present = self.base is not None and any(item.value == definition.value for item in self.base.event_types.values)
        if was_present is False and reuse_review is None:
            return {"ok": False, "error": "factory_reuse_review_required", "value": definition.value}
        if reuse_review is not None and reuse_review.value != definition.value:
            return {"ok": False, "error": "factory_reuse_review_required", "value": definition.value}
        values = [item for item in self._candidate.event_types.values if item.value != definition.value]
        values.append(definition)
        if existing is not None and existing == definition:
            return {"ok": True, "unchanged": True, "state_hash": self._candidate.content_hash}
        self._candidate = self._candidate.model_copy(update={
            "event_types": self._candidate.event_types.model_copy(update={"values": values}),
        }).identified()
        if reuse_review is not None:
            self.reuse_reviews = [item for item in self.reuse_reviews if item.value != definition.value]
            self.reuse_reviews.append(reuse_review)
        self.changes.append(f"event_type:{definition.value}")
        return {"ok": True, "state_hash": self._candidate.content_hash}

    def _negative_observation(self, module: FactoryModuleDefinition):
        required = {condition.field for condition in module.applicability.all_of if condition.present is not False}
        if not required:
            return module.negative_evidence[0].input if module.negative_evidence else None
        return self.record.observation.model_copy(update={
            "normalized": [item for item in self.record.observation.normalized if item.name not in required],
        })

    def upsert_module(
        self,
        definition: FactoryModuleDefinition,
        *,
        reuse_review: FactoryModuleReuseReview | None = None,
    ) -> dict:
        """Attach evidence after proving that a new module boundary is as reusable as possible."""
        existing_names = set() if self._candidate is None else {item.name for item in self._candidate.modules}
        was_present = self.base is not None and any(item.name == definition.name for item in self.base.modules)
        if definition.name != "origin_v1" and not was_present:
            if reuse_review is None or reuse_review.name != definition.name:
                return {"ok": False, "error": "factory_module_reuse_review_required", "module": definition.name}
            unknown = sorted(set(reuse_review.considered).difference(existing_names))
            if unknown:
                return {
                    "ok": False,
                    "error": "factory_module_reuse_review_required",
                    "module": definition.name,
                    "unknown_considered": unknown,
                }
        negative = self._negative_observation(definition)
        if negative is None:
            return {"ok": False, "error": "factory_module_negative_evidence_mismatch", "module": definition.name}
        if not definition.positive_evidence or not definition.negative_evidence:
            return {"ok": False, "error": "factory_module_evidence_mismatch", "module": definition.name}
        positive = FactoryPositiveModuleEvidence(
            input=self.record.observation,
            expected_values=definition.positive_evidence[0].expected_values,
        )
        negative_evidence = FactoryNegativeModuleEvidence(
            input=negative,
            reason=definition.negative_evidence[0].reason,
        )
        identified = definition.model_copy(update={
            "positive_evidence": [positive],
            "negative_evidence": [negative_evidence],
        }).identified()
        if self._candidate is None:
            if definition.name != "origin_v1":
                return {"ok": False, "error": "factory_required_module_missing:origin_v1"}
            self._candidate = FactorySnapshot(
                version=0,
                core_schema_version=FACTORY_CORE_SCHEMA_VERSION,
                event_types=FactoryEventTypeDictionary(version=0, values=[]),
                modules=[identified],
                mappings=[],
            ).identified()
        else:
            self._candidate = self._candidate.model_copy(update={
                "modules": [item for item in self._candidate.modules if item.name != definition.name] + [identified],
            }).identified()
        if reuse_review is not None:
            self.module_reuse_reviews = [
                item for item in self.module_reuse_reviews if item.name != definition.name
            ]
            self.module_reuse_reviews.append(reuse_review)
        self.changes.append(f"module:{definition.name}")
        return {"ok": True, "state_hash": self.candidate_hash()}

    def upsert_mapping(self, definition: FactoryMappingDefinition) -> dict:
        """Pin one Core mapping to the scoped parser and normalization release with exact positive evidence."""
        if self._candidate is None:
            return {"ok": False, "error": "factory_required_module_missing:origin_v1"}
        if (
            definition.parser_id != self.record.observation.parser.parser_id
            or definition.normalization_release != self.record.observation.parser.normalization_release
        ):
            return {"ok": False, "error": "factory_mapping_conflict", "parser_id": definition.parser_id}
        evidence = [
            FactoryMappingEvidence(
                input=self.record,
                expected_core=case.expected_core,
                expected_modules=case.expected_modules,
            )
            for case in definition.evidence
        ]
        pinned = definition.model_copy(update={
            "evidence": evidence,
            "unused_normalized_reasons": definition.unused_normalized_reasons or {},
        })
        self._candidate = self._candidate.model_copy(update={
            "mappings": [
                item
                for item in self._candidate.mappings
                if not (item.parser_id == definition.parser_id and item.normalization_release == definition.normalization_release)
            ] + [pinned],
        }).identified()
        self.changes.append(f"mapping:{definition.parser_id}")
        return {"ok": True, "state_hash": self._candidate.content_hash}

    def draft(self) -> FactoryRegistryDraft:
        if self._candidate is None:
            raise ValueError("factory_required_module_missing:origin_v1")
        return FactoryRegistryDraft(
            base_factory_release=self.base_version,
            base_factory_content_hash=self.base_content_hash,
            candidate=self._candidate,
            reuse_reviews=self.reuse_reviews,
            module_reuse_reviews=self.module_reuse_reviews,
        )
