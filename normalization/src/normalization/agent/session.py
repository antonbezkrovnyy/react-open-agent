import copy
import json

from normalization.feedback import capability_problem, report_feedback as report_normalization_feedback
from normalization.schemas import (
    FieldDefinition,
    LookupDefinition,
    MappingRule,
    NormalizationComponent,
    NormalizationProfile,
    NormalizationSnapshot,
    TransformDefinition,
    ValueSet,
)
from normalization.transforms import TRANSFORM_IMPLEMENTATIONS
from normalization.workbench import build_normalization_snapshot, preview, save_work, validate_work
from parser_registry.domain import RegistrySnapshot
from parser_registry.domain.contracts import parser_output_contract


class NormalizationSession:
    def __init__(
        self,
        message: str,
        raw: str,
        parser_id: str,
        work: dict,
        parser_snapshot: RegistrySnapshot,
        normalization_snapshot: NormalizationSnapshot,
    ):
        self.message = message
        self.raw = raw
        self.parser_id = parser_id
        self.parser_snapshot = parser_snapshot
        self.normalization_snapshot = normalization_snapshot
        self.target_parser = next(item for item in parser_snapshot.parsers if item.parser_id == parser_id)
        self.work = copy.deepcopy(work)
        self.changes = []
        self.draft_result = None
        self.publish_result = None
        self.saved_drafts = set()
        self.failed_operations = set()
        self.last_full_validation = None

    def candidate(self) -> NormalizationSnapshot:
        return build_normalization_snapshot(
            self.normalization_snapshot,
            normalization_fields=[FieldDefinition.model_validate(item) for item in self.work.get("normalization_fields", [])],
            value_sets=[ValueSet.model_validate(item) for item in self.work.get("value_sets", [])],
            lookups=[LookupDefinition.model_validate(item) for item in self.work.get("lookups", [])],
            transforms=[TransformDefinition.model_validate(item) for item in self.work.get("transforms", [])],
            normalization_components=[NormalizationComponent.model_validate(item) for item in self.work.get("normalization_components", [])],
            normalization_profiles=[NormalizationProfile.model_validate(item) for item in self.work.get("normalization_profiles", [])],
        )

    def report(self, category: str, attempt: str, tool_name: str = "", error: str = "", proposed_contract: str = "") -> dict:
        return capability_problem(
            category=category,
            goal=self.message,
            attempt=attempt,
            tool_name=tool_name,
            error=error,
            evidence=[self.raw],
            proposed_contract=proposed_contract,
        )

    def failed(self, signature: str, attempt: str, tool_name: str, error: str) -> bool:
        repeated = signature in self.failed_operations
        self.failed_operations.add(signature)
        if repeated:
            self.report(
                "validation_loop",
                attempt,
                tool_name,
                error,
                "Остановиться и запросить новые Evidence или Context вместо повторения операции.",
            )
        return repeated

    @staticmethod
    def _merge(work: dict, collection: str, name: str, serialized: dict) -> bool:
        items = work.setdefault(collection, [])
        identifier = "parser_id" if collection == "normalization_profiles" else "name"
        index = next((index for index, item in enumerate(items) if item.get(identifier) == name), None)
        reused = index is not None
        if index is None:
            items.append(serialized)
        else:
            items[index] = serialized
        return reused

    def _profile_data(self, profile: dict) -> dict:
        data = {
            **profile,
            "parser_id": self.parser_id,
            "parser_release": self.parser_snapshot.version,
            "parser_schema_version": parser_output_contract(self.target_parser, self.parser_snapshot.version).schema_version,
        }
        components = {
            item.name: item
            for item in [*self.normalization_snapshot.normalization_components, *self.candidate().normalization_components]
        }
        for binding in data.get("components", []):
            component = components.get(binding.get("component", ""))
            if component is None:
                raise ValueError(f"unknown_normalization_component:{binding.get('component', '')}")
            if not binding.get("component_hash"):
                binding["component_hash"] = component.component_hash
        return data

    def upsert_definitions(self, definitions: dict) -> dict:
        validators = {
            "normalization_fields": FieldDefinition,
            "value_sets": ValueSet,
            "lookups": LookupDefinition,
            "transforms": TransformDefinition,
            "normalization_components": NormalizationComponent,
        }
        unknown = sorted(set(definitions) - {*validators, "normalization_profiles"})
        if unknown:
            return {"ok": False, "error": "unknown_definition_collections", "collections": unknown}
        if not definitions:
            return {"ok": False, "error": "empty_definitions"}
        updated = copy.deepcopy(self.work)
        counts = {}
        try:
            for collection, model in validators.items():
                if collection not in definitions:
                    continue
                validated_items = []
                for item in definitions[collection]:
                    if model is TransformDefinition and item.get("implementation") not in TRANSFORM_IMPLEMENTATIONS:
                        self.report(
                            "unsupported_transform",
                            f"Запрошен Transform {item.get('name', '')}",
                            "upsert_definitions",
                            f"unsupported_transform:{item.get('implementation')}",
                            "Добавить чистую реализацию кодом с positive/negative tests после review.",
                        )
                        return {"ok": False, "error": "unsupported_transform", "implementation": item.get("implementation"), "stop_required": True}
                    validated = model.model_validate(item)
                    if model is NormalizationComponent:
                        validated = validated.identified()
                    validated_items.append(validated)
                for validated in validated_items:
                    self._merge(updated, collection, validated.name, validated.model_dump(mode="json"))
                counts[collection] = len(validated_items)
            if "normalization_profiles" in definitions:
                raw_profiles = definitions["normalization_profiles"]
                if len(raw_profiles) != 1 or raw_profiles[0].get("parser_id", self.parser_id) != self.parser_id:
                    return {"ok": False, "error": "parser_scope_forbidden", "parser_id": self.parser_id}
                profile = NormalizationProfile.model_validate(self._profile_data_for(updated, raw_profiles[0]))
                self._merge(updated, "normalization_profiles", self.parser_id, profile.model_dump(mode="json"))
                counts["normalization_profiles"] = 1
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        self.work = updated
        self.changes.append({"operation": "upsert_definitions", "counts": counts})
        return {"ok": True, "counts": counts, "preview_required": True}

    def _profile_data_for(self, work: dict, profile: dict) -> dict:
        data = {
            **profile,
            "parser_id": self.parser_id,
            "parser_release": self.parser_snapshot.version,
            "parser_schema_version": parser_output_contract(self.target_parser, self.parser_snapshot.version).schema_version,
        }
        components = {
            item.name: item
            for item in [
                *self.normalization_snapshot.normalization_components,
                *[NormalizationComponent.model_validate(item) for item in work.get("normalization_components", [])],
            ]
        }
        for binding in data.get("components", []):
            component = components.get(binding.get("component", ""))
            if component is None:
                raise ValueError(f"unknown_normalization_component:{binding.get('component', '')}")
            if not binding.get("component_hash"):
                binding["component_hash"] = component.component_hash
        return data

    def upsert_component(self, component: dict) -> dict:
        try:
            validated = NormalizationComponent.model_validate(component).identified()
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        reused = self._merge(self.work, "normalization_components", validated.name, validated.model_dump(mode="json"))
        self.changes.append({"operation": "upsert_component", "name": validated.name, "reused": reused})
        return {"ok": True, "name": validated.name, "component_hash": validated.component_hash, "reused": reused, "preview_required": True}

    def upsert_field(self, field: dict) -> dict:
        try:
            validated = FieldDefinition.model_validate(field)
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        reused = self._merge(self.work, "normalization_fields", validated.name, validated.model_dump(mode="json"))
        self.changes.append({"operation": "upsert_field", "name": validated.name, "reused": reused})
        return {"ok": True, "name": validated.name, "reused": reused, "preview_required": True}

    def upsert_value_set(self, value_set: dict) -> dict:
        try:
            validated = ValueSet.model_validate(value_set)
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        reused = self._merge(self.work, "value_sets", validated.name, validated.model_dump(mode="json"))
        self.changes.append({"operation": "upsert_value_set", "name": validated.name, "reused": reused})
        return {"ok": True, "name": validated.name, "reused": reused, "preview_required": True}

    def upsert_lookup(self, lookup: dict) -> dict:
        try:
            validated = LookupDefinition.model_validate(lookup)
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        self._merge(self.work, "lookups", validated.name, validated.model_dump(mode="json"))
        self.changes.append({"operation": "upsert_lookup", "name": validated.name})
        return {"ok": True, "name": validated.name, "preview_required": True}

    def upsert_transform(self, transform: dict) -> dict:
        implementation = transform.get("implementation")
        if implementation not in TRANSFORM_IMPLEMENTATIONS:
            self.report(
                "unsupported_transform",
                f"Запрошен Transform {transform.get('name', '')}",
                "upsert_transform",
                f"unsupported_transform:{implementation}",
                "Добавить чистую реализацию кодом с positive/negative tests после review.",
            )
            return {"ok": False, "error": "unsupported_transform", "implementation": implementation, "stop_required": True}
        try:
            validated = TransformDefinition.model_validate(transform)
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        self._merge(self.work, "transforms", validated.name, validated.model_dump(mode="json"))
        self.changes.append({"operation": "upsert_transform", "name": validated.name})
        return {"ok": True, "name": validated.name, "preview_required": True}

    def upsert_profile(self, profile: dict) -> dict:
        try:
            validated = NormalizationProfile.model_validate(self._profile_data(profile))
            self._merge(self.work, "normalization_profiles", self.parser_id, validated.model_dump(mode="json"))
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        self.changes.append({"operation": "upsert_profile", "parser_id": self.parser_id, "rules": len(validated.rules)})
        return {"ok": True, "parser_id": self.parser_id, "rules": len(validated.rules), "preview_required": True}

    def upsert_mapping(
        self,
        rule: dict,
        evidence: list[dict] | None = None,
        negative_evidence: list[str] | None = None,
        required_fields: list[str] | None = None,
        allowed_fields: list[str] | None = None,
        conflict_policy: str | None = None,
    ) -> dict:
        try:
            validated = MappingRule.model_validate(rule)
            profiles = self.work.setdefault("normalization_profiles", [])
            profile_index = next((index for index, item in enumerate(profiles) if item.get("parser_id") == self.parser_id), None)
            profile_data = copy.deepcopy(profiles[profile_index]) if profile_index is not None else {
                "parser_id": self.parser_id,
                "parser_release": self.parser_snapshot.version,
                "parser_schema_version": parser_output_contract(self.target_parser, self.parser_snapshot.version).schema_version,
                "rules": [],
                "required_fields": [],
                "allowed_fields": [],
                "conflict_policy": "error",
                "evidence": [{"raw": self.raw, "expected": {}, "lineage_required": True, "exact": False}],
                "negative_evidence": [],
            }
            rules = profile_data.setdefault("rules", [])
            index = next((index for index, item in enumerate(rules) if item.get("name") == validated.name), None)
            if index is None:
                rules.append(validated.model_dump(mode="json"))
            else:
                rules[index] = validated.model_dump(mode="json")
            if evidence is not None:
                profile_data["evidence"] = evidence
            if negative_evidence is not None:
                profile_data["negative_evidence"] = negative_evidence
            if required_fields is not None:
                profile_data["required_fields"] = required_fields
            if allowed_fields is not None:
                profile_data["allowed_fields"] = allowed_fields
            if conflict_policy is not None:
                profile_data["conflict_policy"] = conflict_policy
            profile = NormalizationProfile.model_validate(profile_data)
            if profile_index is None:
                profiles.append(profile.model_dump(mode="json"))
            else:
                profiles[profile_index] = profile.model_dump(mode="json")
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        self.changes.append({"operation": "upsert_mapping", "name": validated.name, "field": validated.field})
        return {"ok": True, "name": validated.name, "field": validated.field, "preview_required": True}

    def preview(self, raw: str, context: dict | None = None) -> dict:
        try:
            result = preview(self.parser_snapshot, self.normalization_snapshot, self.work, self.parser_id, raw, context)
        except Exception as error:
            repeated = self.failed(
                json.dumps({"raw": raw, "context": context}, sort_keys=True, default=str),
                "Повторный preview",
                "preview_normalization",
                str(error),
            )
            return {"ok": False, "error": f"{type(error).__name__}: {error}", "stop_required": repeated}
        if not result["ok"]:
            signature = json.dumps({"raw": raw, "errors": result["errors"], "state_hash": result["state_hash"]}, sort_keys=True)
            result["stop_required"] = self.failed(signature, "Preview без новой информации", "preview_normalization", ";".join(result["errors"]))
        return result

    def validate(self) -> dict:
        result = validate_work(self.parser_snapshot, self.normalization_snapshot, self.work)
        self.last_full_validation = result
        if not result["ok"]:
            signature = json.dumps(result["issues"], sort_keys=True, default=str)
            result["stop_required"] = self.failed(signature, "Повторная validation", "validate_draft", "registry_validation_failed")
        return result

    def request_extraction(self, requirement: dict, summary: str, blocking: bool = False) -> dict:
        from normalization.extraction import ExtractionRequirement, propose_requirement
        data = {
            **requirement,
            "family_id": self.target_parser.family,
            "parser_id": self.parser_id,
            "base_parser_release": self.parser_snapshot.version,
            "status": "proposed",
        }
        try:
            validated = ExtractionRequirement.model_validate(data)
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        result = propose_requirement(self.parser_snapshot, validated)
        if not result.get("ok"):
            return result
        artifact = result["requirement"]
        report_normalization_feedback(
            "extraction_requirement",
            summary,
            [case["raw"] for case in artifact["golden_tests"]],
            blocking,
            target_agent="parser",
            proposed_contract=f"Extract {artifact['field']} as {artifact['expected_contract']['type']} and pass all golden tests.",
            details={
                "tool": "request_extraction",
                "requirement_id": artifact["requirement_id"],
                "revision": artifact["revision"],
                "parser_id": self.parser_id,
            },
        )
        from parser_registry.services.feedback import normalization_to_parser
        linked = normalization_to_parser(
            "extraction_requirement",
            self.parser_id,
            summary,
            [case["raw"] for case in artifact["golden_tests"]],
            f"Извлечь {artifact['field']} как {artifact['expected_contract']['type']} и пройти golden tests + полную регрессию.",
            blocking=blocking,
            details={
                "tool": "request_extraction",
                "requirement_id": artifact["requirement_id"],
                "revision": artifact["revision"],
            },
        )
        return {**result, "feedback_id": linked["id"], "target_agent": "parser"}

    def save(self, confirm: bool) -> dict:
        if confirm is not True:
            return {"ok": False, "error": "explicit_confirmation_required"}
        result = save_work(self.parser_snapshot, self.normalization_snapshot, self.work)
        if result.get("ok"):
            self.draft_result = result
            self.saved_drafts.add(result["draft_id"])
        return result

    def publish(self, draft_id: str, confirm: bool) -> dict:
        if confirm is not True:
            return {"ok": False, "error": "explicit_confirmation_required"}
        if draft_id not in self.saved_drafts:
            return {"ok": False, "error": "draft_not_created_by_this_normalization_session"}
        from normalization.workbench import publish_work
        self.publish_result = publish_work(self.parser_snapshot, draft_id)
        return self.publish_result
