import copy
import json
from collections.abc import Sequence

from pydantic import ValidationError

from normalization_agent.storage.feedback import capability_problem, report_feedback as report_normalization_feedback
from normalization_agent.domain.models.registry import (
    EvidenceCase,
    FieldDefinition,
    LookupDefinition,
    NormalizationComponent,
    NormalizationDefinition,
    NormalizationDefinitionsEdit,
    NormalizationProfileEdit,
    NormalizationSnapshot,
    Rule,
    TransformDefinition,
)
from normalization_agent.domain.models.transformations import ExtractionRequest, SemanticCapability
from normalization_agent.engine.parser_contract import schema_version
from normalization_agent.engine.transforms import TRANSFORM_IMPLEMENTATIONS
from normalization_agent.services.runtime_base import NormalizationRuntimeBase
from normalization_agent.services.transformations import prove_capability
from normalization_agent.services.workbench import build_normalization_snapshot, preview, save_work, validate_work
from parser_agent.domain import RegistrySnapshot


class NormalizationSession:
    def __init__(
        self,
        message: str,
        raw: str,
        parser_id: str,
        work: dict,
        parser_snapshot: RegistrySnapshot,
        normalization_snapshot: NormalizationSnapshot,
        allow_save: bool = False,
        case_id: str | None = None,
        required_capabilities: Sequence[SemanticCapability] | None = None,
        formula_executor=None,
    ):
        self.message = message
        self.raw = raw
        self.parser_id = parser_id
        self.case_id = case_id
        self.allow_save = allow_save
        self.parser_snapshot = parser_snapshot
        self.normalization_snapshot = normalization_snapshot
        self.formula_executor = formula_executor
        self.target_parser = next(item for item in parser_snapshot.parsers if item.parser_id == parser_id)
        self.work = copy.deepcopy(work)
        self.changes = []
        self.draft_result = None
        self.publish_result = None
        self.saved_drafts = set()
        self.latest_saved_draft_id = None
        self.failed_operations = set()
        self.last_full_validation = None
        self.required_capabilities = list(required_capabilities or [])

    def candidate(self) -> NormalizationSnapshot:
        return build_normalization_snapshot(
            self.normalization_snapshot,
            normalization_fields=[FieldDefinition.model_validate(item) for item in self.work.get("normalization_fields", [])],
            lookups=[LookupDefinition.model_validate(item) for item in self.work.get("lookups", [])],
            transforms=[TransformDefinition.model_validate(item) for item in self.work.get("transforms", [])],
            normalization_components=[NormalizationComponent.model_validate(item) for item in self.work.get("normalization_components", [])],
            normalization_profiles=[NormalizationDefinition.model_validate(item) for item in self.work.get("normalization_profiles", [])],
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

    def _profile_data(self, profile: dict, work: dict | None = None) -> dict:
        expected_schema = schema_version(self.parser_snapshot, self.target_parser)
        for field, expected in (
            ("parser_id", self.parser_id),
            ("parser_release", self.parser_snapshot.version),
            ("parser_schema_version", expected_schema),
        ):
            provided = profile.get(field)
            if provided is not None and provided != expected:
                raise ValueError("parser_scope_forbidden")
        data = {
            **profile,
            "parser_id": self.parser_id,
            "parser_release": self.parser_snapshot.version,
            "parser_schema_version": expected_schema,
        }
        source = self.work if work is None else work
        if "evidence" not in data and source.get("expected_evidence"):
            data["evidence"] = [copy.deepcopy(source["expected_evidence"])]
        components = {
            item.name: item
            for item in [
                *self.normalization_snapshot.normalization_components,
                *[NormalizationComponent.model_validate(item) for item in source.get("normalization_components", [])],
            ]
        }
        for binding in data.get("components", []):
            component = components.get(binding.get("component", ""))
            if component is None:
                raise ValueError(f"unknown_normalization_component:{binding.get('component', '')}")
            if not binding.get("component_hash"):
                binding["component_hash"] = component.component_hash
        return data

    def upsert_definitions(self, definitions: NormalizationDefinitionsEdit | dict) -> dict:
        if isinstance(definitions, NormalizationDefinitionsEdit):
            definitions = {
                key: value
                for key, value in definitions.model_dump(mode="json", exclude_none=True).items()
                if value not in (None, [])
            }
            if "normalization_profiles" in definitions:
                definitions["normalization_profiles"] = [
                    {key: value for key, value in profile.items() if value is not None}
                    for profile in definitions["normalization_profiles"]
                ]
        validators = {
            "normalization_fields": FieldDefinition,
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
                profile = NormalizationDefinition.model_validate(self._profile_data(raw_profiles[0], updated))
                self._merge(updated, "normalization_profiles", self.parser_id, profile.model_dump(mode="json"))
                counts["normalization_profiles"] = 1
        except Exception as error:
            if str(error) == "parser_scope_forbidden":
                return {"ok": False, "error": "parser_scope_forbidden"}
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        self.work = updated
        self.changes.append({"operation": "upsert_definitions", "counts": counts})
        return {"ok": True, "counts": counts, "preview_required": True}

    def upsert_component(self, component: NormalizationComponent | dict) -> dict:
        if isinstance(component, NormalizationComponent):
            component = component.model_dump(mode="json")
        try:
            validated = NormalizationComponent.model_validate(component).identified()
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        reused = self._merge(self.work, "normalization_components", validated.name, validated.model_dump(mode="json"))
        self.changes.append({"operation": "upsert_component", "name": validated.name, "reused": reused})
        return {"ok": True, "name": validated.name, "component_hash": validated.component_hash, "reused": reused, "preview_required": True}

    def upsert_field(self, field: FieldDefinition | dict) -> dict:
        if isinstance(field, FieldDefinition):
            field = field.model_dump(mode="json")
        try:
            validated = FieldDefinition.model_validate(field)
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        reused = self._merge(self.work, "normalization_fields", validated.name, validated.model_dump(mode="json"))
        self.changes.append({"operation": "upsert_field", "name": validated.name, "reused": reused})
        return {"ok": True, "name": validated.name, "reused": reused, "preview_required": True}

    def upsert_lookup(self, lookup: LookupDefinition | dict) -> dict:
        if isinstance(lookup, LookupDefinition):
            lookup = lookup.model_dump(mode="json")
        try:
            validated = LookupDefinition.model_validate(lookup)
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        self._merge(self.work, "lookups", validated.name, validated.model_dump(mode="json"))
        self.changes.append({"operation": "upsert_lookup", "name": validated.name})
        return {"ok": True, "name": validated.name, "preview_required": True}

    def upsert_transform(self, transform: TransformDefinition | dict) -> dict:
        if isinstance(transform, TransformDefinition):
            transform = transform.model_dump(mode="json")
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

    def upsert_profile(self, profile: NormalizationProfileEdit | dict) -> dict:
        if isinstance(profile, NormalizationProfileEdit):
            profile = {key: value for key, value in profile.model_dump(mode="json").items() if value is not None}
        try:
            validated = NormalizationDefinition.model_validate(self._profile_data(profile))
            self._merge(self.work, "normalization_profiles", self.parser_id, validated.model_dump(mode="json"))
        except Exception as error:
            if str(error) == "parser_scope_forbidden":
                return {"ok": False, "error": "parser_scope_forbidden"}
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
        self.changes.append({"operation": "upsert_profile", "parser_id": self.parser_id, "rules": len(validated.rules)})
        return {"ok": True, "parser_id": self.parser_id, "rules": len(validated.rules), "preview_required": True}

    def upsert_mapping(
        self,
        rule: Rule | dict,
        evidence: Sequence[EvidenceCase | dict] | None = None,
        negative_evidence: list[str] | None = None,
        required_fields: list[str] | None = None,
        allowed_fields: list[str] | None = None,
        conflict_policy: str | None = None,
    ) -> dict:
        if isinstance(rule, Rule):
            rule = rule.model_dump(mode="json")
        try:
            validated = Rule.model_validate(rule)
            profiles = self.work.setdefault("normalization_profiles", [])
            profile_index = next((index for index, item in enumerate(profiles) if item.get("parser_id") == self.parser_id), None)
            profile_data = copy.deepcopy(profiles[profile_index]) if profile_index is not None else {
                "parser_id": self.parser_id,
                "parser_release": self.parser_snapshot.version,
                "parser_schema_version": schema_version(self.parser_snapshot, self.target_parser),
                "rules": [],
                "required_fields": [],
                "allowed_fields": [],
                "conflict_policy": "error",
                "evidence": [copy.deepcopy(self.work.get("expected_evidence") or {"raw": self.raw, "expected": {}})],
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
            profile = NormalizationDefinition.model_validate(profile_data)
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
            result = preview(
                self.parser_snapshot,
                self.normalization_snapshot,
                self.work,
                self.parser_id,
                raw,
                context,
                formula_executor=self.formula_executor,
            )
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
        result = validate_work(self.parser_snapshot, self.normalization_snapshot, self.work, formula_executor=self.formula_executor)
        if result["ok"] and self.required_capabilities:
            # Proof runtime is the neutral machinery bound to the session's mode
            # executor: an MP session replays MP compositions through the official SDK.
            candidate = NormalizationRuntimeBase(self.parser_snapshot, self.candidate(), formula_executor=self.formula_executor)
            missing = [
                capability.semantic_capability
                for capability in self.required_capabilities
                if prove_capability(candidate, capability, parser_id=self.parser_id)["field"] is None
            ]
            if missing:
                result = {
                    **result,
                    "ok": False,
                    "error": "requirement_readback_required",
                    "missing_capabilities": missing,
                    "recovery": (
                        "Resolve every missing capability with exact value, type and declared allowed_values, "
                        "deriving the field from the capability source_capture: the field's lineage "
                        "source_values must contain that exact capture path (a lookup from a different "
                        "capture does not satisfy the proof); then run validate_draft again."
                    ),
                    "issues": [
                        *result.get("issues", []),
                        {
                            "kind": "requirement",
                            "error": "requirement_readback_required",
                            "capabilities": missing,
                        },
                    ],
                }
        self.last_full_validation = result
        if not result["ok"]:
            signature = json.dumps(result["issues"], sort_keys=True, default=str)
            result["stop_required"] = self.failed(signature, "Повторная validation", "validate_draft", "registry_validation_failed")
        return result

    def request_extraction(self, requirement: ExtractionRequest | dict, summary: str, blocking: bool = False) -> dict:
        from parser_agent.services.runtime import runtime as parser_runtime

        if isinstance(requirement, ExtractionRequest):
            requirement = {
                "field": requirement.field,
                "expected_contract": requirement.expected_contract.model_dump(mode="json"),
                "golden_tests": [
                    {"raw": item.raw, "expected": item.expected}
                    for item in requirement.golden_tests
                ],
            }
        golden_tests = requirement.get("golden_tests", [])
        try:
            created = parser_runtime.create_extraction_requirement({
                "sender": "normalization",
                "recipient": "parser",
                "parser_id": self.parser_id,
                "field": requirement.get("field"),
                "expected_contract": requirement.get("expected_contract"),
                "golden_tests": golden_tests,
                "blocking": blocking,
                "base_parser_release": self.parser_snapshot.version,
            })
        except ValidationError as error:
            return {"ok": False, "error": "invalid_tool_arguments", "details": json.loads(error.json())}
        if not created.get("ok") or not created.get("requirement", {}).get("requirement_id"):
            return created
        artifact = created["requirement"]
        feedback = report_normalization_feedback(
            "extraction_requirement",
            summary,
            [case["raw"] for case in golden_tests],
            blocking,
            target_agent="parser",
            proposed_contract=f"Extract {artifact['field']} as {artifact['expected_contract']['type']} and pass all golden tests.",
            details={
                "tool": "request_extraction",
                "requirement_id": artifact["requirement_id"],
                "revision": artifact["revision"],
                "parser_id": self.parser_id,
                "parser_requirement_id": artifact["requirement_id"],
            },
        )
        return {
            **created,
            "requirement_id": artifact["requirement_id"],
            "revision": artifact["revision"],
            "feedback_id": feedback["id"],
            "target_agent": "parser",
        }

    def save(self, confirm: bool) -> dict:
        if confirm is not True:
            return {"ok": False, "error": "explicit_confirmation_required"}
        result = save_work(self.parser_snapshot, self.normalization_snapshot, self.work, formula_executor=self.formula_executor)
        if result.get("ok"):
            self.draft_result = result
            self.saved_drafts.add(result["draft_id"])
            self.latest_saved_draft_id = result["draft_id"]
        return result

    def publish(self, draft_id: str, confirm: bool) -> dict:
        if confirm is not True:
            return {"ok": False, "error": "explicit_confirmation_required"}
        if draft_id not in self.saved_drafts:
            return {"ok": False, "error": "draft_not_created_by_this_normalization_session"}
        from normalization_agent.services.workbench import publish_work
        self.publish_result = publish_work(self.parser_snapshot, draft_id, formula_executor=self.formula_executor)
        return self.publish_result
